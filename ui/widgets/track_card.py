"""Плитка сохранённого трека: мини-плеер, редактор, Swap, Delete и DnD."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QUrl, Signal
from PySide6.QtGui import QDrag
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import TrackItem

TRACK_MIME = "application/x-yt-track-id"


class TrackCard(QFrame):
    """Одна строка списка с общим плеером и инлайн-редактором."""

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
        self._editor_mode = "tag"
        self._updating = False

        self.play_button = QPushButton("▶")
        self.play_button.setMaximumWidth(28)
        self.play_button.clicked.connect(self._toggle_play)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 100)
        self.seek_slider.setEnabled(False)
        self.seek_slider.sliderMoved.connect(self._seek)

        self.index_label = QLabel()
        self.title_label = QLabel()
        self.duration_label = QLabel()

        self.mode_button = QPushButton("File name")
        self.mode_button.clicked.connect(self._toggle_mode)
        self.swap_button = QPushButton("⇅ Swap")
        self.swap_button.setCheckable(True)
        self.swap_button.clicked.connect(lambda: self.swap_requested.emit(self.track))
        self.delete_button = QPushButton("Удалить")
        self.delete_button.clicked.connect(
            lambda: self.delete_requested.emit(self.track)
        )

        self.artist_edit = QLineEdit()
        self.song_edit = QLineEdit()
        self.file_edit = QLineEdit()
        self.artist_edit.editingFinished.connect(self._commit_tags)
        self.song_edit.editingFinished.connect(self._commit_tags)
        self.file_edit.editingFinished.connect(self._commit_filename)

        tag_editor = QWidget()
        tag_form = QFormLayout(tag_editor)
        tag_form.setContentsMargins(0, 0, 0, 0)
        tag_form.addRow("Исп:", self.artist_edit)
        tag_form.addRow("Назв:", self.song_edit)

        self.editor_stack = QStackedWidget()
        self.editor_stack.addWidget(tag_editor)
        self.editor_stack.addWidget(self.file_edit)

        top = QHBoxLayout()
        top.addWidget(self.play_button)
        top.addWidget(self.seek_slider)
        top.addWidget(self.index_label)
        top.addWidget(self.title_label, stretch=1)
        top.addWidget(self.duration_label)

        actions = QHBoxLayout()
        actions.addWidget(self.mode_button)
        actions.addWidget(self.swap_button)
        actions.addWidget(self.delete_button)
        actions.addStretch(1)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.addLayout(top)
        root.addWidget(self.editor_stack)
        root.addLayout(actions)

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.sourceChanged.connect(self._on_external_source)

        self.refresh()

    # ----------------------------------------------------------- display

    def refresh(self) -> None:
        track = self.track
        self.index_label.setText(f"[{track.index:02d}]")
        self.title_label.setText(track.display_name)
        seconds = track.duration_sec
        self.duration_label.setText(f"{seconds // 60:02d}:{seconds % 60:02d}")
        with _blocked(self.artist_edit, self.song_edit, self.file_edit):
            self.artist_edit.setText(track.artist or track.channel)
            self.song_edit.setText(track.title or track.raw_title)
            self.file_edit.setText(track.file_path.name if track.file_path else "")

    def set_swap_active(self, active: bool) -> None:
        self.swap_button.setChecked(active)
        self.swap_button.setStyleSheet(
            "QPushButton:checked { background: #3daee9; color: white; }"
            if active
            else ""
        )

    # ------------------------------------------------------------ player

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

    def _toggle_mode(self) -> None:
        if self._editor_mode == "tag":
            self._editor_mode = "filename"
            self.mode_button.setText("Tag")
            self.editor_stack.setCurrentIndex(1)
        else:
            self._editor_mode = "tag"
            self.mode_button.setText("File name")
            self.editor_stack.setCurrentIndex(0)

    def _commit_tags(self) -> None:
        artist = self.artist_edit.text().strip()
        title = self.song_edit.text().strip()
        if artist != (self.track.artist or self.track.channel) or title != (
            self.track.title or self.track.raw_title
        ):
            self.tags_requested.emit(self.track, artist, title)

    def _commit_filename(self) -> None:
        name = self.file_edit.text().strip()
        if self.track.file_path and name != self.track.file_path.name:
            self.filename_requested.emit(self.track, name)

    # ---------------------------------------------------------- drag/drop

    def mousePressEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.button() == Qt.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if self._drag_start is not None:
            delta = (event.position().toPoint() - self._drag_start).manhattanLength()
            if delta >= QApplication.startDragDistance():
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
        if event.mimeData().hasFormat(TRACK_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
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
