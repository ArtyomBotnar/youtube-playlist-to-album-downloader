"""Тесты нижней панели: заголовки папок, плитки и переносdashes."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QDropEvent  # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer  # noqa: E402

from core.models import AppConfig, FolderGroup, TrackItem  # noqa: E402
from ui.widgets.folder_header import FolderHeader  # noqa: E402
from ui.widgets.track_card import TRACK_MIME, TrackCard  # noqa: E402
from ui.widgets.track_panel import TrackPanel  # noqa: E402


def make_track(index: int, folder: str = "") -> TrackItem:
    return TrackItem(
        id=f"track-{index}",
        index=index,
        raw_title=f"Artist {index} - Song {index}",
        artist=f"Artist {index}",
        title=f"Song {index}",
        duration_sec=185,
        file_path=Path(f"/tmp/{folder}/0{index} - Track.mp3"),
        folder_name=folder,
    )


def test_folder_header_shows_fill_and_overflow(qapp) -> None:
    group = FolderGroup(name="Disc 01", path=Path("."))
    header = FolderHeader(group)
    header.set_usage("645.2 МБ", "695 МБ")
    assert header.usage_label.text() == "645.2 МБ / 695 МБ"

    header.set_overflow(True)
    assert "ОВЕР" in header.usage_label.text()
    assert "ffebee" in header.styleSheet()
    assert group.overflow

    header.set_overflow(False)
    assert header.usage_label.text() == "645.2 МБ / 695 МБ"
    assert not group.overflow


def test_track_card_editor_modes_and_signals(qapp) -> None:
    track = make_track(1)
    card = TrackCard(track, QMediaPlayer())
    assert card.mode_button.text() == "File name"
    assert card.editor_stack.currentIndex() == 0
    assert card.index_label.text() == "[01]"
    assert "03:05" in card.duration_label.text()

    card.mode_button.click()
    assert card.mode_button.text() == "Tag"
    assert card.editor_stack.currentIndex() == 1

    tags: list[tuple[TrackItem, str, str]] = []
    card.tags_requested.connect(
        lambda item, artist, title: tags.append((item, artist, title))
    )
    card.artist_edit.setText("Новый")
    card.artist_edit.editingFinished.emit()
    assert tags == [(track, "Новый", "Song 1")]

    names: list[str] = []
    card.filename_requested.connect(lambda item, name: names.append(name))
    card.file_edit.setText("renamed.mp3")
    card.file_edit.editingFinished.emit()
    assert names == ["renamed.mp3"]


def test_track_panel_rebuild_and_drop_signal(qapp) -> None:
    config = AppConfig()
    groups = [
        FolderGroup(name="", path=Path("."), tracks=[make_track(1)]),
        FolderGroup(name="Disc 01", path=Path("."), tracks=[make_track(2, "Disc 01")]),
    ]
    panel = TrackPanel(config)
    panel.rebuild(groups)
    assert len(panel.cards) == 2
    assert len(panel.headers) == 2

    source = panel.cards["track-1"]
    target = panel.cards["track-2"]
    source.resize(200, 100)
    target.resize(200, 100)
    mime = QMimeData()
    mime.setData(TRACK_MIME, b"track-1")
    event = QDropEvent(
        QPointF(5, 5),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    moves: list[tuple[str, str, bool]] = []
    panel.move_requested.connect(
        lambda source_id, target_id, before: moves.append(
            (source_id, target_id, before)
        )
    )
    target.dropEvent(event)
    assert moves == [("track-1", "track-2", True)]

    panel.set_swap_source("track-1")
    assert panel.cards["track-1"].swap_button.isChecked()
    assert not panel.cards["track-2"].swap_button.isChecked()
