"""Тесты нижней панели: заголовки папок, плитки и переносdashes."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image  # noqa: E402
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QFontMetrics  # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer  # noqa: E402

from core.models import AppConfig, FolderGroup, TrackItem  # noqa: E402
from ui.widgets.folder_header import FolderHeader  # noqa: E402
from ui.widgets.track_card import (  # noqa: E402
    DEFAULT_CARD_WIDTH,
    MAX_FILE_DISPLAY_CHARS,
    MAX_TAG_DISPLAY_CHARS,
    TRACK_MIME,
    TrackCard,
    elide_to_width,
    saved_files_min_width,
    shorten_text,
)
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
    card.show()
    qapp.processEvents()
    assert card.swap_button.text() == "Поменять местами"
    assert "03:05" in card.duration_label.text()
    assert "[01]" in card.duration_label.text()
    assert card.file_label.isVisible()
    assert not card.file_edit.isVisible()
    assert card.artist_edit.isReadOnly()
    assert card.song_edit.isReadOnly()

    card.file_edit_btn.click()
    qapp.processEvents()
    assert card.file_edit.isVisible()
    assert not card.file_label.isVisible()
    names: list[str] = []
    card.filename_requested.connect(lambda item, name: names.append(name))
    card.file_edit.setText("renamed.mp3")
    card.file_edit.editingFinished.emit()
    qapp.processEvents()
    assert names == ["renamed.mp3"]
    assert not card.file_edit.isVisible()

    card.tags_edit_btn.click()
    qapp.processEvents()
    assert not card.artist_edit.isReadOnly()
    tags: list[tuple[TrackItem, str, str]] = []
    card.tags_requested.connect(
        lambda item, artist, title: tags.append((item, artist, title))
    )
    card.artist_edit.setText("Новый")
    card.song_edit.setText("Трек")
    card.tags_edit_btn.click()  # Сохранить
    qapp.processEvents()
    assert tags == [(track, "Новый", "Трек")]
    assert card.artist_edit.isReadOnly()


def test_track_card_shows_embedded_cover(qapp) -> None:
    buffer = BytesIO()
    Image.new("RGB", (16, 16), (12, 34, 56)).save(buffer, format="PNG")
    track = make_track(1)
    track.cover_bytes = buffer.getvalue()
    card = TrackCard(track, QMediaPlayer())
    card.show()
    qapp.processEvents()

    assert card.cover_label.isVisible()
    assert card.cover_label.size().width() == 48
    pixmap = card.cover_label.pixmap()
    assert pixmap is not None and not pixmap.isNull()

    track.cover_bytes = None
    card.refresh()
    qapp.processEvents()
    assert not card.cover_label.isVisible()
    pixmap = card.cover_label.pixmap()
    assert pixmap is None or pixmap.isNull()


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


def test_stop_playback_recreates_player_and_releases_file(
    qapp, tmp_path: Path, source_mp3: Path
) -> None:
    panel = TrackPanel(AppConfig())
    track = make_track(1)
    track.file_path = source_mp3
    panel.rebuild([FolderGroup(name="", path=tmp_path, tracks=[track])])
    card = panel.cards[track.id]
    old_player = panel.player

    panel.player.setSource(QUrl.fromLocalFile(str(source_mp3)))
    panel.stop_playback()

    assert panel.player is not old_player
    assert card.player is panel.player
    assert panel.player.source() == QUrl()
    source_mp3.unlink()
    assert not source_mp3.exists()


def test_shorten_text_limits_length_with_ellipsis() -> None:
    assert shorten_text("Короткий текст", 80) == "Короткий текст"
    assert shorten_text("abcdefghij", 5) == "ab..."
    shortened = shorten_text("x" * 200, 80)
    assert len(shortened) == 80
    assert shortened.endswith("...")


def test_track_card_limits_displayed_file_and_tags(qapp) -> None:
    track = make_track(1)
    long_file = "F" * 120 + ".mp3"
    track.file_path = Path("/tmp") / long_file
    track.artist = "A" * 100
    track.title = "T" * 100

    card = TrackCard(track, QMediaPlayer())
    card.show()
    qapp.processEvents()

    assert len(card.file_label.text()) <= MAX_FILE_DISPLAY_CHARS
    assert card.file_label.text().endswith("...")
    assert card.file_label.toolTip() == long_file
    assert len(card.artist_label.text()) <= MAX_TAG_DISPLAY_CHARS
    assert card.artist_label.text().endswith("...")
    assert card.artist_label.toolTip() == track.artist
    assert len(card.song_label.text()) <= MAX_TAG_DISPLAY_CHARS
    assert card.song_label.toolTip() == track.title
    assert card.artist_label.isVisible()
    assert not card.artist_edit.isVisible()

    card.file_edit_btn.click()
    qapp.processEvents()
    assert card.file_edit.text() == long_file
    assert card.file_edit.cursorPosition() == len(long_file)

    card.tags_edit_btn.click()
    qapp.processEvents()
    assert card.artist_edit.isVisible()
    assert card.artist_edit.text() == track.artist
    assert card.artist_edit.cursorPosition() == len(track.artist)
    assert card.song_edit.text() == track.title
    assert not card.artist_label.isVisible()


def test_elide_to_width_keeps_text_with_ellipsis(qapp) -> None:
    metrics = QFontMetrics(qapp.font())
    long_text = "Очень длинное название трека " * 5
    result = elide_to_width(long_text, metrics, 160)
    assert result.endswith("...")
    assert metrics.horizontalAdvance(result) <= 160
    assert elide_to_width("Коротко", metrics, 500) == "Коротко"
    assert elide_to_width("Текст", metrics, 0) == ""


def test_track_card_fits_panel_buttons_at_initial_width(qapp) -> None:
    panel = TrackPanel(AppConfig())
    panel.resize(saved_files_min_width(), 500)
    panel.show()
    qapp.processEvents()

    track = make_track(1)
    track.file_path = Path("/tmp") / ("F" * 120 + ".mp3")
    panel.rebuild([FolderGroup(name="", path=Path("."), tracks=[track])])
    qapp.processEvents()

    card = panel.cards[track.id]
    assert saved_files_min_width() == DEFAULT_CARD_WIDTH + 20
    assert not panel.scroll.horizontalScrollBar().isVisible()
    right_edge = card.delete_button.mapTo(
        card, card.delete_button.rect().bottomRight()
    ).x()
    assert right_edge <= card.width()
    assert card.file_label.text().endswith("...")


def test_track_card_grows_with_panel_and_shows_more_text(qapp) -> None:
    panel = TrackPanel(AppConfig())
    panel.resize(saved_files_min_width(), 500)
    panel.show()
    qapp.processEvents()

    track = make_track(1)
    track.file_path = Path("/tmp") / ("F" * 120 + ".mp3")
    panel.rebuild([FolderGroup(name="", path=Path("."), tracks=[track])])
    qapp.processEvents()
    card = panel.cards[track.id]
    initial_width = card.width()
    initial_chars = len(card.file_label.text())

    panel.resize(saved_files_min_width() + 400, 500)
    qapp.processEvents()

    assert initial_width <= panel.width()
    assert card.width() > initial_width
    assert len(card.file_label.text()) > initial_chars
    assert not panel.scroll.horizontalScrollBar().isVisible()
