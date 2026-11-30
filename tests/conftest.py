"""Общие фикстуры офлайн-тестов (сеть, YouTube и Ollama не нужны)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from core.models import TrackItem

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
    for widget in list(app.topLevelWidgets()):
        widget.close()
        widget.deleteLater()
    app.processEvents()


DEFAULT_ENTRIES: list[dict[str, Any] | None] = [
    {
        "id": "abc12345",
        "url": "https://www.youtube.com/watch?v=abc12345",
        "title": "Bobby Caldwell - What You Won't Do for Love (Official Video)",
        "channel": "Bobby Caldwell",
        "duration": 287,
    },
    None,
    {
        "id": "private01",
        "url": "https://www.youtube.com/watch?v=private01",
        "title": "Приватное видео",
        "availability": "private",
        "duration": None,
    },
]


class FakeYdl:
    """Подставляет extract_info, не обращаясь к сети."""

    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        self.entries: list[dict[str, Any] | None] = DEFAULT_ENTRIES
        self.fail_urls: set[str] = set()
        self.requested_url: str | None = None

    def __enter__(self) -> "FakeYdl":
        return self

    def __exit__(self, *_: object) -> bool:
        return False

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        self.requested_url = url
        if url in self.fail_urls:
            raise RuntimeError(f"не удалось скачать {url}")

        if not download:
            return {"entries": self.entries}

        is_mp3 = any(
            item.get("preferredcodec") == "mp3"
            for item in self.options.get("postprocessors", [])
        )
        extension = "mp3" if is_mp3 else "wav"
        path = Path(self.options["outtmpl"].replace("%(ext)s", extension))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake audio data")

        for hook in self.options.get("progress_hooks", []):
            hook(
                {
                    "status": "downloading",
                    "downloaded_bytes": 50,
                    "total_bytes": 100,
                    "filename": str(path),
                }
            )
            hook({"status": "finished", "filename": str(path)})

        return {
            "id": "abc12345",
            "title": "Bobby Caldwell - What You Won't Do for Love",
            "uploader": "Bobby Caldwell",
            "artist": "Bobby Caldwell",
            "track": "What You Won't Do for Love",
            "album": "What You Won't Do for Love",
            "thumbnail": "",
        }


@pytest.fixture
def fake_ydl_factory() -> Callable[..., FakeYdl]:
    calls: list[FakeYdl] = []

    def factory(options: dict[str, Any]) -> FakeYdl:
        ydl = FakeYdl(options)
        calls.append(ydl)
        return ydl

    factory.calls = calls  # type: ignore[attr-defined]
    return factory


@pytest.fixture
def fake_ffmpeg(tmp_path: Path) -> Path:
    path = tmp_path / "ffmpeg.exe"
    path.write_bytes(b"ffmpeg placeholder")
    return path


@pytest.fixture
def source_mp3(tmp_path: Path, silent_mp3: Path) -> Path:
    """MP3 вне сканируемой папки: копируется отсюда в тестовые каталоги."""
    source = tmp_path.parent / f"source-{tmp_path.name}.mp3"
    shutil.copy2(silent_mp3, source)
    silent_mp3.unlink()
    yield source
    source.unlink(missing_ok=True)


@pytest.fixture
def sample_track() -> TrackItem:
    return TrackItem(
        id="abc12345",
        url="https://www.youtube.com/watch?v=abc12345",
        index=3,
        raw_title="Bobby Caldwell - What You Won't Do for Love (Official Video)",
        channel="Bobby Caldwell",
        duration_sec=287,
    )


@pytest.fixture
def silent_mp3(tmp_path: Path) -> Path:
    """Небольшой MP3 для проверки реальной записи ID3 (нужен FFmpeg)."""
    executable = shutil.which("ffmpeg")
    if not executable:
        pytest.skip("FFmpeg не найден")
    path = tmp_path / "silent.mp3"
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=stereo",
        "-t",
        "1",
        "-c:a",
        "libmp3lame",
        "-q:a",
        "5",
        str(path),
    ]
    if subprocess.run(command, capture_output=True, check=False).returncode != 0:
        pytest.skip("FFmpeg не смог создать тестовый MP3")
    return path
