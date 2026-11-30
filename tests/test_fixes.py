"""Регрессионные тесты: Audio CD, имя в прогрессе и обновление плиток."""

from __future__ import annotations

import os
import shutil
import subprocess
import wave
from pathlib import Path

import pytest
import yt_dlp

from PySide6.QtCore import QObject, Signal  # noqa: E402

from core.downloader import YtDlpDownloader  # noqa: E402
from core.file_manager import scan_directory, swap_tracks  # noqa: E402
from core.metadata import OllamaStatus  # noqa: E402
from core.models import AppConfig, ExportFormat, TrackItem  # noqa: E402
from core.organizer import DiscPlan  # noqa: E402
from ui import main_window  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.workers import DownloadWorker  # noqa: E402

from conftest import FakeYdl  # noqa: E402


@pytest.fixture
def local_webm(tmp_path: Path) -> Path:
    executable = shutil.which("ffmpeg")
    if not executable:
        pytest.skip("FFmpeg не найден")
    source = tmp_path / "source.webm"
    result = subprocess.run(
        [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "1",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            str(source),
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.skip("FFmpeg не смог создать тестовый webm")
    return source


class StubEnricher:
    def finalize(self, result, output_dir, config, bitrate_kbps=320):  # noqa: ANN001
        track = result.track
        extension = result.path.suffix
        target = Path(output_dir) / f"{track.index:02d} - Artist - Song{extension}"
        result.path.replace(target)
        track.file_path = target
        track.file_size_bytes = target.stat().st_size
        return track


def _track(index: int = 1) -> TrackItem:
    return TrackItem(
        id="abc12345",
        url="https://example.com/watch?v=abc12345",
        index=index,
        raw_title="Artist - Song",
        artist="Artist",
        title="Song",
        duration_sec=120,
        is_selected=True,
    )


def test_audio_cd_converts_to_red_book_wav(tmp_path: Path, local_webm: Path) -> None:
    captured: dict[str, object] = {}

    def factory(options: dict[str, object]) -> yt_dlp.YoutubeDL:
        options["enable_file_urls"] = True
        captured.update(options)
        return yt_dlp.YoutubeDL(options)  # type: ignore[arg-type]

    downloader = YtDlpDownloader(ffmpeg_path=shutil.which("ffmpeg"), ydl_factory=factory)
    local_track = _track()
    local_track.url = local_webm.as_uri()
    result = downloader.download_track(
        local_track, tmp_path / "music", ExportFormat.AUDIOCD
    )

    assert result.path is not None and result.path.exists()
    with wave.open(str(result.path), "rb") as audio:
        assert audio.getframerate() == 44100
        assert audio.getnchannels() == 2
        assert audio.getsampwidth() == 2

    postprocessors = captured["postprocessors"]
    assert isinstance(postprocessors, list)
    assert all("postprocessor_args" not in item for item in postprocessors)
    args = captured["postprocessor_args"]
    assert args == {  # type: ignore[comparison-overlap]
        "extractaudio+ffmpeg": ["-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2"]
    }


@pytest.mark.parametrize(
    ("export_format", "extension"),
    [(ExportFormat.MP3, "mp3"), (ExportFormat.AUDIOCD, "wav")],
)
def test_progress_bar_uses_final_filename(
    qapp,
    tmp_path: Path,
    fake_ydl_factory,
    fake_ffmpeg: Path,
    export_format: ExportFormat,
    extension: str,
) -> None:
    config = AppConfig(output_dir=tmp_path / "music")
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory
    )
    worker = DownloadWorker(
        tracks=[_track()],
        output_dir=config.output_dir,
        export_format=export_format,
        downloader=downloader,
        enricher=StubEnricher(),  # type: ignore[arg-type]
        config=config,
        plans=[DiscPlan(tracks=[_track()])],
    )
    messages: list[str] = []
    worker.progress.connect(lambda progress: messages.append(progress.message))

    worker.run()

    assert messages
    assert all("temp_" not in message and ".webm" not in message for message in messages)
    assert messages[0] == f"01 - Artist - Song.{extension}"


class SyncDownloadWorker(DownloadWorker):
    def start(self) -> None:
        self.run()


class SyncScanWorker(QObject):
    folders_ready = Signal(list)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, root: Path | str, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.root = Path(root)
        self.config = config

    def start(self) -> None:
        self.folders_ready.emit(scan_directory(self.root, self.config))
        self.finished.emit()


class MessageBoxStub:
    AcceptRole = 1
    RejectRole = 3

    def __init__(self, parent=None) -> None:
        self.buttons: dict[str, object] = {}

    def setWindowTitle(self, text: str) -> None:
        return None

    def setText(self, text: str) -> None:
        return None

    def addButton(self, label: str, role) -> object:  # noqa: ANN001
        button = object()
        self.buttons[label] = button
        return button

    def exec(self) -> None:
        return None

    def clickedButton(self) -> object:
        return self.buttons["Отмена"]


@pytest.fixture
def window(qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr("ui.main_window.FolderScanWorker", SyncScanWorker)
    monkeypatch.setattr(main_window, "DownloadWorker", SyncDownloadWorker)
    app = MainWindow(
        AppConfig(output_dir=tmp_path / "music"), config_path=tmp_path / "config.json"
    )
    yield app
    app.close()


def test_tiles_appear_after_successful_download(
    window: MainWindow, tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path, monkeypatch
) -> None:
    window._on_ollama_status(OllamaStatus(False, []))
    monkeypatch.setattr(
        window,
        "_make_downloader",
        lambda: YtDlpDownloader(ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory),
    )
    monkeypatch.setattr(window, "_make_enricher", lambda: StubEnricher())

    window._start_download([_track()])

    assert len(window.track_panel.cards) == 1
    card = next(iter(window.track_panel.cards.values()))
    assert "Artist - Song" in card.title_label.text()
    assert card.track.file_path is not None
    assert card.track.file_path.exists()


def test_tiles_refresh_even_when_download_fails(
    window: MainWindow, tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path, monkeypatch
) -> None:
    window._on_ollama_status(OllamaStatus(False, []))
    monkeypatch.setattr("ui.main_window.QMessageBox", MessageBoxStub)
    output = window.config.output_dir
    output.mkdir(parents=True, exist_ok=True)
    (output / "01 - Existing - File.mp3").write_bytes(b"fake audio data")

    def failing_factory(options: dict[str, object]) -> FakeYdl:
        ydl = FakeYdl(options)  # type: ignore[arg-type]
        ydl.fail_urls = {"https://example.com/watch?v=abc12345"}
        return ydl

    monkeypatch.setattr(
        window,
        "_make_downloader",
        lambda: YtDlpDownloader(ffmpeg_path=fake_ffmpeg, ydl_factory=failing_factory),
    )

    window._start_download([_track()])

    assert len(window.track_panel.cards) == 1
    assert "Existing - File" in next(iter(window.track_panel.cards.values())).title_label.text()


def test_scan_directory_handles_relative_output_dir(tmp_path: Path, silent_mp3: Path) -> None:
    output = tmp_path / "CD_Music"
    output.mkdir()
    shutil.copy2(silent_mp3, output / "01 - A - One.mp3")

    old_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        groups = scan_directory(Path("CD_Music"), AppConfig(output_dir=Path("CD_Music")))
    finally:
        os.chdir(old_cwd)

    assert len(groups) == 1
    assert len(groups[0].tracks) == 1
    assert groups[0].tracks[0].file_path.name == "01 - A - One.mp3"


def test_swap_tracks_keep_correct_names_after_scan(tmp_path: Path, source_mp3: Path) -> None:
    output = tmp_path / "music"
    output.mkdir()
    for index, (artist, title) in enumerate(
        [("A", "One"), ("B", "Two"), ("C", "Three")], start=1
    ):
        path = output / f"{index:02d} - {artist} - {title}.mp3"
        shutil.copy2(source_mp3, path)
    config = AppConfig(output_dir=output)
    groups = scan_directory(output, config)
    group = groups[0]
    first, middle, last = group.tracks

    swap_tracks(first, last, config, groups)

    assert [t.file_path.name for t in group.tracks] == [
        "01 - C - Three.mp3",
        "02 - B - Two.mp3",
        "03 - A - One.mp3",
    ]
    assert middle.file_path.name == "02 - B - Two.mp3"
