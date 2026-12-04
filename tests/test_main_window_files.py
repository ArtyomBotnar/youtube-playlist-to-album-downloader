"""Офлайн-проверки нижней панели главного окна (редактор, Swap, DnD)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from PySide6.QtCore import QUrl  # noqa: E402

from core.file_manager import scan_directory
from core.metadata import OllamaStatus, read_id3_tags, write_id3_tags
from core.models import (
    AppConfig,
    ExportFormat,
    FilenameBlock,
    FilenameBlockKind,
    TrackItem,
)
from ui.main_window import MainWindow  # noqa: E402


class SignalStub:
    def connect(self, *_args, **_kwargs) -> None:
        return None


class FolderScanStub:
    """Не запускает фоновое сканирование в тестах."""

    def __init__(self, *_args, **_kwargs) -> None:
        self.folders_ready = SignalStub()
        self.failed = SignalStub()
        self.finished = SignalStub()

    def start(self) -> None:
        return None


class CheckboxStub:
    checked = False

    def isChecked(self) -> bool:
        return CheckboxStub.checked


class DialogStub:
    AcceptRole = 1
    ActionRole = 2
    RejectRole = 3
    DestructiveRole = 4
    choice = "Отмена"
    texts: list[str] = []

    def __init__(self, parent=None) -> None:
        self.buttons: dict[str, object] = {}
        self.checkbox = CheckboxStub()

    def setWindowTitle(self, text: str) -> None:
        self.title = text

    def setText(self, text: str) -> None:
        DialogStub.texts.append(text)

    def setCheckBox(self, checkbox) -> None:  # noqa: ANN001
        self.checkbox = checkbox

    def addButton(self, label: str, role) -> object:  # noqa: ANN001
        button = object()
        self.buttons[label] = button
        return button

    def exec(self) -> None:
        return None

    def clickedButton(self) -> object:
        return self.buttons[DialogStub.choice]


@pytest.fixture
def window(qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.FolderScanWorker", FolderScanStub)
    monkeypatch.setattr("ui.main_window.QMessageBox", DialogStub)
    app = MainWindow(
        AppConfig(output_dir=tmp_path / "music"), config_path=tmp_path / "config.json"
    )
    yield app
    app.close()


def copy_track(source: Path, target: Path, artist: str, title: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    write_id3_tags(target, artist=artist, title=title, album="Album")
    return target


def test_main_window_edits_tags_and_filename(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    track = groups[0].tracks[0]

    window._on_tags_requested(track, "Новый исполнитель", "Новое название")
    assert read_id3_tags(track.file_path)["artist"] == "Новый исполнитель"
    assert read_id3_tags(track.file_path)["title"] == "Новое название"

    window._on_filename_requested(track, "переименованный.mp3")
    assert track.file_path.name == "переименованный.mp3"
    playlist = (root / "Playlist.m3u8").read_text(encoding="utf-8")
    assert "переименованный.mp3" in playlist
    assert "01 - A - One.mp3" not in playlist


def test_main_window_stops_player_before_rename(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    track = groups[0].tracks[0]

    window.track_panel.player.setSource(QUrl.fromLocalFile(str(file)))
    assert window.track_panel.player.source() == QUrl.fromLocalFile(str(file))

    window._on_filename_requested(track, "renamed.mp3")

    assert window.track_panel.player.source() == QUrl()
    assert track.file_path.name == "renamed.mp3"
    assert "Воспроизведение остановлено" in window.log_view.toPlainText()


def test_main_window_delete_renumbers_remaining_files_and_releases_player(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    first_file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    second_file = copy_track(source_mp3, root / "02 - B - Two.mp3", "B", "Two")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    DialogStub.choice = "Удалить"

    # Плеер держит второй файл, который после удаления первого должен быть
    # переименован из 02 в 01. Перед изменением файлов плеер надо остановить.
    window.track_panel.player.setSource(QUrl.fromLocalFile(str(second_file)))
    assert window.track_panel.player.source() == QUrl.fromLocalFile(str(second_file))

    window._on_delete_requested(groups[0].tracks[0])

    assert not first_file.exists()
    assert window.track_panel.player.source() == QUrl()
    remaining = groups[0].tracks
    assert len(remaining) == 1
    assert remaining[0].index == 1
    assert remaining[0].file_path.name == "01 - B - Two.mp3"
    assert remaining[0].file_path.exists()
    assert not second_file.exists()


def test_main_window_delete_dialog_and_checkbox(
    window: MainWindow, tmp_path: Path, source_mp3: Path, monkeypatch
) -> None:
    root = tmp_path / "music"
    file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    track = groups[0].tracks[0]
    monkeypatch.setattr("ui.main_window.QCheckBox", lambda parent=None: CheckboxStub())

    DialogStub.choice = "Отмена"
    CheckboxStub.checked = False
    window._on_delete_requested(track)
    assert file.exists()
    assert len(groups[0].tracks) == 1

    DialogStub.choice = "Удалить"
    CheckboxStub.checked = True
    window._on_delete_requested(track)
    assert not file.exists()
    assert groups[0].tracks == []
    assert not window.config.ask_before_delete


def test_main_window_delete_button_removes_file_and_releases_player(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    track = groups[0].tracks[0]
    DialogStub.choice = "Удалить"

    window.track_panel.player.setSource(QUrl.fromLocalFile(str(file)))
    assert window.track_panel.player.source() == QUrl.fromLocalFile(str(file))

    window.track_panel.cards[track.id].delete_button.click()

    assert not file.exists()
    assert groups[0].tracks == []
    assert window.track_panel.player.source() == QUrl()


def test_main_window_delete_reports_locked_file(
    window: MainWindow,
    tmp_path: Path,
    source_mp3: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "music"
    file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    DialogStub.choice = "Удалить"

    def locked(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("файл занят другим процессом")

    monkeypatch.setattr("ui.main_window.file_manager.delete_track", locked)
    window._on_delete_requested(groups[0].tracks[0])

    assert file.exists()
    assert "Не удалось удалить файл" in window.status_label.text()


def test_main_window_after_change_generates_cue_only_for_audio_cd(
    window: MainWindow,
    tmp_path: Path,
    source_mp3: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "music"
    copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    window.config.export_format = ExportFormat.AUDIOCD
    window._on_folders_ready(scan_directory(root, window.config))

    calls: list[bool] = []

    def refresh(_groups, _root, _config, *, generate_cue: bool = False) -> list:
        calls.append(generate_cue)
        return []

    monkeypatch.setattr("ui.main_window.file_manager.refresh_playlists", refresh)

    window._after_file_change()
    assert calls == [True]

    window.config.export_format = ExportFormat.MP3
    window._after_file_change()
    assert calls == [True, False]


def test_main_window_swap_moves_files_between_folders(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, root / "Disc 01" / "01 - B - Two.mp3", "B", "Two")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    first, second = groups[0].tracks[0], groups[1].tracks[0]

    window._on_swap_requested(first)
    assert window._swap_source == first.id
    assert window.track_panel.cards[first.id].swap_button.isChecked()

    window.track_panel.player.setSource(QUrl.fromLocalFile(str(first.file_path)))
    window._on_swap_requested(second)
    assert window._swap_source is None
    assert window.track_panel.player.source() == QUrl()
    assert first.folder_name == "Disc 01"
    assert second.folder_name == ""
    assert first.file_path.parent == root / "Disc 01"
    assert second.file_path.parent == root
    assert first in groups[1].tracks and second in groups[0].tracks


def test_main_window_move_overflow_dialog(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, root / "Disc 01" / "01 - B - Two.mp3", "B", "Two")
    window.config.split_enabled = True
    window.config.split_limit_mb = 256
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    source: TrackItem = groups[0].tracks[0]
    source.file_size_bytes = 300 * 1024 * 1024

    DialogStub.choice = "Отменить перенос"
    window._on_move_requested(source.id, "group:Disc 01", False)
    assert source in groups[0].tracks
    assert source.file_path.parent == root

    window.track_panel.player.setSource(QUrl.fromLocalFile(str(source.file_path)))
    DialogStub.choice = "Игнорировать"
    window._on_move_requested(source.id, "group:Disc 01", False)
    assert window.track_panel.player.source() == QUrl()
    assert source in groups[1].tracks
    assert source.file_path.parent == root / "Disc 01"
    assert "ffebee" in window.track_panel.headers["Disc 01"].styleSheet()


def test_main_window_blocks_reorder_without_index_first(
    window: MainWindow, tmp_path: Path, source_mp3: Path
) -> None:
    root = tmp_path / "music"
    copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, root / "02 - B - Two.mp3", "B", "Two")
    groups = scan_directory(root, window.config)
    window._on_folders_ready(groups)
    window.config.filename_template = [
        FilenameBlock(FilenameBlockKind.ARTIST),
        FilenameBlock(FilenameBlockKind.TITLE),
    ]
    first, second = groups[0].tracks

    window._on_swap_requested(first)
    assert window._swap_source is None
    assert first.index == 1 and second.index == 2

    window._on_move_requested(second.id, first.id, True)
    assert [t.file_path.name for t in groups[0].tracks] == [
        "01 - A - One.mp3",
        "02 - B - Two.mp3",
    ]
def test_main_window_logs_track_download_failure_and_ytdlp_hint(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ui.main_window.QMessageBox", DialogStub)
    track = TrackItem(id="1", index=1, raw_title="A - B", artist="A", title="B")

    window._on_track_download_failed(
        track,
        "ERROR: [youtube] h73KXh4RkjA: Requested format is not available. Use --list-formats",
    )

    log = window.log_view.toPlainText()
    assert "A - B" in log
    assert "Requested format is not available" in log
    assert log.count("yt-dlp") >= 1
