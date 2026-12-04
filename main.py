"""Точка входа: GUI по умолчанию, консольный режим через --cli."""

from __future__ import annotations

import sys
from pathlib import Path

from core.models import AppConfig

CONFIG_PATH = Path("config.json")


def _maybe_update_ytdlp(arguments: list[str]) -> tuple[list[str], object | None]:
    if "--no-ytdlp-update" in arguments:
        return [arg for arg in arguments if arg != "--no-ytdlp-update"], None
    from core.updater import check_and_update_ytdlp

    result = check_and_update_ytdlp()
    status = getattr(result, "status", "")
    installed = getattr(result, "installed", "") or "unknown"
    latest = getattr(result, "latest", "") or ""
    message = getattr(result, "message", "") or ""
    if status == "updated":
        print(f"[yt-dlp] Обновлён: {installed}")
    elif status == "up_to_date":
        print(f"[yt-dlp] Актуален: {installed}")
    elif status == "failed":
        details = f": {message}" if message else ""
        print(f"[yt-dlp] Не удалось обновить{details}", file=sys.stderr)
    return arguments, result


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    arguments, ytdlp_update_result = _maybe_update_ytdlp(arguments)

    if arguments and arguments[0] == "--cli":
        from cli import main as console_main

        return console_main(arguments[1:])

    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(arguments)
    window = MainWindow(
        AppConfig.load(CONFIG_PATH),
        config_path=CONFIG_PATH,
        ytdlp_update_result=ytdlp_update_result,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
