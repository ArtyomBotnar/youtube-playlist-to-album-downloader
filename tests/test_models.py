"""Тесты моделей данных и конфигурации."""

from __future__ import annotations

import pytest

from core.models import (
    AppConfig,
    ConfigError,
    ExportFormat,
    FilenameBlock,
    FilenameBlockKind,
    FolderGroup,
    SortMode,
    TrackItem,
    TrackStatus,
)


def test_config_defaults() -> None:
    config = AppConfig()
    assert config.export_format is ExportFormat.MP3
    assert config.sort_mode is SortMode.PLAYLIST
    assert config.split_limit_mb == 700
    assert [block.kind for block in config.filename_template] == [
        FilenameBlockKind.INDEX,
        FilenameBlockKind.ARTIST,
        FilenameBlockKind.TITLE,
    ]


def test_config_rejects_small_disc_limit() -> None:
    with pytest.raises(ConfigError):
        AppConfig(split_limit_mb=255)


def test_config_roundtrip(tmp_path) -> None:
    config = AppConfig(
        export_format="audiocd",
        sort_mode="smart_shuffle",
        split_limit_mb=1024,
        separator="_",
        output_dir=tmp_path / "music",
        filename_template=[
            FilenameBlock(FilenameBlockKind.TITLE),
            FilenameBlock(FilenameBlockKind.TEXT, " - "),
            FilenameBlock(FilenameBlockKind.ALBUM),
        ],
    )
    path = config.save(tmp_path / "config.json")
    loaded = AppConfig.load(path)

    assert loaded.export_format is ExportFormat.AUDIOCD
    assert loaded.sort_mode is SortMode.SMART_SHUFFLE
    assert loaded.split_limit_mb == 1024
    assert loaded.separator == "_"
    assert loaded.output_dir == tmp_path / "music"
    assert loaded.filename_template[1].text == " - "
    assert not path.with_name("config.json.tmp").exists()


def test_config_load_bad_json(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{ bad json", encoding="utf-8")
    with pytest.raises(ConfigError):
        AppConfig.load(path)


def test_track_status_normalization() -> None:
    track = TrackItem(id="1", status="done")
    assert track.status is TrackStatus.DONE
    assert "Unknown Artist" in track.display_name


def test_folder_group_totals() -> None:
    group = FolderGroup(
        name="Disc 01",
        path="Music/Disc 01",
        tracks=[
            TrackItem(id="1", duration_sec=100, file_size_bytes=1000),
            TrackItem(id="2", duration_sec=200, file_size_bytes=2000),
        ],
    )
    assert group.size_bytes == 3000
    assert group.duration_sec == 300
