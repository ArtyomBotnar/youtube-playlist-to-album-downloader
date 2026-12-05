"""Тесты сканирования папки и ручных операций с сохранёнными файлами."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core import file_manager
from core.file_manager import (
    delete_track,
    directory_signature,
    group_fill,
    is_group_over_limit,
    move_track,
    reorder_group,
    refresh_playlists,
    rename_track,
    scan_directory,
    swap_tracks,
    update_tags,
)
from core.metadata import read_id3_tags, write_id3_tags
from core.models import (
    AppConfig,
    ExportFormat,
    FilenameBlock,
    FilenameBlockKind,
    FolderGroup,
    TrackItem,
)


def copy_track(source: Path, target: Path, artist: str, title: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    write_id3_tags(
        target, artist=artist, title=title, album="Test Album", year=2001, genre="Pop"
    )
    return target


def test_scan_directory_finds_nested_files_and_reads_tags(
    tmp_path: Path, source_mp3: Path
) -> None:
    copy_track(source_mp3, tmp_path / "01 - Alpha - First.mp3", "Alpha", "First")
    copy_track(
        source_mp3, tmp_path / "Disc 01" / "02 - Beta - Second.mp3", "Beta", "Second"
    )

    groups = scan_directory(tmp_path)
    assert [group.name for group in groups] == ["", "Disc 01"]
    assert [len(group.tracks) for group in groups] == [1, 1]
    root_track = groups[0].tracks[0]
    assert root_track.artist == "Alpha"
    assert root_track.title == "First"
    assert root_track.index == 1
    assert root_track.file_size_bytes > 0
    assert root_track.folder_name == ""
    assert groups[1].tracks[0].folder_name == "Disc 01"


def test_group_fill_uses_megabytes_or_minutes(
    tmp_path: Path, source_mp3: Path
) -> None:
    copy_track(source_mp3, tmp_path / "01 - A - Song.mp3", "A", "Song")
    mp3_config = AppConfig(split_enabled=True, split_limit_mb=700)
    cd_config = AppConfig(
        split_enabled=True, export_format=ExportFormat.AUDIOCD
    )
    group = scan_directory(tmp_path, mp3_config)[0]
    used, limit, overflow = group_fill(group, mp3_config)
    assert limit == 695.0
    assert used > 0
    assert not overflow
    assert group.limit_bytes == int(695 * 1024 * 1024)

    cd_group = scan_directory(tmp_path, cd_config)[0]
    assert cd_group.limit_seconds == 80 * 60
    assert group_fill(cd_group, cd_config)[1] == 80.0


def test_rename_and_update_tags(tmp_path: Path, source_mp3: Path) -> None:
    source = copy_track(source_mp3, tmp_path / "01 - A - Song.mp3", "A", "Song")
    group = scan_directory(tmp_path)[0]
    track = group.tracks[0]
    config = AppConfig()

    renamed = rename_track(track, 'New: Name? "Track".mp3', config)
    assert renamed.name == "New Name Track.mp3"
    assert not source.exists()

    update_tags(track, "Новый исполнитель", "Новое название", config, rename=True)
    assert read_id3_tags(track.file_path)["artist"] == "Новый исполнитель"
    assert track.file_path.name.startswith("01 - Новый исполнитель")
    assert "?" not in track.file_path.name


def test_swap_tracks_exchanges_files_and_paths(tmp_path: Path, source_mp3: Path) -> None:
    first = copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    second = copy_track(
        source_mp3, tmp_path / "Disc 01" / "02 - B - Two.mp3", "B", "Two"
    )
    groups = scan_directory(tmp_path)
    track_a = groups[0].tracks[0]
    track_b = groups[1].tracks[0]

    swap_tracks(track_a, track_b, AppConfig(), groups)

    assert track_a.file_path.parent == tmp_path / "Disc 01"
    assert track_b.file_path.parent == tmp_path
    assert track_a.folder_name == "Disc 01"
    assert track_b.folder_name == ""
    assert track_a in groups[1].tracks and track_b in groups[0].tracks
    assert read_id3_tags(track_a.file_path)["title"] == "One"
    assert read_id3_tags(track_b.file_path)["title"] == "Two"


def test_renumber_preserves_custom_filename(tmp_path: Path, source_mp3: Path) -> None:
    copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, tmp_path / "02 - B - Two.mp3", "B", "Two")
    copy_track(source_mp3, tmp_path / "03 - C - Three.mp3", "C", "Three")
    config = AppConfig(output_dir=tmp_path)
    groups = scan_directory(tmp_path, config)
    group = groups[0]
    custom = group.tracks[2]
    rename_track(custom, "My Custom Name.mp3", config)
    assert custom.custom_filename

    reorder_group(group, custom, group.tracks[0], config, before=True)

    assert custom.file_path.name == "01 - My Custom Name.mp3"
    assert [t.file_path.name for t in group.tracks] == [
        "01 - My Custom Name.mp3",
        "02 - A - One.mp3",
        "03 - B - Two.mp3",
    ]


def test_move_track_between_groups_and_overflow(
    tmp_path: Path, source_mp3: Path
) -> None:
    copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    copy_track(
        source_mp3, tmp_path / "Disc 01" / "02 - B - Two.mp3", "B", "Two"
    )
    config = AppConfig(split_enabled=True, split_limit_mb=700)
    groups = scan_directory(tmp_path, config)
    root_group, disc_group = groups
    source = root_group.tracks[0]

    move_track(source, disc_group, config, groups)

    assert source.folder_name == "Disc 01"
    assert len(root_group.tracks) == 0
    assert len(disc_group.tracks) == 2
    assert [track.index for track in disc_group.tracks] == [1, 2]
    assert all(track.file_path.parent == tmp_path / "Disc 01" for track in disc_group.tracks)

    huge = TrackItem(file_size_bytes=900 * 1024 * 1024)
    assert is_group_over_limit(disc_group, config, extra=huge)
    assert not is_group_over_limit(disc_group, AppConfig(split_enabled=False), extra=huge)


def test_reorder_and_move_before_later_track_renumber_files(
    tmp_path: Path, source_mp3: Path
) -> None:
    copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, tmp_path / "02 - B - Two.mp3", "B", "Two")
    copy_track(source_mp3, tmp_path / "03 - C - Three.mp3", "C", "Three")
    groups = scan_directory(tmp_path)
    group = groups[0]
    first, second, third = group.tracks
    config = AppConfig()

    move_track(first, group, config, groups)
    assert [track.title for track in group.tracks] == ["Two", "Three", "One"]
    assert [track.index for track in group.tracks] == [1, 2, 3]
    assert [track.file_path.name[:2] for track in group.tracks] == ["01", "02", "03"]

    moved = group.tracks[-1]
    move_track(moved, group, config, groups, before=group.tracks[1])
    assert [track.title for track in group.tracks] == ["Two", "One", "Three"]
    assert [track.index for track in group.tracks] == [1, 2, 3]
    assert [track.file_path.name[:2] for track in group.tracks] == ["01", "02", "03"]
    assert [read_id3_tags(track.file_path)["track_number"] for track in group.tracks] == [
        1,
        2,
        3,
    ]

    reorder_group(group, group.tracks[2], group.tracks[0], config, before=True)
    assert [track.title for track in group.tracks] == ["Three", "Two", "One"]


def test_delete_track_and_refresh_playlists(
    tmp_path: Path, source_mp3: Path
) -> None:
    first = copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    copy_track(source_mp3, tmp_path / "02 - B - Two.mp3", "B", "Two")
    config = AppConfig(generate_m3u=True)
    groups = scan_directory(tmp_path, config)

    delete_track(groups[0].tracks[0], groups, config)
    assert not first.exists()
    assert [track.index for track in groups[0].tracks] == [1]
    assert [track.file_path.name for track in groups[0].tracks] == [
        "01 - B - Two.mp3"
    ]
    assert read_id3_tags(groups[0].tracks[0].file_path)["title"] == "Two"

    written = refresh_playlists(groups, tmp_path, config)
    assert tmp_path / "Playlist.m3u8" in written
    content = (tmp_path / "Playlist.m3u8").read_text(encoding="utf-8")
    assert "02 - B - Two.mp3" not in content
    assert content.count("#EXTINF:") == 1


def test_group_fill_handles_empty_group() -> None:
    group = FolderGroup(name="Disc 01", path=Path("."))
    used, limit, overflow = group_fill(group, AppConfig())
    assert used == 0
    assert limit == 695.0
    assert not overflow


def test_scan_directory_reads_embedded_cover(tmp_path: Path, source_mp3: Path) -> None:
    path = copy_track(source_mp3, tmp_path / "01 - A - One.mp3", "A", "One")
    cover = b"fake embedded cover"
    write_id3_tags(path, artist="A", title="One", album="Album", cover_bytes=cover)

    track = scan_directory(tmp_path)[0].tracks[0]
    assert track.cover_bytes == cover


def test_file_operation_retries_transient_permission_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_manager, "FILE_OP_RETRY_DELAY_SEC", 0)
    attempts: list[int] = []

    def flaky() -> str:
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("file is locked")
        return "ok"

    assert file_manager._retry_file_operation(flaky) == "ok"
    assert len(attempts) == 3


def test_file_operation_reports_permanent_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_manager, "FILE_OP_RETRY_DELAY_SEC", 0)
    monkeypatch.setattr(file_manager, "FILE_OP_RETRY_ATTEMPTS", 3)
    attempts: list[int] = []

    def locked() -> None:
        attempts.append(1)
        raise PermissionError("file is locked")

    with pytest.raises(PermissionError):
        file_manager._retry_file_operation(locked)
    assert len(attempts) == 3


def test_directory_signature_tracks_external_changes(
    tmp_path: Path, source_mp3: Path
) -> None:
    import os

    root = tmp_path / "music"
    root.mkdir()
    assert directory_signature(root) == ()

    file = copy_track(source_mp3, root / "01 - A - One.mp3", "A", "One")
    signature = directory_signature(root)
    assert [entry[0] for entry in signature] == ["01 - A - One.mp3"]

    mtime = signature[0][2]
    os.utime(file, ns=(mtime + 1_000_000, mtime + 1_000_000))
    assert directory_signature(root) != signature

    file.unlink()
    assert directory_signature(root) == ()


def test_directory_signature_of_missing_folder_is_empty(tmp_path: Path) -> None:
    assert directory_signature(tmp_path / "missing") == ()
