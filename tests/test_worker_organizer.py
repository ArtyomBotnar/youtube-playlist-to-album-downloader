"""Проверка, что воркер раскладывает файлы по томам и пишет плейлисты."""

from __future__ import annotations

from pathlib import Path

from core.downloader import YtDlpDownloader
from core.models import AppConfig, ExportFormat, TrackItem, TrackStatus
from core.organizer import pack_by_duration, pack_by_size
from ui.workers import DownloadWorker


class StubEnricher:
    """Переименовывает файл без вызова FFmpeg/mutagen."""

    def finalize(self, result, output_dir, config, bitrate_kbps=320):  # noqa: ANN001
        track = result.track
        target = Path(output_dir) / f"{track.index:02d} - Track{result.path.suffix}"
        if target.exists():
            target.unlink()
        result.path.replace(target)
        track.title = f"Track {track.index}"
        track.artist = f"Artist {track.index}"
        track.file_path = target
        track.file_size_bytes = target.stat().st_size
        return track


def _tracks(count: int, minutes: int) -> list[TrackItem]:
    return [
        TrackItem(
            id=f"t{index}",
            url=f"https://example.com/{index}",
            index=index,
            raw_title=f"Artist {index} - Song {index}",
            duration_sec=minutes * 60,
        )
        for index in range(1, count + 1)
    ]


def test_worker_saves_mp3_into_disc_folders_and_writes_playlists(
    qapp, tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path
) -> None:
    config = AppConfig(
        output_dir=tmp_path / "music",
        split_enabled=True,
        split_limit_mb=700,
        generate_m3u=True,
    )
    tracks = _tracks(4, 140)
    plans = pack_by_size(tracks, 700)
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory
    )
    worker = DownloadWorker(
        tracks=tracks,
        output_dir=config.output_dir,
        export_format=ExportFormat.MP3,
        downloader=downloader,
        enricher=StubEnricher(),  # type: ignore[arg-type]
        config=config,
        plans=plans,
    )
    finished: list[tuple[int, int]] = []
    worker.download_finished.connect(lambda done, total: finished.append((done, total)))

    worker.run()

    assert finished == [(4, 4)]
    assert len(list((config.output_dir / "Disc 01").glob("*.mp3"))) == 2
    assert len(list((config.output_dir / "Disc 02").glob("*.mp3"))) == 2
    assert (config.output_dir / "Disc 01" / "Playlist.m3u8").exists()
    global_playlist = (config.output_dir / "Playlist.m3u8").read_text(encoding="utf-8")
    assert "Disc 01/01 - Track.mp3" in global_playlist
    assert tracks[0].folder_name == "Disc 01"


def test_worker_generates_cue_for_audio_cd(
    qapp, tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path
) -> None:
    config = AppConfig(
        output_dir=tmp_path / "music",
        export_format=ExportFormat.AUDIOCD,
        split_enabled=True,
        generate_m3u=False,
    )
    tracks = _tracks(3, 39)
    plans = pack_by_duration(tracks)
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory
    )
    worker = DownloadWorker(
        tracks=tracks,
        output_dir=config.output_dir,
        export_format=ExportFormat.AUDIOCD,
        downloader=downloader,
        enricher=StubEnricher(),  # type: ignore[arg-type]
        config=config,
        plans=plans,
        generate_cue=True,
    )
    worker.run()

    assert len(plans) == 2
    assert (config.output_dir / "Disc 01" / "Disc 01.cue").exists()
    assert (config.output_dir / "Disc 02" / "Disc 02.cue").exists()
    assert not (config.output_dir / "Playlist.m3u8").exists()


def test_worker_cancel_emits_cancelled_without_finished(
    qapp, tmp_path: Path, fake_ydl_factory, fake_ffmpeg: Path
) -> None:
    tracks = _tracks(2, 3)
    config = AppConfig(output_dir=tmp_path / "music")
    downloader = YtDlpDownloader(
        ffmpeg_path=fake_ffmpeg, ydl_factory=fake_ydl_factory
    )
    worker = DownloadWorker(
        tracks=tracks,
        output_dir=config.output_dir,
        export_format=ExportFormat.MP3,
        downloader=downloader,
        enricher=StubEnricher(),  # type: ignore[arg-type]
        config=config,
    )
    finished: list[tuple[int, int]] = []
    cancelled: list[bool] = []
    worker.download_finished.connect(lambda done, total: finished.append((done, total)))
    worker.cancelled.connect(lambda: cancelled.append(True))

    worker.cancel()
    worker.run()

    assert cancelled == [True]
    assert finished == []
    assert [track.status for track in tracks] == [
        TrackStatus.PENDING,
        TrackStatus.PENDING,
    ]
