"""Отладочный скрипт: показать доступные форматы yt-dlp для видео.

Используется для диагностики проблем со скачиванием/конвертацией:
показывает `format_id`, контейнер, разрешение/аудио, кодеки и примечания.

Примеры:

    python availableFormatsTest.py
    python availableFormatsTest.py --url "https://www.youtube.com/watch?v=..." --cookies cookies.txt
    python availableFormatsTest.py --url "..." --no-cookies
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yt_dlp


def get_formats_with_cookies(url: str, cookie_path: str | None = None) -> int:
    """Печатает таблицу форматов. Возвращает код выхода (0 — успех)."""
    ydl_opts: dict[str, object] = {
        "quiet": True,
        "no_warnings": True,
    }

    if cookie_path:
        if Path(cookie_path).exists():
            ydl_opts["cookiefile"] = cookie_path
            print(f"Использую cookies: {cookie_path}")
        else:
            print(
                f"Предупреждение: файл '{cookie_path}' не найден. "
                "Продолжаю без cookies.",
                file=sys.stderr,
            )

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            print("Получаю информацию о видео...")
            info = ydl.extract_info(url, download=False)
            formats = info.get("formats", [])

            print(f"\nНазвание: {info.get('title')}")
            print(f"Доступно форматов: {len(formats)}\n")

            print(
                f"{'ID':<10} | {'EXT':<6} | {'RES / AUDIO':<15} | "
                f"{'NOTE':<20} | {'VCODEC':<12} | {'ACODEC':<10}"
            )
            print("-" * 90)

            for fmt in formats:
                f_id = str(fmt.get("format_id", ""))
                ext = str(fmt.get("ext", ""))
                res = (
                    "audio only"
                    if fmt.get("vcodec") == "none"
                    else str(fmt.get("resolution", ""))
                )
                note = str(fmt.get("format_note", ""))
                vcodec = str(fmt.get("vcodec", "none"))
                acodec = str(fmt.get("acodec", "none"))

                print(
                    f"{f_id:<10} | {ext:<6} | {res:<15} | {note:<20} | "
                    f"{vcodec:<12} | {acodec:<10}"
                )
    except Exception as exc:  # noqa: BLE001 - отладочный скрипт должен показать любую ошибку
        print(f"Не удалось получить форматы: {exc}", file=sys.stderr)
        return 1

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Показать доступные форматы yt-dlp для видео YouTube."
    )
    parser.add_argument(
        "--url",
        help="Ссылка на видео. Если не указана, скрипт запросит её интерактивно.",
    )
    parser.add_argument(
        "--cookies",
        default="cookies.txt",
        help="Путь к cookies.txt (по умолчанию: cookies.txt).",
    )
    parser.add_argument(
        "--no-cookies",
        action="store_true",
        help="Не использовать cookies.",
    )
    args = parser.parse_args(argv)

    url = (args.url or "").strip()
    if not url:
        url = input("Вставьте ссылку на видео YouTube: ").strip()
    if not url:
        print("Ссылка не указана.", file=sys.stderr)
        return 2

    cookie_path = None if args.no_cookies else args.cookies
    return get_formats_with_cookies(url, cookie_path)


if __name__ == "__main__":
    raise SystemExit(main())
