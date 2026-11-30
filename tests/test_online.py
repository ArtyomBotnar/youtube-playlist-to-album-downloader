"""Опциональные онлайн-проверки с реальными данными.

Запуск: YT_TEST_ONLINE=1 YT_TEST_PLAYLIST_URL=... pytest -m online
Не включайте cookies и ссылки на приватные плейлисты в репозиторий.
"""

from __future__ import annotations

import os

import pytest

from core.downloader import YtDlpDownloader
from core.metadata import detect_ollama

pytestmark = [
    pytest.mark.online,
    pytest.mark.skipif(
        os.environ.get("YT_TEST_ONLINE") != "1",
        reason="онлайн-тесты включаются переменной YT_TEST_ONLINE=1",
    ),
]


def test_real_playlist_fetch() -> None:
    url = os.environ.get("YT_TEST_PLAYLIST_URL")
    if not url:
        pytest.skip("не задан YT_TEST_PLAYLIST_URL")
    cookies = os.environ.get("YT_TEST_COOKIES")
    downloader = YtDlpDownloader(cookiefile=cookies)
    tracks = downloader.fetch_playlist(url)
    assert tracks
    assert any(track.is_available for track in tracks)


def test_real_ollama_detection() -> None:
    status = detect_ollama(os.environ.get("YT_TEST_OLLAMA_URL", "http://localhost:11434/v1"))
    if not status.available:
        pytest.skip("локальная LLM недоступна")
    assert status.models
