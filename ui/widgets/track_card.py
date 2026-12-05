"""Плитка сохранённого трека: мини-плеер, редактор, Swap, Delete и DnD."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QUrl, Signal
from PySide6.QtGui import QDrag, QImage, QPixmap
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSizePolicy,
    QVBoxLayout,
)

from core.models import TrackItem

TRACK_MIME = "application/x-yt-track-id"
MAX_FILE_DISPLAY_CHARS = 80
MAX_TAG_DISPLAY_CHARS = 40
ELLIPSIS = "..."
DEFAULT_CARD_WIDTH = 760
MIN_FILE_LABEL_WIDTH = 80
MIN_TAG_LABEL_WIDTH = 60


def shorten_text(text: str, limit: int) -> str:
    """Обрезает текст до ``limit`` символов, добавляя троеточие в конце."""
    value = str(text or "")
    if limit <= 0 or len(value) <= limit:
        return value
    if limit <= len(ELLIPSIS):
        return ELLIPSIS[:limit]
    return value[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS


def elide_to_width(text: str, metrics, width: int) -> str:  # noqa: ANN001
    """Обрезает текст по ширине, чтобы он всегда заканчивался троеточием."""
    value = str(text or "")
    if not value or width <= 0:
        return ""
    if metrics.horizontalAdvance(value) <= width:
        return value
    available = width - metrics.horizontalAdvance(ELLIPSIS)
    if available <= 0:
        return ELLIPSIS
    low, high = 0, len(value)
    while low < high:
        middle = (low + high + 1) // 2
        if metrics.horizontalAdvance(value[:middle]) <= available:
            low = middle
        else:
            high = middle - 1
    return value[:low].rstrip() + ELLIPSIS


def saved_files_min_width() -> int:
    """Начальная ширина панели, при которой плитка помещается целиком.

    Плитка стартует с ``DEFAULT_CARD_WIDTH``, но при растягивании окна
    расширяется вместе с панелью; остальное — отступы, рамки и полоса
    прокрутки.
    """
    return DEFAULT_CARD_WIDTH + 20


class TrackCard(QFrame):
    """Компактная плитка трека: две строки, плеер, редакторы, Swap, Delete, DnD."""

    swap_requested = Signal(object)
    delete_requested = Signal(object)
    tags_requested = Signal(object, str, str)
    filename_requested = Signal(object, str)
    move_requested = Signal(str, str, bool)

    def __init__(
        self,
        track: TrackItem,
        player: QMediaPlayer,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.track = track
        self.player = player
        self.setFrameShape(QFrame.StyledPanel)
        self.setAcceptDrops(True)
        self._drag_start = None
        self._updating = False

        self.cover_label = QLabel()
        self.cover_label.setObjectName("cover_label")
        self.cover_label.setFixedSize(48, 48)
        self.cover_label.setScaledContents(True)
        self.cover_label.hide()

        self.play_button = QPushButton("▶")
        self.play_button.setFixedWidth(30)
        self.play_button.clicked.connect(self._toggle_play)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 100)
        self.seek_slider.setEnabled(False)
        self.seek_slider.sliderMoved.connect(self._seek)
        self.seek_slider.setMinimumWidth(140)

        self.duration_label = QLabel()
        self.duration_label.setMinimumWidth(84)

        self.file_label = QLabel()
        self.file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.file_label.setMinimumWidth(MIN_FILE_LABEL_WIDTH)
        self.file_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.file_edit = QLineEdit()
        self.file_edit.hide()
        self.file_edit.editingFinished.connect(self._commit_filename)
        self.file_edit_btn = QPushButton("Редактировать")
        self.file_edit_btn.setCheckable(True)
        self.file_edit_btn.clicked.connect(self._toggle_file_edit)

        self.swap_button = QPushButton("Поменять местами")
        self.swap_button.setCheckable(True)
        self.swap_button.clicked.connect(lambda: self.swap_requested.emit(self.track))
        self.delete_button = QPushButton("Удалить")
        self.delete_button.clicked.connect(
            lambda: self.delete_requested.emit(self.track)
        )

        self.artist_label = QLabel()
        self.song_label = QLabel()
        self.artist_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.song_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.artist_label.setMinimumWidth(MIN_TAG_LABEL_WIDTH)
        self.song_label.setMinimumWidth(MIN_TAG_LABEL_WIDTH)
        self.artist_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.song_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.artist_edit = QLineEdit()
        self.song_edit = QLineEdit()
        self.artist_edit.setPlaceholderText("Исполнитель")
        self.song_edit.setPlaceholderText("Название трека")
        self.artist_edit.setReadOnly(True)
        self.song_edit.setReadOnly(True)
        self.artist_edit.hide()
        self.song_edit.hide()
        self.artist_edit.editingFinished.connect(self._commit_tags)
        self.song_edit.editingFinished.connect(self._commit_tags)
        self.tags_edit_btn = QPushButton("Редактировать")
        self.tags_edit_btn.setCheckable(True)
        self.tags_edit_btn.clicked.connect(self._toggle_tags_edit)

        self._file_name = ""
        self._file_text = ""
        self._artist_value = ""
        self._title_value = ""
        self._artist_text = ""
        self._title_text = ""

        # Совместимость со старым API тестов/кода.
        self.title_label = self.file_label

        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.play_button)
        top.addWidget(self.seek_slider, 1)
        top.addWidget(self.duration_label)
        top.addWidget(self.file_label, 2)
        top.addWidget(self.file_edit, 2)
        top.addWidget(self.file_edit_btn)
        top.addWidget(self.swap_button)
        top.addWidget(self.delete_button)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        bottom.addWidget(QLabel("Исполнитель:"))
        bottom.addWidget(self.artist_label, 1)
        bottom.addWidget(self.artist_edit, 1)
        bottom.addWidget(QLabel("Название:"))
        bottom.addWidget(self.song_label, 1)
        bottom.addWidget(self.song_edit, 1)
        bottom.addWidget(self.tags_edit_btn)

        content = QVBoxLayout()
        content.setSpacing(4)
        content.addLayout(top)
        content.addLayout(bottom)

        root = QHBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(6)
        root.addWidget(self.cover_label, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(content, 1)

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.sourceChanged.connect(self._on_external_source)

        self.refresh()

    # ----------------------------------------------------------- display

    def refresh(self) -> None:
        track = self.track
        seconds = track.duration_sec
        self.duration_label.setText(
            f"[{track.index:02d}] {seconds // 60:02d}:{seconds % 60:02d}"
        )
        file_name = track.file_path.name if track.file_path else track.display_name
        self._file_name = file_name
        self._file_text = shorten_text(file_name, MAX_FILE_DISPLAY_CHARS)
        self.file_label.setToolTip(file_name)
        self._artist_value = track.artist or track.channel
        self._title_value = track.title or track.raw_title
        with _blocked(self.artist_edit, self.song_edit, self.file_edit):
            self.artist_edit.setText(self._artist_value)
            self.song_edit.setText(self._title_value)
            self.file_edit.setText(track.file_path.name if track.file_path else "")
        self._render_tag_display()
        self._sync_file_editor()
        self._sync_tag_editor()
        self._refresh_cover()

    def _render_tag_display(self) -> None:
        self._artist_text = shorten_text(self._artist_value, MAX_TAG_DISPLAY_CHARS)
        self._title_text = shorten_text(self._title_value, MAX_TAG_DISPLAY_CHARS)
        self.artist_label.setToolTip(self._artist_value)
        self.song_label.setToolTip(self._title_value)
        self._apply_display_texts()

    def _apply_display_texts(self) -> None:
        """Показывает усечённый текст, который всегда влезает в плитку."""
        if not hasattr(self, "file_label"):
            return
        self.file_label.setText(
            elide_to_width(
                self._file_text,
                self.file_label.fontMetrics(),
                max(self.file_label.width() - 2, 0),
            )
        )
        self.artist_label.setText(
            elide_to_width(
                self._artist_text,
                self.artist_label.fontMetrics(),
                max(self.artist_label.width() - 2, 0),
            )
        )
        self.song_label.setText(
            elide_to_width(
                self._title_text,
                self.song_label.fontMetrics(),
                max(self.song_label.width() - 2, 0),
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: ANN001 - Qt-событие
        super().resizeEvent(event)
        self._apply_display_texts()

    def _refresh_cover(self) -> None:
        """Показывает встроенную обложку в левой части плитки."""
        data = self.track.cover_bytes
        image = QImage()
        if not data or not image.loadFromData(data) or image.isNull():
            self.cover_label.clear()
            self.cover_label.hide()
            return
        pixmap = QPixmap.fromImage(image)
        self.cover_label.setPixmap(
            pixmap.scaled(
                self.cover_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.cover_label.show()

    def set_swap_active(self, active: bool) -> None:
        self.swap_button.setChecked(active)
        self.swap_button.setStyleSheet(
            "QPushButton:checked { background: #3daee9; color: white; }"
            if active
            else ""
        )

    # ------------------------------------------------------------ player

    def bind_player(self, player: QMediaPlayer) -> None:
        """Переключает плитку на новый общий плеер после его пересоздания."""
        if player is self.player:
            return
        self.player = player
        player.positionChanged.connect(self._on_position)
        player.durationChanged.connect(self._on_duration)
        player.sourceChanged.connect(self._on_external_source)

    def _url(self) -> QUrl:
        return QUrl.fromLocalFile(str(self.track.file_path or ""))

    def _toggle_play(self) -> None:
        if self.player.source() == self._url() and (
            self.player.playbackState() == QMediaPlayer.PlayingState
        ):
            self.player.pause()
            self.play_button.setText("▶")
            return
        if self.track.file_path is None or not Path(self.track.file_path).exists():
            return
        self.player.setSource(self._url())
        self.player.play()
        self.play_button.setText("❚❚")

    def _seek(self, position: int) -> None:
        if self.player.source() == self._url():
            self.player.setPosition(position)

    def _on_position(self, position: int) -> None:
        if self.player.source() == self._url() and not self._updating:
            self._updating = True
            self.seek_slider.setValue(position)
            self._updating = False

    def _on_duration(self, duration: int) -> None:
        if self.player.source() == self._url():
            self.seek_slider.setEnabled(duration > 0)
            self.seek_slider.setRange(0, max(duration, 1))

    def _on_external_source(self, source: QUrl) -> None:
        if source != self._url():
            self.play_button.setText("▶")

    # ------------------------------------------------------------ editor

    def _toggle_file_edit(self, checked: bool) -> None:
        self._sync_file_editor()
        if checked:
            self.file_edit.setFocus()
            self.file_edit.deselect()
            self.file_edit.end(False)

    def _sync_file_editor(self) -> None:
        editing = self.file_edit_btn.isChecked()
        self.file_label.setVisible(not editing)
        self.file_edit.setVisible(editing)
        self.file_edit_btn.setText("Сохранить" if editing else "Редактировать")

    def _toggle_tags_edit(self, checked: bool) -> None:
        if not checked:
            self._commit_tags()
        self._sync_tag_editor()
        if checked:
            self.artist_edit.setFocus()
            self.artist_edit.deselect()
            self.artist_edit.end(False)

    def _sync_tag_editor(self) -> None:
        editing = self.tags_edit_btn.isChecked()
        self.artist_edit.setReadOnly(not editing)
        self.song_edit.setReadOnly(not editing)
        self.artist_label.setVisible(not editing)
        self.song_label.setVisible(not editing)
        self.artist_edit.setVisible(editing)
        self.song_edit.setVisible(editing)
        self.tags_edit_btn.setText("Сохранить" if editing else "Редактировать")

    def _commit_tags(self) -> None:
        if self.artist_edit.isReadOnly():
            return
        artist = self.artist_edit.text().strip()
        title = self.song_edit.text().strip()
        if artist != self._artist_value or title != self._title_value:
            self._artist_value = artist
            self._title_value = title
            self._render_tag_display()
            self.tags_requested.emit(self.track, artist, title)
        if self.tags_edit_btn.isChecked() and not self.artist_edit.hasFocus() and not self.song_edit.hasFocus():
            self.tags_edit_btn.setChecked(False)
            self._sync_tag_editor()

    def _commit_filename(self) -> None:
        if not self.file_edit_btn.isChecked():
            return
        name = self.file_edit.text().strip()
        if self.track.file_path and name != self.track.file_path.name:
            self.filename_requested.emit(self.track, name)
        self.file_edit_btn.setChecked(False)
        self._sync_file_editor()

    def _reorder_enabled(self) -> bool:
        window = self.window()
        config = getattr(window, "config", None)
        template = getattr(config, "filename_template", None)
        if not template:
            return False
        first = template[0]
        kind = first.kind if hasattr(first, "kind") else first
        return str(getattr(kind, "value", kind)) == "index"

    # ---------------------------------------------------------- drag/drop

    def mousePressEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.button() == Qt.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if self._drag_start is not None:
            delta = (event.position().toPoint() - self._drag_start).manhattanLength()
            if delta >= QApplication.startDragDistance():
                if not self._reorder_enabled():
                    self._drag_start = None
                    return
                mime = QMimeData()
                mime.setData(TRACK_MIME, self.track.id.encode("utf-8"))
                drag = QDrag(self)
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.MoveAction)
                self._drag_start = None
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        self._drag_start = None
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.mimeData().hasFormat(TRACK_MIME) and self._reorder_enabled():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if not self._reorder_enabled():
            return
        try:
            source_id = event.mimeData().data(TRACK_MIME).data().decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return
        before = event.position().y() < self.height() / 2
        self.move_requested.emit(source_id, self.track.id, before)
        event.acceptProposedAction()


class _blocked:
    """Контекстный менеджер: временно глушит сигналы QLineEdit."""

    def __init__(self, *widgets: QLineEdit) -> None:
        self.widgets = widgets

    def __enter__(self) -> None:
        for widget in self.widgets:
            widget.blockSignals(True)

    def __exit__(self, *_args: object) -> None:
        for widget in self.widgets:
            widget.blockSignals(False)
