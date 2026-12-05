"""Визуальный конструктор шаблона имён файлов (DnD + кнопки ←/→)."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.metadata import TrackMeta, build_filename
from core.models import FilenameBlock, FilenameBlockKind, TrackItem

BLOCK_LABELS: dict[FilenameBlockKind, str] = {
    FilenameBlockKind.INDEX: "Номер",
    FilenameBlockKind.ARTIST: "Исполнитель",
    FilenameBlockKind.TITLE: "Название",
    FilenameBlockKind.ALBUM: "Альбом",
    FilenameBlockKind.YEAR: "Год",
    FilenameBlockKind.GENRE: "Жанр",
    FilenameBlockKind.BITRATE: "Битрейт",
    FilenameBlockKind.TEXT: "Текст",
}

DRAG_MIME = "application/x-name-block"

SAMPLE_TRACK = TrackItem(index=1, raw_title="Пример трека")
SAMPLE_META = TrackMeta(
    artist="Bobby Caldwell",
    title="What You Won't Do for Love",
    album="What You Won't Do for Love",
    year=1978,
    genre="R&B",
)


def _label(block: FilenameBlock) -> str:
    base = BLOCK_LABELS[block.kind]
    return f"{base}: {block.text}" if block.kind is FilenameBlockKind.TEXT else base


class NameBlockCard(QFrame):
    """Одна карточка цепочки: мини-кнопки и перетаскивание мышью."""

    def __init__(self, index: int, block: FilenameBlock, parent=None) -> None:
        super().__init__(parent)
        self.index = index
        self.block = block
        self._drag_start = None
        self.setFrameShape(QFrame.StyledPanel)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.OpenHandCursor)

        self.label = QLabel(_label(block))
        self.left_button = QPushButton("←")
        self.right_button = QPushButton("→")
        self.delete_button = QPushButton("×")
        for button in (self.left_button, self.right_button, self.delete_button):
            button.setMaximumWidth(26)
            button.setCursor(Qt.ArrowCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(4)
        layout.addWidget(self.label)
        layout.addWidget(self.left_button)
        layout.addWidget(self.right_button)
        layout.addWidget(self.delete_button)

    def mousePressEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.button() == Qt.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if self._drag_start is not None:
            delta = (event.position().toPoint() - self._drag_start).manhattanLength()
            if delta >= QApplication.startDragDistance():
                mime = QMimeData()
                mime.setData(DRAG_MIME, str(self.index).encode("utf-8"))
                drag = QDrag(self)
                drag.setMimeData(mime)
                drag.exec(Qt.DropAction.MoveAction)
                self._drag_start = None
                return
        super().mouseMoveEvent(event)


class NameBuilder(QWidget):
    template_changed = Signal(list)
    separator_changed = Signal(str)

    def __init__(
        self,
        template: list[FilenameBlock],
        separator: str = " - ",
        extension: str = "mp3",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.blocks = [
            FilenameBlock(block.kind, block.text) for block in template
        ]
        self.separator = separator
        self.extension = extension
        self.cards: list[NameBlockCard] = []
        self._highlighted: NameBlockCard | None = None

        self.chain = QWidget()
        self.chain.setAcceptDrops(True)
        self.chain_layout = QHBoxLayout(self.chain)
        self.chain_layout.setContentsMargins(0, 0, 0, 0)
        self.chain_layout.addStretch(1)

        self.add_button = QPushButton("+")
        self.add_button.setMaximumWidth(30)
        self.add_button.clicked.connect(self._open_add_menu)

        self.separator_combo = QComboBox()
        self.separator_combo.setEditable(True)
        self.separator_combo.addItems([" - ", "_", ".", " "])
        self.separator_combo.setCurrentText(separator)
        self.separator_combo.currentTextChanged.connect(self._on_separator_changed)

        chain_row = QHBoxLayout()
        chain_row.addWidget(self.chain)
        chain_row.addWidget(self.add_button)
        chain_row.addStretch(1)

        separator_row = QHBoxLayout()
        separator_row.addStretch(1)
        separator_row.addWidget(QLabel("Разделитель:"))
        separator_row.addWidget(self.separator_combo)

        self.preview_label = QLabel()
        self.preview_label.setWordWrap(True)
        self.warning_label = QLabel(
            "⚠ Без блока «Номер» возможны конфликты одинаковых имён файлов и пропадёт "
            "возможность произвольной сортировки"
        )
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #b00020; font-weight: bold;")
        self.warning_label.hide()

        root = QVBoxLayout(self)
        root.addLayout(chain_row)
        root.addLayout(separator_row)
        root.addWidget(QLabel("Предпросмотр:"))
        root.addWidget(self.preview_label)
        root.addWidget(self.warning_label)

        self._rebuild_cards()

    # ----------------------------------------------------------- public API

    @property
    def template(self) -> list[FilenameBlock]:
        return [FilenameBlock(block.kind, block.text) for block in self.blocks]

    def set_extension(self, extension: str) -> None:
        if extension != self.extension:
            self.extension = extension
            self._refresh_preview()

    # ------------------------------------------------------------- cards UI

    def _rebuild_cards(self) -> None:
        while self.chain_layout.count():
            item = self.chain_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.cards = []

        for index, block in enumerate(self.blocks):
            card = NameBlockCard(index, block, self.chain)
            self.cards.append(card)
            self.chain_layout.insertWidget(index, card)
            card.left_button.setEnabled(index > 0)
            card.right_button.setEnabled(index < len(self.blocks) - 1)
            card.delete_button.setEnabled(len(self.blocks) > 1)
            card.left_button.clicked.connect(partial(self._move_block, index, -1))
            card.right_button.clicked.connect(partial(self._move_block, index, 1))
            card.delete_button.clicked.connect(partial(self._remove_block, index))
        self._highlighted = None
        self._refresh_preview()

    def _emit_changes(self) -> None:
        self.template_changed.emit(self.template)
        self.separator_changed.emit(self.separator)

    def _refresh_preview(self) -> None:
        name = build_filename(
            track=SAMPLE_TRACK,
            meta=SAMPLE_META,
            index=1,
            template=self.blocks,
            separator=self.separator,
            extension=self.extension,
        )
        self.preview_label.setText(name)
        self.warning_label.setHidden(
            any(block.kind is FilenameBlockKind.INDEX for block in self.blocks)
        )

    # -------------------------------------------------------------- actions

    def _move_block(self, index: int, direction: int) -> None:
        target = index + direction
        if not (0 <= target < len(self.blocks)):
            return
        self.blocks[index], self.blocks[target] = (
            self.blocks[target],
            self.blocks[index],
        )
        self._rebuild_cards()
        self._emit_changes()

    def _remove_block(self, index: int) -> None:
        if len(self.blocks) <= 1:
            return
        block = self.blocks[index]
        if block.kind is FilenameBlockKind.INDEX:
            answer = QMessageBox.question(
                self,
                "Удалить блок «Номер»?",
                "Без номера возможны конфликты одинаковых имён файлов, а также "
                "пропадёт возможность произвольной сортировки (перемещение и Swap). "
                "Продолжить?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        if block.kind is FilenameBlockKind.TITLE:
            answer = QMessageBox.question(
                self,
                "Удалить блок «Название»?",
                "Без названия треки будут неразличимы в плеере и могут "
                "дублироваться. Продолжить?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        self.blocks.pop(index)
        self._rebuild_cards()
        self._emit_changes()

    def _open_add_menu(self) -> None:
        menu = QMenu(self)
        for kind in (
            FilenameBlockKind.INDEX,
            FilenameBlockKind.ARTIST,
            FilenameBlockKind.TITLE,
            FilenameBlockKind.ALBUM,
            FilenameBlockKind.YEAR,
            FilenameBlockKind.GENRE,
            FilenameBlockKind.BITRATE,
        ):
            menu.addAction(BLOCK_LABELS[kind], partial(self._add_block, kind, ""))
        menu.addAction("Свой текст...", self._add_custom_text)
        menu.exec(self.add_button.mapToGlobal(self.add_button.rect().bottomLeft()))

    def _add_block(self, kind: FilenameBlockKind, text: str = "") -> None:
        self.blocks.append(FilenameBlock(kind, text))
        self._rebuild_cards()
        self._emit_changes()

    def _add_custom_text(self) -> None:
        text, accepted = QInputDialog.getText(self, "Свой текст", "Текст блока:")
        if accepted and text.strip():
            self._add_block(FilenameBlockKind.TEXT, text.strip())

    def _on_separator_changed(self, value: str) -> None:
        self.separator = value
        self._refresh_preview()
        self.separator_changed.emit(value)

    # -------------------------------------------------------- drag and drop

    def _card_at(self, position) -> NameBlockCard | None:  # noqa: ANN001 - Qt
        widget = self.chain.childAt(position)
        while widget is not None and not isinstance(widget, NameBlockCard):
            widget = widget.parentWidget()
        return widget if isinstance(widget, NameBlockCard) else None

    def _highlight(self, card: NameBlockCard | None) -> None:
        if self._highlighted is card:
            return
        if self._highlighted is not None:
            self._highlighted.setStyleSheet("")
        self._highlighted = card
        if card is not None:
            card.setStyleSheet("NameBlockCard { border: 2px solid #3daee9; }")

    def dragEnterEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.mimeData().hasFormat(DRAG_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        if event.mimeData().hasFormat(DRAG_MIME):
            self._highlight(self._card_at(event.position().toPoint()))
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        self._highlight(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        self._highlight(None)
        if not event.mimeData().hasFormat(DRAG_MIME):
            return
        try:
            source = int(event.mimeData().data(DRAG_MIME).data().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        card = self._card_at(event.position().toPoint())
        target = self.cards.index(card) if card is not None else len(self.blocks) - 1
        if 0 <= source < len(self.blocks) and source != target:
            block = self.blocks.pop(source)
            self.blocks.insert(target, block)
            self._rebuild_cards()
            self._emit_changes()
        event.acceptProposedAction()

