"""Безопасный импорт cookies: исходный файл удаляется, копия живёт до выхода."""

from __future__ import annotations

import atexit
import os
import tempfile
from pathlib import Path

COOKIE_TEMP_PREFIX = "ytpd-cookies-"


def import_cookies(source: Path | str) -> Path:
    """Читает cookies во временный файл приложения и удаляет исходный файл.

    Возвращает путь к внутренней копии. Если скопировать или удалить исходник
    не удалось, временный файл очищается, а исключение пробрасывается вызывающему.
    """
    source_path = Path(source)
    if not source_path.is_file():
        raise FileNotFoundError(f"Файл cookies не найден: {source_path}")

    data = source_path.read_bytes()
    descriptor, name = tempfile.mkstemp(prefix=COOKIE_TEMP_PREFIX, suffix=".txt")
    temp_path = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            # На Windows права задаются через ACL профиля пользователя.
            pass
        source_path.unlink()
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise

    atexit.register(forget_cookies, temp_path)
    return temp_path


def forget_cookies(path: Path | str | None) -> None:
    """Удаляет временную копию cookies, если она ещё существует."""
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
