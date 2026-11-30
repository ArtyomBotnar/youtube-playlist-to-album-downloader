"""Точка входа: GUI по умолчанию, консольный режим через --cli."""

from __future__ import annotations

import sys
from pathlib import Path

from core.models import AppConfig

CONFIG_PATH = Path("config.json")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "--cli":
        from cli import main as console_main

        return console_main(arguments[1:])

    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(arguments)
    window = MainWindow(AppConfig.load(CONFIG_PATH), config_path=CONFIG_PATH)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
