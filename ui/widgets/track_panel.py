"""Нижняя панель: папки, заголовки и плитки с общим плеером и DnD."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QMimeData, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from core.file_manager import group_fill
from core.models import AppConfig, FolderGroup, TrackItem
from ui.widgets.folder_header import FolderHeader
from ui.widgets.track_card import TRACK_MIME, TrackCard


class TrackPanel(QWidget):
    """Список сохранённых файлов, сгруппированный по папкам."""

    swap_requested = Signal(object)
    delete_requested = Signal(object)
    tags_requested = Signal(object, str, str)
    filename_requested = Signal(object, str)
    move_requested = Signal(str, str, bool)

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.groups: list[FolderGroup] = []
        self.cards: dict[str, TrackCard] = {}
        self.headers: dict[str, FolderHeader] = {}
        self._swap_source: str | None = None

        self.player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.content = QWidget()
        self.layout = QVBoxLayout(self.content)
        self.layout.setContentsMargins(2, 2, 2, 2)
        self.layout.addStretch(1)
        self.scroll.setWidget(self.content)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.scroll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.scroll)

    # -------------------------------------------------------------- build

    def rebuild(self, groups: list[FolderGroup]) -> None:
        self.player.stop()
        while self.layout.count():
            item = self.layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.cards.clear()
        self.headers.clear()
        self.groups = list(groups)

        for group in self.groups:
            header = FolderHeader(group)
            used, limit, overflow = group_fill(group, self.config)
            unit = "мин" if self.config.export_format.value == "audiocd" else "МБ"
            header.set_usage(f"{used:.1f} {unit}", f"{limit:.0f} {unit}")
            header.set_overflow(overflow)
            header.setAcceptDrops(True)
            header.installEventFilter(self)
            self.headers[group.name] = header
            self.layout.addWidget(header)

            for track in group.tracks:
                card = TrackCard(track, self.player, self.content)
                card.swap_requested.connect(self.swap_requested)
                card.delete_requested.connect(self.delete_requested)
                card.tags_requested.connect(self.tags_requested)
                card.filename_requested.connect(self.filename_requested)
                card.move_requested.connect(self.move_requested)
                self.cards[track.id] = card
                self.layout.addWidget(card)

        self.layout.addStretch(1)

    def stop_playback(self) -> None:
        """Останавливает воспроизведение и гарантированно освобождает файл.

        Qt/FFmpeg на Windows иногда держит открытый дескриптор даже после
        ``setSource(QUrl())``, поэтому плеер пересоздаётся: старый объект
        уничтожается и закрывает файл.
        """
        old_player = self.player
        old_player.stop()
        old_player.setSource(QUrl())
        old_player.setAudioOutput(None)

        new_player = QMediaPlayer()
        new_player.setAudioOutput(self.audio_output)
        self.player = new_player
        for card in self.cards.values():
            card.bind_player(new_player)

        try:
            import shiboken6
        except ImportError:  # pragma: no cover - shiboken всегда есть в PySide6
            return
        shiboken6.delete(old_player)

    def find_track(self, track_id: str) -> TrackItem | None:
        for group in self.groups:
            for track in group.tracks:
                if track.id == track_id:
                    return track
        return None

    def group_of(self, track: TrackItem) -> FolderGroup | None:
        return next((group for group in self.groups if track in group.tracks), None)

    def set_swap_source(self, track_id: str | None) -> None:
        self._swap_source = track_id
        for identifier, card in self.cards.items():
            card.set_swap_active(identifier == track_id)

    # ------------------------------------------------------- header drops

    def eventFilter(self, watched, event) -> bool:  # noqa: ANN001 - Qt-сигнал
        if event.type() == QEvent.Drop and watched in self.headers.values():
            group_name = next(
                name for name, header in self.headers.items() if header is watched
            )
            try:
                source_id = (
                    event.mimeData().data(TRACK_MIME).data().decode("utf-8")
                    if isinstance(event.mimeData(), QMimeData)
                    else ""
                )
            except (UnicodeDecodeError, ValueError):
                source_id = ""
            if source_id:
                self.move_requested.emit(source_id, f"group:{group_name}", False)
            return True
        if event.type() == QEvent.DragEnter and watched in self.headers.values():
            if event.mimeData().hasFormat(TRACK_MIME):
                event.acceptProposedAction()
                return True
        return super().eventFilter(watched, event)
