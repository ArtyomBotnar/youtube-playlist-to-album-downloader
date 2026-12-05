"""Тесты парсинга и скачивания с подменённым yt-dlp."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from core.downloader import (
    PLAYLIST_FETCH_HINT,
    DownloadCancelled,
    DownloadProgress,
    PlaylistFetchError,
    YtDlpDownloader,
    format_playlist_error,
    normalize_playlist_url,
    resolve_ffmpeg_path,
)
from core.models import ExportFormat, TrackItem, TrackStatus


def test_fetch_playlist_maps_entries(fake_ydl_factory) -> None:
    downloader = YtDlpDownloader(ydl_factory=fake_ydl_factory)
    tracks = downloader.fetch_playlist("https://youtube.com/playlist?list=test")

    assert len(tracks) == 3
    assert tracks[0].index == 1
    assert tracks[0].id == "abc12345"
    assert tracks[0].duration_sec == 287
    assert tracks[0].is_available and tracks[0].is_selected
    assert not tracks[1].is_available
    assert not tracks[2].is_available
    assert not tracks[2].is_selected
    assert fake_ydl_factory.calls[0].options["extract_flat"] is True


def test_normalize_playlist_url() -> None:
    playlist = "https://www.youtube.com/playlist?list=PLZddtnfUKLN3s185vuNq2UeiHB2JIOaH1"
    watch = (
        "https://www.youtube.com/watch?v=CFhFyvk0yS8"
        "&list=PLZddtnfUKLN3s185vuNq2UeiHB2JIOaH1&index=3"
    )
    assert normalize_playlist_url(playlist) == playlist
    assert normalize_playlist_url(watch) == playlist
    assert normalize_playlist_url(
        "https://youtu.be/CFhFyvk0yS8?list=PLZddtnfUKLN3s185vuNq2UeiHB2JIOaH1"
    ) == playlist
    assert normalize_playlist_url("https://example.com/watch?v=1&list=X") == (
        "https://example.com/watch?v=1&list=X"
    )
    assert normalize_playlist_url("https://www.youtube.com/watch?v=onlyvideo") == (
        "https://www.youtube.com/watch?v=onlyvideo"
    )


def test_fetch_playlist_normalizes_watch_url(fake_ydl_factory) -> None:
    downloader = YtDlpDownloader(ydl_factory=fake_ydl_factory)
    downloader.fetch_playlist(
        "https://www.youtube.com/watch?v=CFhFyvk0yS8"
        "&list=PLZddtnfUKLN3s185vuNq2UeiHB2JIOaH1"
    )
    assert fake_ydl_factory.calls[0].requested_url == (
        "https://www.youtube.com/playlist?list=PLZddtnfUKLN3s185vuNq2UeiHB2JIOaH1"
    )


def test_cookie_options_prefer_file(tmp_path: Path, fake_ydl_factory) -> None:
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("Netscape HTTP Cookie File", encoding="utf-8")
    downloader = YtDlpDownloader(
        cookiefile=cookies,
        cookiesfrombrowser=("chrome", None),
        ydl_factory=fake_ydl_factory,
    )
    downloader.fetch_playlist("https://example.com")
    options = fake_ydl_factory.calls[0].options
    assert options["cookiefile"] == str(cookies)
    assert "cookiesfrombrowser" not in options


def test_download_track_mp3_options_and_progress(
    tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path, sample_track: TrackItem
) -> None:
    seen: list[DownloadProgress] = []
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg,
        progress_callback=seen.append,
        ydl_factory=fake_ydl_factory,
    )
    result = downloader.download_track(sample_track, tmp_path / "out")

    options = fake_ydl_factory.calls[0].options
    assert options["format"] == "bestaudio/best"
    assert options["postprocessors"][0]["preferredquality"] == "320"
    assert options["ffmpeg_location"] == str(fake_ffmpeg)
    assert result.path == tmp_path / "out" / "temp_0003_abc12345.mp3"
    assert result.path is not None and result.path.exists()
    assert [item.status for item in seen] == ["downloading", "finished"]
    assert seen[0].percent == 50.0


def test_download_track_wav_options(
    tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path, sample_track: TrackItem
) -> None:
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory
    )
    result = downloader.download_track(
        sample_track, tmp_path / "out", ExportFormat.AUDIOCD
    )
    options = fake_ydl_factory.calls[0].options
    postprocessor = options["postprocessors"][0]
    assert postprocessor["preferredcodec"] == "wav"
    assert "postprocessor_args" not in postprocessor
    assert options["postprocessor_args"] == {
        "extractaudio+ffmpeg": ["-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2"]
    }
    assert result.path is not None and result.path.suffix == ".wav"


def test_download_all_isolates_track_errors(
    tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path
) -> None:
    tracks = [
        TrackItem(id=f"track{i:02d}", url=f"https://example.com/{i}", index=i)
        for i in (1, 2, 3)
    ]
    original_factory = fake_ydl_factory

    def factory(options):
        ydl = original_factory(options)
        if "track02" in str(options.get("outtmpl")):
            ydl.fail_urls.add("https://example.com/2")
        return ydl

    downloader = YtDlpDownloader(ffmpeg_path=fake_ffmpeg, ydl_factory=factory)
    results = downloader.download_all(tracks, tmp_path)

    assert [result.track.status for result in results] == [
        TrackStatus.DONE,
        TrackStatus.ERROR,
        TrackStatus.DONE,
    ]
    assert "не удалось скачать" in results[1].error


def test_cancel_event_stops_queue(
    tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path
) -> None:
    event = threading.Event()
    event.set()
    track = TrackItem(id="abc12345", url="https://example.com", index=1)
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, cancel_event=event, ydl_factory=fake_ydl_factory
    )
    results = downloader.download_all([track], tmp_path)
    assert results == []
    assert track.status is TrackStatus.PENDING


def test_resolve_ffmpeg_path_explicit(tmp_path: Path) -> None:
    binary = tmp_path / "ffmpeg-custom"
    binary.write_bytes(b"x")
    assert resolve_ffmpeg_path(binary) == str(binary)
    assert resolve_ffmpeg_path(tmp_path / "missing") is None


class _PlaylistFailingYdl:
    def __init__(self, options, *, error=None, entries=None) -> None:
        self.options = options
        self._error = error
        self._entries = entries

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> bool:
        return False

    def extract_info(self, url: str, download: bool = False):
        if self._error is not None:
            raise self._error
        if self._entries is None:
            self.options["logger"].error(
                "ERROR: [youtube:tab] PLtest: YouTube said: The playlist does not exist."
            )
            return None
        return {"entries": self._entries}


def test_fetch_playlist_reports_ytdlp_error_for_missing_playlist() -> None:
    def factory(options):
        return _PlaylistFailingYdl(options)

    downloader = YtDlpDownloader(ydl_factory=factory)
    with pytest.raises(PlaylistFetchError) as excinfo:
        downloader.fetch_playlist("https://www.youtube.com/playlist?list=PLtest")

    message = str(excinfo.value)
    assert "The playlist does not exist" in message
    assert not message.startswith("ERROR:")
    assert "плейлист общедоступен" in message
    assert "cookies" in message


def test_fetch_playlist_reports_raised_error_without_ansi() -> None:
    error = RuntimeError(
        "\x1b[0;31mERROR:\x1b[0m [youtube:tab] PLtest: "
        "YouTube said: The playlist does not exist."
    )

    def factory(options):
        return _PlaylistFailingYdl(options, error=error)

    downloader = YtDlpDownloader(ydl_factory=factory)
    with pytest.raises(PlaylistFetchError) as excinfo:
        downloader.fetch_playlist("https://www.youtube.com/playlist?list=PLtest")

    message = str(excinfo.value)
    assert "The playlist does not exist" in message
    assert "\x1b" not in message
    assert not message.startswith("ERROR:")
    assert "плейлист общедоступен" in message


def test_fetch_playlist_reports_fallback_for_empty_result() -> None:
    def factory(options):
        return _PlaylistFailingYdl(options, entries=[])

    downloader = YtDlpDownloader(ydl_factory=factory)
    with pytest.raises(PlaylistFetchError) as excinfo:
        downloader.fetch_playlist("https://www.youtube.com/playlist?list=PLtest")

    assert "Не удалось получить список треков" in str(excinfo.value)
    assert "плейлист общедоступен" in str(excinfo.value)


def test_format_playlist_error_does_not_duplicate_hint() -> None:
    message = format_playlist_error(f"Причина.\n\n{PLAYLIST_FETCH_HINT}")
    assert message.count(PLAYLIST_FETCH_HINT) == 1
    assert "Причина." in message
