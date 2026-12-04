"""Проверка и обновление yt-dlp при запуске приложения."""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from importlib import metadata


@dataclass
class YtDlpUpdateResult:
    status: str  # up_to_date, updated, failed, skipped
    installed: str = ""
    latest: str = ""
    message: str = ""


def get_installed_version() -> str:
    try:
        return metadata.version("yt-dlp")
    except Exception:
        pass
    try:
        import yt_dlp.version  # type: ignore

        return str(getattr(yt_dlp.version, "__version__", "") or "")
    except Exception:
        return ""


def _version_in_subprocess() -> str:
    """Читает версию в отдельном процессе, чтобы обойти кэш importlib.metadata."""
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from importlib import metadata; "
                    "print(metadata.version('yt-dlp'))"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def get_latest_version(timeout: float = 5.0) -> str:
    request = urllib.request.Request(
        "https://pypi.org/pypi/yt-dlp/json",
        headers={"User-Agent": "YT-Playlist-Downloader"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return str(payload.get("info", {}).get("version") or "")


def check_and_update_ytdlp(timeout: float = 120.0) -> YtDlpUpdateResult:
    """Обновляет yt-dlp через pip, если доступна новая версия."""
    if getattr(sys, "frozen", False):
        return YtDlpUpdateResult(
            "skipped",
            installed=get_installed_version(),
            message="Автообновление недоступно в собранном приложении",
        )

    installed = get_installed_version()
    try:
        latest = get_latest_version(timeout=min(timeout, 10.0))
    except Exception as exc:
        return YtDlpUpdateResult(
            "failed", installed=installed, message=f"Не удалось проверить версию: {exc}"
        )

    if installed and latest and installed == latest:
        return YtDlpUpdateResult("up_to_date", installed=installed, latest=latest)

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return YtDlpUpdateResult(
            "failed",
            installed=installed,
            latest=latest,
            message=f"Не удалось запустить pip: {exc}",
        )

    if proc.returncode != 0:
        details = (proc.stderr or proc.stdout or "").strip()
        details = details[-500:] if details else "pip завершился с ошибкой"
        return YtDlpUpdateResult(
            "failed", installed=installed, latest=latest, message=details
        )

    new_version = _version_in_subprocess() or get_installed_version()
    if latest and new_version == latest:
        return YtDlpUpdateResult("updated", installed=new_version, latest=latest)
    if installed and new_version and new_version != installed:
        return YtDlpUpdateResult("updated", installed=new_version, latest=latest)
    if installed and new_version == installed and latest and installed != latest:
        return YtDlpUpdateResult(
            "failed",
            installed=installed,
            latest=latest,
            message="pip завершился успешно, но версия yt-dlp не изменилась",
        )
    return YtDlpUpdateResult("up_to_date", installed=new_version or installed, latest=latest)
