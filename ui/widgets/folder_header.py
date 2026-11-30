"""Заголовок папки в нижней панели с индикатором заполненности."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from core.models import FolderGroup


class FolderHeader(QWidget):
    """Показывает имя тома, заполнение и подсвечивает переполнение."""

    def __init__(self, group: FolderGroup, parent=None) -> None:
        super().__init__(parent)
        self.group = group
        self.setAcceptDrops(True)
        self._usage_text = "— / —"

        title = group.name or "Корневая папка"
        self.name_label = QLabel(f"📁 {title}")
        self.name_label.setStyleSheet("font-weight: bold;")
        self.usage_label = QLabel()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.addWidget(self.name_label)
        layout.addStretch(1)
        layout.addWidget(self.usage_label)

        self.set_usage("—", "—")
        self.set_overflow(group.overflow)

    def set_usage(self, used: str, limit: str) -> None:
        self._usage_text = f"{used} / {limit}"
        self.usage_label.setText(self._usage_text)
        self.usage_label.setToolTip(f"Занято: {used} из {limit}")

    def set_overflow(self, overflow: bool) -> None:
        self.group.overflow = overflow
        if overflow:
            self.setStyleSheet(
                "FolderHeader { background: #ffebee; border: 1px solid #b00020; }"
            )
            self.usage_label.setText(f"{self._usage_text} (ОВЕР)")
            self.usage_label.setStyleSheet("color: #b00020; font-weight: bold;")
        else:
            self.setStyleSheet(
                "FolderHeader { background: #f2f2f2; border: 1px solid #c8c8c8; }"
            )
            self.usage_label.setText(self._usage_text)
            self.usage_label.setStyleSheet("color: #2e7d32;")
