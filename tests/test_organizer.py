"""Тесты сортировки, нарезки на диски и генерации плейлистов."""

from __future__ import annotations

from pathlib import Path

from core.models import AppConfig, ExportFormat, SortMode, TrackItem
from core.organizer import (
    AUDIO_CD_LIMIT_SEC,
    DiscPlan,
    audio_cd_exceeded,
    effective_limit_mb,
    generate_cue_files,
    generate_playlists,
    pack_by_duration,
    pack_by_size,
    plan_discs,
    sort_tracks,
    summary_text,
    trim_to_duration,
)


def track(index: int, artist: str, minutes: int, *, album: str = "Album") -> TrackItem:
    return TrackItem(
        id=f"t{index}",
        index=index,
        raw_title=f"{artist} - Song {index}",
        artist=artist,
        title=f"Song {index}",
        album=album,
        duration_sec=minutes * 60,
    )


def test_effective_limit_reserves_space_for_cd() -> None:
    assert effective_limit_mb(700) == 695.0
    assert effective_limit_mb(4700) == 4700.0
    assert effective_limit_mb(256) == 256.0


def test_sort_tracks_alphabet_and_renumber() -> None:
    tracks = [
        track(1, "Zebra", 3),
        track(2, "Alpha", 4),
        track(3, "Beta", 2),
    ]
    ordered = sort_tracks(tracks, SortMode.ALPHABET)
    assert [item.artist for item in ordered] == ["Alpha", "Beta", "Zebra"]
    assert [item.index for item in ordered] == [1, 2, 3]


def test_smart_shuffle_avoids_same_artist_twice() -> None:
    tracks = [
        track(1, "A", 3),
        track(2, "A", 3),
        track(3, "B", 3),
        track(4, "B", 3),
        track(5, "A", 3),
    ]
    ordered = sort_tracks(tracks, SortMode.SMART_SHUFFLE)
    artists = [item.artist for item in ordered]
    assert len(artists) == 5
    assert all(left != right for left, right in zip(artists, artists[1:]))


def test_pack_by_size_keeps_order_and_names_discs() -> None:
    tracks = [track(i, "Artist", 140) for i in range(1, 9)]  # ~336 МБ каждый
    plans = pack_by_size(tracks, 700)
    assert len(plans) == 4
    assert [plan.name for plan in plans] == [
        "Disc 01",
        "Disc 02",
        "Disc 03",
        "Disc 04",
    ]
    assert [item.index for plan in plans for item in plan.tracks] == list(range(1, 9))
    assert all(plan.used_value <= 695 for plan in plans)


def test_pack_by_duration_accounts_for_two_second_pauses() -> None:
    tracks = [track(i, "Artist", 26) for i in range(1, 4)]
    plans = pack_by_duration(tracks)
    assert len(plans) == 1
    assert plans[0].used_value == 26 * 60 * 3 + 4
    assert len(pack_by_duration(tracks + [track(4, "Artist", 26)])) == 2


def test_audio_cd_exceeded_and_trim() -> None:
    tracks = [track(i, "Artist", 39) for i in range(1, 4)]
    exceeded, discs = audio_cd_exceeded(tracks)
    assert exceeded
    assert discs == 2

    trimmed = trim_to_duration(tracks)
    assert [item.index for item in trimmed] == [1, 2]
    assert sum(item.duration_sec for item in trimmed) < AUDIO_CD_LIMIT_SEC

    short = [track(1, "Artist", 10)]
    assert audio_cd_exceeded(short) == (False, 1)


def test_plan_discs_single_folder_when_split_disabled() -> None:
    config = AppConfig(split_enabled=False)
    plans = plan_discs([track(1, "A", 5), track(2, "B", 6)], config)
    assert len(plans) == 1
    assert plans[0].name == ""
    assert 26.4 <= plans[0].used_value <= 26.5

    config.export_format = ExportFormat.AUDIOCD
    plans = plan_discs([track(1, "A", 5)], config)
    assert plans[0].limit_value == float(AUDIO_CD_LIMIT_SEC)


def test_summary_text_for_mp3_and_audio_cd() -> None:
    tracks = [track(1, "A", 60), track(2, "B", 30)]
    mp3 = summary_text(tracks, AppConfig())
    assert "Общий размер" in mp3
    assert "2 треков" in mp3

    cd = summary_text(tracks, AppConfig(export_format=ExportFormat.AUDIOCD))
    assert "90 мин" in cd
    assert "Audio CD" in cd


def test_generate_playlists_uses_relative_utf8_paths(tmp_path: Path) -> None:
    root = tmp_path / "music"
    disc = root / "Disc 01"
    disc.mkdir(parents=True)
    first = track(1, "Исполнитель", 3, album="Альбом")
    first.file_path = disc / "01 - Исполнитель - Song 1.mp3"
    second = track(2, "Исполнитель", 4, album="Альбом")
    second.file_path = disc / "02 - Исполнитель - Song 2.mp3"
    plans = [
        DiscPlan(name="Disc 01", tracks=[first, second]),
        DiscPlan(name="Disc 02", tracks=[]),
    ]

    written = generate_playlists(plans, root)
    assert len(written) == 3
    local = (disc / "Playlist.m3u8").read_text(encoding="utf-8")
    assert local.startswith("#EXTM3U\n#EXTINF:180,")
    assert "01 - Исполнитель - Song 1.mp3" in local

    global_playlist = (root / "Playlist.m3u8").read_text(encoding="utf-8")
    assert "Disc 01/01 - Исполнитель - Song 1.mp3" in global_playlist
    assert generate_playlists(plans, root, enabled=False) == []


def test_generate_cue_files_writes_cd_text(tmp_path: Path) -> None:
    root = tmp_path / "music"
    album = root / "Disc 01"
    album.mkdir(parents=True)
    first = track(1, "Bobby Caldwell", 4, album="What You Won't Do for Love")
    first.genre = "R&B"
    first.year = 1978
    first.file_path = album / "01 - Bobby Caldwell - Song 1.wav"
    second = track(2, "Gerry Rafferty", 5, album="What You Won't Do for Love")
    second.file_path = album / "02 - Gerry Rafferty - Song 2.wav"
    plans = [DiscPlan(name="Disc 01", tracks=[first, second])]

    written = generate_cue_files(plans, root)
    assert written == [album / "Disc 01.cue"]
    content = written[0].read_text(encoding="utf-8")
    assert 'REM GENRE "R&B"' in content
    assert "REM DATE 1978" in content
    assert 'TITLE "What You Won\'t Do for Love"' in content
    assert "TRACK 02 AUDIO" in content
    assert 'FILE "02 - Gerry Rafferty - Song 2.wav" WAVE' in content
