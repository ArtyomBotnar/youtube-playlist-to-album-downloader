"""Офлайн-проверки GUI: отбор треков и сохранение настроек (Qt offscreen)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from PySide6.QtCore import QEvent, QObject, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QLabel, QSizePolicy  # noqa: E402

from core import secure_cookies  # noqa: E402
from core.file_manager import directory_signature, scan_directory  # noqa: E402
from core.metadata import OllamaStatus, write_id3_tags  # noqa: E402
from core.models import AppConfig, ExportFormat, TrackItem  # noqa: E402
from ui.cookies_dialog import DELETE_WARNING, CookiesDialog  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.playlist_dialog import PlaylistSelectionDialog  # noqa: E402


def make_tracks() -> list[TrackItem]:
    return [
        TrackItem(id="1", index=1, raw_title="Artist One - Song One", duration_sec=180),
        TrackItem(id="2", index=2, raw_title="Artist Two - Song Two", duration_sec=240),
        TrackItem(
            id="3",
            index=3,
            raw_title="Удалённое видео",
            duration_sec=0,
            is_available=False,
            is_selected=False,
        ),
    ]


def test_selection_dialog_checks_and_invert(qapp) -> None:
    tracks = make_tracks()
    dialog = PlaylistSelectionDialog(tracks)
    items = [dialog.list_widget.item(row) for row in range(3)]

    assert items[0].checkState() == Qt.Checked
    assert items[1].checkState() == Qt.Checked
    assert items[2].checkState() == Qt.Unchecked
    assert not (items[2].flags() & Qt.ItemIsEnabled)
    assert "Выбрано: 2 из 2" in dialog.summary_label.text()

    items[0].setSelected(True)
    dialog.uncheck_button.click()
    assert items[0].checkState() == Qt.Unchecked
    assert items[1].checkState() == Qt.Checked

    dialog.invert_button.click()
    assert items[0].checkState() == Qt.Checked
    assert items[1].checkState() == Qt.Unchecked
    assert items[2].checkState() == Qt.Unchecked
    assert "Выбрано: 1 из 2" in dialog.summary_label.text()

    received: list[list[TrackItem]] = []
    dialog.download_requested.connect(lambda selected: received.append(selected))
    dialog.download_button.click()
    assert len(received) == 1
    assert received[0] == [tracks[0]]
    assert tracks[0].is_selected and not tracks[1].is_selected


def test_check_button_applies_to_highlighted_rows(qapp) -> None:
    dialog = PlaylistSelectionDialog(make_tracks())
    items = [dialog.list_widget.item(row) for row in range(2)]
    dialog.uncheck_button.click()  # выделения нет — состояние не меняется
    assert items[0].checkState() == Qt.Checked

    for item in items:
        item.setSelected(True)
    dialog.uncheck_button.click()
    dialog.check_button.click()
    assert all(item.checkState() == Qt.Checked for item in items)


def test_cookies_dialog_contains_security_warning(qapp) -> None:
    dialog = CookiesDialog()
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("авторизационную сессию" in text for text in labels)
    assert any("токен сессии" in text for text in labels)
    assert any("будет удалён" in text for text in labels)


def test_selection_dialog_notifies_about_checkboxes(qapp) -> None:
    dialog = PlaylistSelectionDialog(make_tracks())
    received: list[list[TrackItem]] = []
    dialog.selection_changed.connect(lambda items: received.append(items))

    dialog.list_widget.item(1).setCheckState(Qt.Unchecked)
    assert received
    assert [track.id for track in received[-1]] == ["1"]
    assert [track.id for track in dialog.selected_tracks()] == ["1"]


class FakeMessageBox:
    AcceptRole = 1
    ActionRole = 2
    RejectRole = 3
    choice = "Создать альбомы"
    texts: list[str] = []

    def __init__(self, parent=None) -> None:
        self.buttons: dict[str, object] = {}

    def setWindowTitle(self, text: str) -> None:
        self.title = text

    def setText(self, text: str) -> None:
        self.text = text
        FakeMessageBox.texts.append(text)

    def addButton(self, label: str, role: object) -> object:
        button = object()
        self.buttons[label] = button
        return button

    def exec(self) -> None:
        return None

    def clickedButton(self) -> object:
        return self.buttons[FakeMessageBox.choice]


class SignalStub:
    def connect(self, *_args, **_kwargs) -> None:
        return None


class FakeDownloadWorker:
    created: list["FakeDownloadWorker"] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.progress = SignalStub()
        self.track_done = SignalStub()
        self.track_failed = SignalStub()
        self.download_finished = SignalStub()
        self.cancelled = SignalStub()
        self.failed = SignalStub()
        self.finished = SignalStub()
        self.cancel_calls = 0
        FakeDownloadWorker.created.append(self)

    def start(self) -> None:
        return None

    def cancel(self) -> None:
        self.cancel_calls += 1


def _long_tracks() -> list[TrackItem]:
    return [
        TrackItem(
            id=str(index),
            index=index,
            raw_title=f"Artist {index} - Song {index}",
            artist=f"Artist {index}",
            title=f"Song {index}",
            duration_sec=50 * 60,
        )
        for index in range(1, 4)
    ]


def test_main_window_calculator_and_audiocd_controls(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        window._on_selection_changed(make_tracks()[:2])
        assert "Общий размер" in window.calculator_label.text()

        window.cd_radio.setChecked(True)
        assert not window.split_check.isEnabled()
        assert not window.split_combo.isEnabled()
        assert not window.manual_split_spin.isEnabled()
        assert "Общая длительность" in window.calculator_label.text()
    finally:
        window.close()


def test_main_window_audiocd_over_limit_dialog(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.QMessageBox", FakeMessageBox)
    monkeypatch.setattr("ui.main_window.DownloadWorker", FakeDownloadWorker)
    FakeMessageBox.texts.clear()
    FakeMessageBox.choice = "Создать альбомы"
    FakeDownloadWorker.created.clear()

    config = AppConfig(
        export_format=ExportFormat.AUDIOCD, output_dir=tmp_path / "music"
    )
    window = MainWindow(config, config_path=tmp_path / "config.json")
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        window._start_download(_long_tracks())
        assert FakeMessageBox.texts
        assert "80 мин" in FakeMessageBox.texts[-1]
        worker = FakeDownloadWorker.created[-1]
        assert len(worker.kwargs["plans"]) == 3
        assert worker.kwargs["generate_cue"] is True

        FakeMessageBox.choice = "Добавить в альбом первые 80 минут"
        window._start_download(_long_tracks())
        worker = FakeDownloadWorker.created[-1]
        assert len(worker.kwargs["plans"]) == 1
        assert worker.kwargs["generate_cue"] is True
        assert [item.index for item in worker.kwargs["plans"][0].tracks] == [1]

        FakeMessageBox.choice = "Добавить все"
        window._start_download(_long_tracks())
        worker = FakeDownloadWorker.created[-1]
        assert len(worker.kwargs["plans"][0].tracks) == 3
        assert worker.kwargs["generate_cue"] is True

        window.config.split_enabled = False
        window._start_download(_long_tracks()[:1])
        worker = FakeDownloadWorker.created[-1]
        assert len(worker.kwargs["plans"]) == 1
        assert worker.kwargs["generate_cue"] is True
    finally:
        window.close()


def test_main_window_persists_settings(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    config_path = tmp_path / "config.json"
    config = AppConfig(
        output_dir=tmp_path / "music",
        playlist_url="https://youtube.com/playlist?list=test",
    )
    window = MainWindow(config, config_path=config_path)
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        assert window.dir_edit.text() == str(tmp_path / "music")
        assert not window.ollama_check.isEnabled()
        assert not window.ollama_check.isChecked()
        assert window.log_toggle.sizePolicy().horizontalPolicy() == QSizePolicy.Fixed
        assert window.log_toggle.isChecked()
        assert not window.log_view.isHidden()

        window.cd_radio.setChecked(True)
        window.m3u_check.setChecked(False)
        saved = AppConfig.load(config_path)
        assert saved.export_format is ExportFormat.AUDIOCD
        assert not saved.generate_m3u
        assert not saved.use_ollama
    finally:
        window.close()


def test_main_window_model_combo_enabled_when_ollama_available(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    config_path = tmp_path / "config.json"
    window = MainWindow(AppConfig(use_ollama=False), config_path=config_path)
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        assert not window.ollama_model_combo.isEnabled()

        window._on_ollama_status(OllamaStatus(True, ["llama3", "gemma"]))
        assert not window.ollama_check.isChecked()
        assert window.ollama_model_combo.isEnabled()
        assert [
            window.ollama_model_combo.itemText(i)
            for i in range(window.ollama_model_combo.count())
        ] == ["llama3", "gemma"]

        window.ollama_model_combo.setCurrentText("gemma")
        assert window.config.ollama_model == "gemma"
        assert AppConfig.load(config_path).ollama_model == "gemma"
    finally:
        window.close()


class CookiesMessageBoxStub:
    Warning = 1
    AcceptRole = 2
    RejectRole = 3
    choice = "Продолжить"
    texts: list[str] = []
    critical_texts: list[tuple[str, str]] = []

    def __init__(self, parent=None) -> None:
        self.buttons: dict[str, object] = {}

    def setIcon(self, icon) -> None:  # noqa: ANN001
        self.icon = icon

    def setWindowTitle(self, text: str) -> None:
        self.title = text

    def setText(self, text: str) -> None:
        self.text = text
        CookiesMessageBoxStub.texts.append(text)

    def addButton(self, label: str, role) -> object:  # noqa: ANN001
        button = object()
        self.buttons[label] = button
        return button

    def exec(self) -> None:
        return None

    def clickedButton(self) -> object:
        return self.buttons[CookiesMessageBoxStub.choice]

    @classmethod
    def critical(cls, parent, title: str, text: str) -> None:  # noqa: ANN001
        cls.critical_texts.append((title, text))


def test_cookies_dialog_warns_before_picker_and_imports(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "cookies.txt"
    content = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tabc\n"
    source.write_text(content, encoding="utf-8")

    monkeypatch.setattr("ui.cookies_dialog.QMessageBox", CookiesMessageBoxStub)
    CookiesMessageBoxStub.choice = "Продолжить"
    CookiesMessageBoxStub.texts.clear()
    opened: list[bool] = []

    def fake_open(*_args, **_kwargs):  # noqa: ANN002, ANN003
        opened.append(True)
        return str(source), "Cookies (*.txt)"

    monkeypatch.setattr(
        "ui.cookies_dialog.QFileDialog.getOpenFileName", fake_open
    )

    dialog = CookiesDialog()
    selected: list[str] = []
    dialog.cookies_selected.connect(selected.append)

    dialog._choose_file()

    assert opened == [True]
    assert CookiesMessageBoxStub.texts == [DELETE_WARNING]
    assert not source.exists()
    assert len(selected) == 1
    imported = Path(selected[0])
    assert imported.exists()
    assert imported.read_text(encoding="utf-8") == content
    secure_cookies.forget_cookies(imported)
    assert not imported.exists()


def test_cookies_dialog_cancel_keeps_file_and_skips_picker(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "cookies.txt"
    source.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    monkeypatch.setattr("ui.cookies_dialog.QMessageBox", CookiesMessageBoxStub)
    CookiesMessageBoxStub.choice = "Отмена"
    CookiesMessageBoxStub.texts.clear()
    opened: list[bool] = []

    def fake_open(*_args, **_kwargs):  # noqa: ANN002, ANN003
        opened.append(True)
        return str(source), "Cookies (*.txt)"

    monkeypatch.setattr(
        "ui.cookies_dialog.QFileDialog.getOpenFileName", fake_open
    )

    dialog = CookiesDialog()
    selected: list[str] = []
    dialog.cookies_selected.connect(selected.append)

    dialog._choose_file()

    assert opened == []
    assert source.exists()
    assert selected == []


def test_cookies_dialog_reports_import_error(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "cookies.txt"
    source.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    monkeypatch.setattr("ui.cookies_dialog.QMessageBox", CookiesMessageBoxStub)
    CookiesMessageBoxStub.choice = "Продолжить"
    CookiesMessageBoxStub.critical_texts.clear()
    monkeypatch.setattr(
        "ui.cookies_dialog.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(source), "Cookies (*.txt)"),
    )

    def fail_import(_path):  # noqa: ANN001
        raise PermissionError("файл занят")

    monkeypatch.setattr(
        "ui.cookies_dialog.secure_cookies.import_cookies", fail_import
    )

    dialog = CookiesDialog()
    selected: list[str] = []
    dialog.cookies_selected.connect(selected.append)

    dialog._choose_file()

    assert selected == []
    assert source.exists()
    assert CookiesMessageBoxStub.critical_texts
    assert "файл занят" in CookiesMessageBoxStub.critical_texts[-1][1]


def test_main_window_forgets_cookie_copy_on_clear_and_close(
    qapp, tmp_path: Path
) -> None:
    first = tmp_path / "first-copy.txt"
    second = tmp_path / "second-copy.txt"
    first.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    second.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
    try:
        window._set_cookies(str(first))
        assert window.cookies_path == first

        window._set_cookies(str(second))
        assert not first.exists()
        assert window.cookies_path == second

        window._clear_cookies()
        assert window.cookies_path is None
        assert not second.exists()
    finally:
        window.close()


def test_main_window_removes_cookie_copy_on_close(qapp, tmp_path: Path) -> None:
    copy = tmp_path / "copy.txt"
    copy.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
    window._set_cookies(str(copy))
    window.close()

    assert not copy.exists()


def test_main_window_files_panel_is_right_of_controls(qapp, tmp_path: Path) -> None:
    window = MainWindow(AppConfig(), config_path=tmp_path / "config.json")
    try:
        assert window.main_splitter.orientation() == Qt.Orientation.Horizontal
        assert window.main_splitter.indexOf(window.controls_scroll) == 0
        assert window.main_splitter.indexOf(window.files_group) == 1
        left, right = window.main_splitter.sizes()
        assert right >= left
    finally:
        window.close()


class SyncScanWorker(QObject):
    folders_ready = Signal(list)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, root, config, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.root = Path(root)
        self.config = config

    def start(self) -> None:
        self.folders_ready.emit(scan_directory(self.root, self.config))
        self.finished.emit()

    def isRunning(self) -> bool:
        return False


class SyncSignatureWorker(QObject):
    signature_ready = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, root, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.root = Path(root)

    def start(self) -> None:
        self.signature_ready.emit(directory_signature(self.root))
        self.finished.emit()

    def isRunning(self) -> bool:
        return False


def test_main_window_rescans_folder_after_external_changes(
    qapp,
    tmp_path: Path,
    source_mp3: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.FolderScanWorker", SyncScanWorker)
    monkeypatch.setattr("ui.main_window.FolderSignatureWorker", SyncSignatureWorker)
    root = tmp_path / "music"
    root.mkdir()

    window = MainWindow(AppConfig(output_dir=root), config_path=tmp_path / "config.json")
    try:
        assert window.track_panel.cards == {}

        target = root / "01 - A - One.mp3"
        shutil.copy2(source_mp3, target)
        write_id3_tags(target, artist="External", title="Edit", album="Album")

        window._refresh_saved_files()
        assert len(window._groups) == 1
        track = window._groups[0].tracks[0]
        assert (track.artist, track.title) == ("External", "Edit")
        assert len(window.track_panel.cards) == 1

        card = next(iter(window.track_panel.cards.values()))
        window._refresh_saved_files()
        assert next(iter(window.track_panel.cards.values())) is card

        target.unlink()
        window._refresh_saved_files()
        assert window.track_panel.cards == {}
        assert window._groups == []
    finally:
        window.close()


def test_main_window_schedules_refresh_when_activated(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    window = MainWindow(AppConfig(output_dir=tmp_path), config_path=tmp_path / "config.json")
    try:
        monkeypatch.setattr(window, "isActiveWindow", lambda: True)
        window._refresh_timer.stop()
        window.changeEvent(QEvent(QEvent.Type.ActivationChange))
        assert window._refresh_timer.isActive()
    finally:
        window.close()


def test_playlist_fetch_error_shown_in_track_window_and_log(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.FolderScanWorker", SyncScanWorker)
    window = MainWindow(AppConfig(output_dir=tmp_path), config_path=tmp_path / "config.json")
    try:
        reason = "[youtube:tab] PLtest: YouTube said: The playlist does not exist."
        window._on_playlist_failed(reason)

        dialog = window._selection_dialog
        assert dialog is not None
        assert not dialog.error_label.isHidden()
        assert dialog.list_widget.isHidden()
        assert reason in dialog.error_label.text()
        assert "плейлист общедоступен" in dialog.error_label.text()
        assert not dialog.download_button.isEnabled()
        assert reason in window.log_view.toPlainText()
        assert window._tracks == []

        tracks = make_tracks()
        window._on_tracks_ready(tracks)
        assert dialog is window._selection_dialog
        assert dialog.error_label.isHidden()
        assert not dialog.list_widget.isHidden()
        assert dialog.download_button.isEnabled()
        assert window._tracks == tracks
    finally:
        window.close()


def test_main_window_stop_button_and_overall_progress(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.DownloadWorker", FakeDownloadWorker)
    monkeypatch.setattr(MainWindow, "_scan_output_dir", lambda self: None)
    FakeDownloadWorker.created.clear()

    window = MainWindow(
        AppConfig(output_dir=tmp_path / "music"),
        config_path=tmp_path / "config.json",
    )
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        assert not window.stop_button.isEnabled()
        tracks = make_tracks()[:2]
        window._start_download(tracks)
        worker = FakeDownloadWorker.created[-1]

        assert window.stop_button.isEnabled()
        assert window.overall_progress_bar.maximum() == 2
        assert window.overall_progress_bar.value() == 0
        assert window.overall_label.text() == "Треки: 0 / 2"

        window._on_track_done(tracks[0])
        window._on_track_done(tracks[0])  # повторно не учитывается
        assert window.overall_progress_bar.value() == 1
        assert window.overall_label.text() == "Треки: 1 / 2"

        window._on_track_download_failed(tracks[1], "boom")
        assert window.overall_progress_bar.value() == 2
        assert window.overall_label.text() == "Треки: 2 / 2"

        window._stop_download()
        assert worker.cancel_calls == 1
        assert not window.stop_button.isEnabled()

        window._on_download_cancelled()
        assert "остановлено" in window.status_label.text().lower()
        assert not window.stop_button.isEnabled()
    finally:
        window.close()
