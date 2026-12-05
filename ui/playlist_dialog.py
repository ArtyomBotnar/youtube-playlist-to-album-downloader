"""Кэшируемый диалог предпросмотра и отбора треков из плейлиста."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from core.models import TrackItem


class PlaylistSelectionDialog(QDialog):
    """Окно отбора. Экземпляр переиспользуется до смены ссылки на плейлист."""

    download_requested = Signal(list)
    selection_changed = Signal(list)

    def __init__(self, tracks: list[TrackItem], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Отбор треков из плейлиста")
        self.resize(760, 560)
        self.tracks = tracks

        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QListWidget.ExtendedSelection)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setAlignment(Qt.AlignCenter)
        self.error_label.setStyleSheet("color: #b00020; padding: 16px;")
        self.error_label.hide()

        self.check_button = QPushButton("Check")
        self.uncheck_button = QPushButton("Uncheck")
        self.invert_button = QPushButton("Invert checks")
        self.download_button = QPushButton("Скачать")
        self.cancel_button = QPushButton("Отмена")

        controls = QHBoxLayout()
        controls.addWidget(self.check_button)
        controls.addWidget(self.uncheck_button)
        controls.addWidget(self.invert_button)
        controls.addStretch(1)
        controls.addWidget(
            QLabel("Shift+LMB — диапазон, Ctrl+LMB — отдельные строки")
        )

        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.download_button)
        actions.addWidget(self.cancel_button)

        self.summary_label = QLabel()
        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.error_label)
        layout.addLayout(controls)
        layout.addWidget(self.list_widget)
        layout.addLayout(actions)

        self.list_widget.itemChanged.connect(self._update_summary)
        self.check_button.clicked.connect(lambda: self._set_checked(True))
        self.uncheck_button.clicked.connect(lambda: self._set_checked(False))
        self.invert_button.clicked.connect(self._invert_checked)
        self.download_button.clicked.connect(self._accept_download)
        self.cancel_button.clicked.connect(self.reject)

        self._populate()

    def _toggle_actions(self, enabled: bool) -> None:
        for button in (
            self.check_button,
            self.uncheck_button,
            self.invert_button,
            self.download_button,
        ):
            button.setEnabled(enabled)

    def set_error(self, message: str) -> None:
        """Показывает причину, по которой список треков не получен."""
        self.tracks = []
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        self.list_widget.blockSignals(False)
        self.list_widget.hide()
        self.summary_label.clear()
        self.error_label.setText(message)
        self.error_label.show()
        self._toggle_actions(False)

    def set_tracks(self, tracks: list[TrackItem]) -> None:
        """Заменяет содержимое после успешного получения списка."""
        self.tracks = tracks
        self.error_label.hide()
        self.list_widget.show()
        self._toggle_actions(True)
        self._populate()

    def _populate(self) -> None:
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for track in self.tracks:
            minutes, seconds = divmod(track.duration_sec, 60)
            duration = f"{minutes:02d}:{seconds:02d}" if track.duration_sec else "--:--"
            label = f"{track.index:02d}. {track.raw_title}    ({duration})"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, track)
            flags = Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
            if track.is_available:
                flags |= Qt.ItemIsEnabled
                item.setCheckState(Qt.Checked if track.is_selected else Qt.Unchecked)
            else:
                item.setCheckState(Qt.Unchecked)
                item.setForeground(Qt.gray)
            item.setFlags(flags)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)
        self._update_summary()

    @staticmethod
    def _item_enabled(item: QListWidgetItem) -> bool:
        return bool(item.flags() & Qt.ItemIsEnabled)

    def _checked_items(self) -> list[QListWidgetItem]:
        return [
            item
            for item in (
                self.list_widget.item(row)
                for row in range(self.list_widget.count())
            )
            if item.checkState() == Qt.Checked and self._item_enabled(item)
        ]

    def _selected_items(self) -> list[QListWidgetItem]:
        return [item for item in self.list_widget.selectedItems() if self._item_enabled(item)]

    def _set_checked(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for item in self._selected_items():
            item.setCheckState(state)
        self._update_summary()

    def _invert_checked(self) -> None:
        # Инверсия применяется ко всем доступным трекам, а не только к выделенным.
        for row in range(self.list_widget.count()):
            item = self.list_widget.item(row)
            if self._item_enabled(item):
                item.setCheckState(
                    Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
                )
        self._update_summary()

    def _update_summary(self) -> None:
        checked = self._checked_items()
        total_seconds = sum(
            item.data(Qt.UserRole).duration_sec for item in checked
        )
        available = sum(
            1
            for row in range(self.list_widget.count())
            if self._item_enabled(self.list_widget.item(row))
        )
        self.summary_label.setText(
            f"Выбрано: {len(checked)} из {available} | ~{total_seconds // 60} мин"
        )
        for item in checked:
            track = item.data(Qt.UserRole)
            if track is not None:
                track.is_selected = True
        for row in range(self.list_widget.count()):
            item = self.list_widget.item(row)
            if self._item_enabled(item) and item.checkState() == Qt.Unchecked:
                track = item.data(Qt.UserRole)
                if track is not None:
                    track.is_selected = False
        self.selection_changed.emit(self.selected_tracks())

    def selected_tracks(self) -> list[TrackItem]:
        """Возвращает отмеченные доступные треки в порядке плейлиста."""
        selected: list[TrackItem] = []
        for item in self._checked_items():
            track = item.data(Qt.UserRole)
            if track is not None:
                selected.append(track)
        return selected

    def _accept_download(self) -> None:
        selected = self.selected_tracks()
        if not selected:
            return
        self.download_requested.emit(selected)
        self.accept()
