"""Офлайн-проверки GUI: отбор треков и сохранение настроек (Qt offscreen)."""

from __future__ import annotations

from pathlib import Path

import pytest

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QLabel, QSizePolicy  # noqa: E402

from core.metadata import OllamaStatus  # noqa: E402
from core.models import AppConfig, ExportFormat, TrackItem  # noqa: E402
from ui.cookies_dialog import CookiesDialog  # noqa: E402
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
        self.failed = SignalStub()
        self.finished = SignalStub()
        FakeDownloadWorker.created.append(self)

    def start(self) -> None:
        return None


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
