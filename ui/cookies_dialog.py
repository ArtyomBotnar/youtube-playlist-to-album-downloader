"""Диалог подключения cookies с предупреждениями безопасности."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from core import secure_cookies

DELETE_WARNING = (
    "В целях безопасности файл, содержащий cookies будет удалён "
    "после импорта в приложение."
)


class CookiesDialog(QDialog):
    cookies_selected = Signal(str)
    cookies_cleared = Signal()

    def __init__(
        self, current_path: Path | str | None = None, parent=None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Подключить cookies")
        self.setMinimumWidth(560)

        warning = QLabel(
            "ВНИМАНИЕ: cookies.txt содержит авторизационную сессию вашего "
            "аккаунта Google/YouTube. Ни в коем случае не передавайте файл "
            "третьим лицам и не публикуйте его в открытом доступе."
        )
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #b00020; font-weight: bold;")

        instructions = QLabel(
            "Как получить файл:\n"
            "1. Установите расширение «Get cookies.txt LOCALLY» для Chrome/Firefox.\n"
            "2. Войдите в YouTube и откройте расширение.\n"
            "3. Экспортируйте куки в формате Netscape и сохраните файл cookies.txt.\n\n"
            "После обновления страницы YouTube или повторного входа в аккаунт "
            "токен сессии обновляется: ранее выгруженный файл становится "
            "неактуальным. Повторите экспорт.\n\n"
            "После импорта исходный файл будет удалён с компьютера "
            "без возможности восстановления."
        )
        instructions.setWordWrap(True)

        self.status_label = QLabel(
            "Сейчас подключён: cookies импортированы"
            if current_path
            else "Сейчас подключён: файл не задан"
        )

        choose_button = QPushButton("Выбрать файл cookies.txt...")
        detach_button = QPushButton("Отключить")
        detach_button.setEnabled(bool(current_path))
        close_button = QPushButton("Закрыть")

        buttons = QHBoxLayout()
        buttons.addWidget(choose_button)
        buttons.addWidget(detach_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(warning)
        layout.addWidget(instructions)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)

        choose_button.clicked.connect(self._choose_file)
        detach_button.clicked.connect(self._detach)
        close_button.clicked.connect(self.reject)

    def _choose_file(self) -> None:
        if not self._confirm_deletion():
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Выбрать cookies.txt",
            "",
            "Cookies (*.txt);;Все файлы (*.*)",
        )
        if not path:
            return
        try:
            imported = secure_cookies.import_cookies(path)
        except OSError as exc:
            QMessageBox.critical(
                self,
                "Ошибка импорта cookies",
                f"Не удалось импортировать файл:\n{exc}",
            )
            return
        self.status_label.setText("Сейчас подключён: cookies импортированы")
        self.cookies_selected.emit(str(imported))
        self.accept()

    def _confirm_deletion(self) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Импорт cookies")
        box.setText(DELETE_WARNING)
        proceed = box.addButton("Продолжить", QMessageBox.AcceptRole)
        box.addButton("Отмена", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is proceed

    def _detach(self) -> None:
        self.status_label.setText("Сейчас подключён: файл не задан")
        self.cookies_cleared.emit()
        self.accept()
