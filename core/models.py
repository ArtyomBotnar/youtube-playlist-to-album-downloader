"""Типы данных, контракты между ядром и UI, загрузка/сохранение конфигурации."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Некорректное содержимое config.json."""


class ExportFormat(str, Enum):
    MP3 = "mp3"
    AUDIOCD = "audiocd"


class SortMode(str, Enum):
    PLAYLIST = "playlist"
    ALPHABET = "alphabet"
    SMART_SHUFFLE = "smart_shuffle"


class TrackStatus(str, Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    DONE = "done"
    ERROR = "error"


class FilenameBlockKind(str, Enum):
    INDEX = "index"
    ARTIST = "artist"
    TITLE = "title"
    ALBUM = "album"
    YEAR = "year"
    GENRE = "genre"
    BITRATE = "bitrate"
    TEXT = "text"


@dataclass
class FilenameBlock:
    """Один блок конструктора имён файлов."""

    kind: FilenameBlockKind = FilenameBlockKind.TEXT
    text: str = ""

    def __post_init__(self) -> None:
        self.kind = FilenameBlockKind(self.kind)
        self.text = str(self.text)

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind.value, "text": self.text}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FilenameBlock":
        return cls(kind=data.get("kind", "text"), text=data.get("text", ""))


@dataclass
class TrackItem:
    """Единая модель трека на всём пути: парсинг -> отбор -> скачивание -> файл."""

    id: str = ""
    url: str = ""
    index: int = 0
    raw_title: str = ""
    channel: str = ""
    artist: str = ""
    title: str = ""
    album: str = ""
    year: int | None = None
    genre: str = ""
    duration_sec: int = 0
    is_available: bool = True
    is_selected: bool = True
    file_path: Path | None = None
    folder_name: str = ""
    file_size_bytes: int = 0
    status: TrackStatus = TrackStatus.PENDING
    error: str = ""
    cover_url: str = ""
    cover_bytes: bytes | None = None
    custom_filename: bool = False

    def __post_init__(self) -> None:
        self.status = TrackStatus(self.status)
        if self.file_path is not None:
            self.file_path = Path(self.file_path)

    @property
    def display_name(self) -> str:
        artist = self.artist or self.channel or "Unknown Artist"
        title = self.title or self.raw_title or f"Track {self.index}"
        return f"{artist} - {title}"


@dataclass
class FolderGroup:
    """Группа треков в одной целевой папке (корень или `Disc XX`)."""

    name: str
    path: Path
    tracks: list[TrackItem] = field(default_factory=list)
    limit_bytes: int | None = None
    limit_seconds: int | None = None
    overflow: bool = False

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    @property
    def size_bytes(self) -> int:
        return sum(track.file_size_bytes for track in self.tracks)

    @property
    def duration_sec(self) -> int:
        return sum(track.duration_sec for track in self.tracks)


def _default_template() -> list[FilenameBlock]:
    return [
        FilenameBlock(FilenameBlockKind.INDEX),
        FilenameBlock(FilenameBlockKind.ARTIST),
        FilenameBlock(FilenameBlockKind.TITLE),
    ]


@dataclass
class AppConfig:
    """Настройки приложения, сохраняемые в config.json (без cookies и токенов)."""

    export_format: ExportFormat = ExportFormat.MP3
    split_enabled: bool = False
    split_limit_mb: int = 700
    sort_mode: SortMode = SortMode.PLAYLIST
    use_ollama: bool = True
    ollama_model: str = "llama3"
    ollama_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "not-needed"
    generate_m3u: bool = True
    filename_template: list[FilenameBlock] = field(default_factory=_default_template)
    separator: str = " - "
    output_dir: Path = Path("CD_Music")
    playlist_url: str = ""
    ffmpeg_path: str = ""
    overwrite_existing: bool = True
    ask_before_delete: bool = True

    def __post_init__(self) -> None:
        self.export_format = ExportFormat(self.export_format)
        self.sort_mode = SortMode(self.sort_mode)
        self.output_dir = Path(self.output_dir)
        self.split_limit_mb = int(self.split_limit_mb)
        if self.split_limit_mb < 256:
            raise ConfigError("split_limit_mb должен быть не менее 256")
        self.separator = str(self.separator)
        self.filename_template = [
            block if isinstance(block, FilenameBlock) else FilenameBlock.from_dict(block)
            for block in self.filename_template
        ]
        if not self.filename_template:
            raise ConfigError("filename_template не может быть пустым")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["export_format"] = self.export_format.value
        data["sort_mode"] = self.sort_mode.value
        data["output_dir"] = str(self.output_dir)
        data["filename_template"] = [block.to_dict() for block in self.filename_template]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        if not isinstance(data, dict):
            raise ConfigError("config.json должен содержать JSON-объект")
        allowed = {item.name for item in fields(cls)}
        clean = {key: value for key, value in data.items() if key in allowed}
        return cls(**clean)

    def save(self, path: Path | str) -> Path:
        """Атомарная запись: сначала временный файл, затем замена."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(target)
        return target

    @classmethod
    def load(
        cls, path: Path | str, *, create_if_missing: bool = False
    ) -> "AppConfig":
        target = Path(path)
        if not target.exists():
            config = cls()
            if create_if_missing:
                config.save(target)
            return config
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ConfigError(f"Не удалось прочитать {target}: {exc}") from exc
        return cls.from_dict(data)
