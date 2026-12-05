"""Сканирование папки и операции с сохранёнными файлами: rename, swap, move."""

from __future__ import annotations

import errno
import re
import time
import uuid
from pathlib import Path
from typing import Callable, Sequence, TypeVar

from .metadata import (
    TrackMeta,
    build_filename,
    read_cover_bytes,
    read_id3_tags,
    sanitize_filename,
    split_title,
    write_id3_tags,
)
from .models import AppConfig, ExportFormat, FolderGroup, TrackItem, TrackStatus
from .organizer import (
    AUDIO_CD_LIMIT_SEC,
    MB,
    PAUSE_SEC,
    DiscPlan,
    effective_limit_mb,
    generate_cue_files,
    generate_playlists,
)

AUDIO_EXTENSIONS = {".mp3", ".wav"}

# Windows может не сразу отпустить файл после остановки QMediaPlayer или
# другого процесса: делаем несколько коротких повторов файловых операций.
FILE_OP_RETRY_ATTEMPTS = 8
FILE_OP_RETRY_DELAY_SEC = 0.1

T = TypeVar("T")


def _is_transient_file_lock(exc: OSError) -> bool:
    return isinstance(exc, PermissionError) or exc.errno in {
        errno.EACCES,
        errno.EPERM,
        errno.EBUSY,
    }


def _retry_file_operation(operation: Callable[[], T]) -> T:
    """Повторяет операцию, если файл временно занят другим процессом."""
    for attempt in range(FILE_OP_RETRY_ATTEMPTS):
        try:
            return operation()
        except OSError as exc:
            if attempt == FILE_OP_RETRY_ATTEMPTS - 1 or not _is_transient_file_lock(exc):
                raise
            time.sleep(FILE_OP_RETRY_DELAY_SEC)
    raise RuntimeError("Файловая операция не выполнилась")


def _replace_with_retry(source: Path, target: Path) -> None:
    _retry_file_operation(lambda: source.replace(target))


def _unlink_with_retry(path: Path) -> None:
    _retry_file_operation(path.unlink)


def _meta_from_track(track: TrackItem) -> TrackMeta:
    return TrackMeta(
        artist=track.artist or track.channel or "Unknown Artist",
        title=track.title or track.raw_title or f"Track {track.index}",
        album=track.album,
        year=track.year,
        genre=track.genre,
    )


def _resolve_root(root: Path | str) -> Path:
    base = Path(root).expanduser()
    if not base.is_absolute():
        base = (Path.cwd() / base).resolve()
    else:
        base = base.resolve()
    return base


def directory_signature(root: Path | str) -> tuple[tuple[str, int, int], ...]:
    """Быстрый отпечаток аудиофайлов: путь, размер и время изменения.

    Позволяет понять, менялась ли папка, не читая теги и обложки всех файлов.
    """
    base = _resolve_root(root)
    if not base.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    for path in base.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append(
            (str(path.relative_to(base)), stat.st_size, stat.st_mtime_ns)
        )
    return tuple(sorted(entries))


def scan_directory(root: Path | str, config: AppConfig | None = None) -> list[FolderGroup]:
    """Рекурсивно находит аудиофайлы и читает их теги и длительность."""
    base = _resolve_root(root)
    if not base.is_dir():
        return []

    groups: dict[str, FolderGroup] = {}
    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        relative = path.parent.relative_to(base)
        name = "" if relative == Path(".") else relative.as_posix()
        group = groups.setdefault(name, FolderGroup(name=name, path=path.parent))
        info = read_id3_tags(path)
        stem = path.stem
        stem_match = re.match(r"^(\d+)\s*[-_. ]+\s*(.+)$", stem)
        raw_title = stem_match.group(2) if stem_match else stem
        index = info["track_number"] or (
            int(stem_match.group(1)) if stem_match else len(group.tracks) + 1
        )
        artist = info["artist"]
        title = info["title"]
        if not artist or not title or title == path.stem:
            parsed_artist, parsed_title = split_title(raw_title, artist)
            artist = artist or parsed_artist
            title = parsed_title or title
        group.tracks.append(
            TrackItem(
                id=str(path),
                url=path.as_uri(),
                index=index,
                raw_title=raw_title,
                channel=artist,
                artist=artist,
                title=title,
                album=info["album"],
                year=info["year"],
                genre=info["genre"],
                duration_sec=info["duration_sec"],
                file_path=path,
                folder_name=name,
                file_size_bytes=path.stat().st_size,
                cover_bytes=read_cover_bytes(path),
                status=TrackStatus.DONE,
            )
        )

    result = [groups[name] for name in sorted(groups, key=lambda n: (bool(n), n))]
    for group in result:
        group.tracks.sort(key=lambda track: (track.index, track.raw_title))
        for index, track in enumerate(group.tracks, start=1):
            track.index = index
        if config is not None:
            _apply_limits(group, config)
    return result


def _apply_limits(group: FolderGroup, config: AppConfig) -> None:
    if config.export_format is ExportFormat.AUDIOCD:
        group.limit_seconds = AUDIO_CD_LIMIT_SEC
        group.limit_bytes = None
    else:
        group.limit_bytes = int(effective_limit_mb(config.split_limit_mb) * MB)
        group.limit_seconds = None
    group.overflow = is_group_over_limit(group, config)


def group_fill(group: FolderGroup, config: AppConfig) -> tuple[float, float, bool]:
    """Возвращает (заполнение, лимит, переполнение) в МБ или минутах."""
    if config.export_format is ExportFormat.AUDIOCD:
        used = float(group.duration_sec + PAUSE_SEC * max(0, len(group.tracks) - 1))
        limit = float(group.limit_seconds or AUDIO_CD_LIMIT_SEC)
        return used / 60.0, limit / 60.0, group.overflow
    used = group.size_bytes / MB
    limit = (group.limit_bytes or int(effective_limit_mb(config.split_limit_mb) * MB)) / MB
    return used, limit, group.overflow


def is_group_over_limit(
    group: FolderGroup,
    config: AppConfig,
    extra: TrackItem | None = None,
    *,
    excluding: TrackItem | None = None,
) -> bool:
    """Проверяет лимит тома с учётом гипотетического добавления/удаления трека."""
    if not config.split_enabled:
        return False
    tracks = [track for track in group.tracks if track is not excluding]
    if extra is not None:
        tracks.append(extra)
    if config.export_format is ExportFormat.AUDIOCD:
        seconds = sum(track.duration_sec for track in tracks)
        seconds += PAUSE_SEC * max(0, len(tracks) - 1)
        return seconds > AUDIO_CD_LIMIT_SEC
    total = sum(track.file_size_bytes for track in tracks)
    return total > int(effective_limit_mb(config.split_limit_mb) * MB)


def target_path(
    track: TrackItem,
    target_dir: Path | str,
    config: AppConfig,
    index: int | None = None,
    extension: str | None = None,
) -> Path:
    number = index if index is not None else track.index
    if extension is None:
        extension = (
            track.file_path.suffix.lstrip(".").lower()
            if track.file_path
            else ("wav" if config.export_format is ExportFormat.AUDIOCD else "mp3")
        )
    artist = track.artist or track.channel
    title = track.title
    if not title and track.raw_title:
        artist, title = split_title(track.raw_title, artist or "")
    meta = TrackMeta(
        artist=artist or "Unknown Artist",
        title=title or f"Track {number}",
        album=track.album,
        year=track.year,
        genre=track.genre,
    )
    name = build_filename(
        track=track,
        meta=meta,
        index=number,
        template=config.filename_template,
        separator=config.separator,
        extension=extension,
        bitrate_kbps=320 if extension == "mp3" else None,
    )
    return Path(target_dir) / name


def _free_path(path: Path, config: AppConfig) -> Path:
    if not path.exists():
        return path
    if config.overwrite_existing:
        _unlink_with_retry(path)
        return path
    stem, suffix = path.stem, path.suffix
    counter = 2
    while path.exists():
        path = path.with_name(f"{stem} ({counter}){suffix}")
        counter += 1
    return path


def rename_track(track: TrackItem, new_name: str, config: AppConfig) -> Path:
    """Переименовывает файл, очищая имя санитайзером."""
    if track.file_path is None or not track.file_path.exists():
        raise FileNotFoundError("Файл трека не найден")
    suffix = track.file_path.suffix
    cleaned = sanitize_filename(Path(new_name).stem) or f"{track.index:02d} - Track"
    target = _free_path(track.file_path.with_name(cleaned + suffix), config)
    _replace_with_retry(track.file_path, target)
    track.file_path = target
    track.custom_filename = True
    return target


def rename_to_template(track: TrackItem, config: AppConfig) -> Path:
    if track.file_path is None:
        raise FileNotFoundError("Файл трека не найден")
    target = _free_path(
        target_path(track, track.file_path.parent, config), config
    )
    if target == track.file_path:
        return target
    _replace_with_retry(track.file_path, target)
    track.file_path = target
    return target


def update_tags(
    track: TrackItem,
    artist: str,
    title: str,
    config: AppConfig,
    *,
    rename: bool = False,
) -> TrackItem:
    """Перезаписывает ID3-теги и опционально переименовывает файл."""
    if track.file_path is None or not track.file_path.exists():
        raise FileNotFoundError("Файл трека не найден")
    track.artist = artist
    track.title = title
    if track.file_path.suffix.lower() == ".mp3":
        write_id3_tags(
            track.file_path,
            artist=artist,
            title=title,
            album=track.album,
            year=track.year,
            genre=track.genre,
            track_number=track.index,
        )
    if rename:
        rename_to_template(track, config)
    return track


def _sync_index_in_filename(name: str, index: int) -> str:
    """Заменяет ведущий номер в имени файла, сохраняя остальную часть."""
    match = re.match(r"^(\s*\d+)(\s*[-_. ]+\s*.+)$", name)
    if match:
        return f"{index:02d}{match.group(2)}"
    return f"{index:02d} - {name.lstrip()}"


def renumber_group(group: FolderGroup, config: AppConfig) -> None:
    """Пересчитывает номера и переименовывает файлы целой папки.

    Если пользователь вручную задал имя файла (custom_filename), при
    перемещении/свапе сохраняем его и меняем только ведущий номер.
    """
    tracks = list(group.tracks)
    for index, track in enumerate(tracks, start=1):
        track.index = index
    temporaries: list[tuple[TrackItem, Path]] = []
    for track in tracks:
        if track.file_path is None or not track.file_path.exists():
            continue
        temporary = track.file_path.with_name(
            f"__renumber_{uuid.uuid4().hex}{track.file_path.suffix}"
        )
        _replace_with_retry(track.file_path, temporary)
        temporaries.append((track, temporary))

    for track, temporary in temporaries:
        if track.custom_filename:
            desired_name = _sync_index_in_filename(
                track.file_path.name if track.file_path else temporary.name, track.index
            )
            cleaned = sanitize_filename(Path(desired_name).stem)
            target = temporary.parent / f"{cleaned}{temporary.suffix}"
            if target.exists():
                _unlink_with_retry(target)
        else:
            target = target_path(track, temporary.parent, config)
            if target.exists():
                _unlink_with_retry(target)
        _replace_with_retry(temporary, target)
        track.file_path = target
        if target.suffix.lower() == ".mp3":
            write_id3_tags(
                target,
                artist=track.artist or track.channel,
                title=track.title or track.raw_title,
                album=track.album,
                year=track.year,
                genre=track.genre,
                track_number=track.index,
            )


def reorder_group(
    group: FolderGroup,
    source: TrackItem,
    target: TrackItem,
    config: AppConfig,
    *,
    before: bool = True,
) -> None:
    """Переставляет трек внутри папки и авто-нумерует файлы."""
    if source not in group.tracks or target not in group.tracks or source is target:
        return
    group.tracks.remove(source)
    destination = group.tracks.index(target)
    if not before:
        destination += 1
    group.tracks.insert(destination, source)
    for index, track in enumerate(group.tracks, start=1):
        track.index = index
    renumber_group(group, config)


def swap_tracks(
    first: TrackItem,
    second: TrackItem,
    config: AppConfig,
    groups: Sequence[FolderGroup] | None = None,
) -> tuple[Path, Path]:
    """Меняет треки местами (позиции/номера), переименовывая файлы по шаблону."""
    first_path, second_path = first.file_path, second.file_path
    if first_path is None or second_path is None:
        raise ValueError("Оба трека должны иметь файлы")
    if not first_path.exists() or not second_path.exists():
        raise FileNotFoundError("Один из файлов не найден")

    groups = list(groups or [])
    first_group = next((g for g in groups if first in g.tracks), None)
    second_group = next((g for g in groups if second in g.tracks), None)

    if first_group is None or second_group is None:
        # Без групп просто меняем порядок в пределах одного неизвестного каталога.
        if first_path.parent != second_path.parent:
            raise ValueError("Для межпапочного swap нужны группы")
        first.index, second.index = second.index, first.index
        renumber_group(FolderGroup(name=first.folder_name, path=first_path.parent, tracks=[second, first]), config)
        return first.file_path, second.file_path  # type: ignore[return-value]

    first_pos = first_group.tracks.index(first)
    second_pos = second_group.tracks.index(second)

    # Переставляем треки в группах.
    first_group.tracks[first_pos], second_group.tracks[second_pos] = second, first

    if first_group is second_group:
        renumber_group(first_group, config)
        return first.file_path, second.file_path  # type: ignore[return-value]

    # Межпапочный swap: переносим физические файлы в каталоги целевых групп.
    first_target_dir = Path(second_group.path)
    second_target_dir = Path(first_group.path)
    first_target_dir.mkdir(parents=True, exist_ok=True)
    second_target_dir.mkdir(parents=True, exist_ok=True)

    first_temp = first_target_dir / f"__swap_{uuid.uuid4().hex}{first_path.suffix}"
    second_temp = second_target_dir / f"__swap_{uuid.uuid4().hex}{second_path.suffix}"
    _replace_with_retry(first_path, first_temp)
    _replace_with_retry(second_path, second_temp)

    # После обмена позициями first оказался в second_group, second - в first_group.
    first.file_path = first_temp
    second.file_path = second_temp
    first.folder_name = second_group.name
    second.folder_name = first_group.name

    renumber_group(first_group, config)
    renumber_group(second_group, config)
    return first.file_path, second.file_path  # type: ignore[return-value]


def move_track(
    track: TrackItem,
    target_group: FolderGroup,
    config: AppConfig,
    groups: Sequence[FolderGroup] | None = None,
    *,
    before: TrackItem | None = None,
) -> FolderGroup:
    """Переносит файл в другую папку (или в конец той же) с авто-нумерацией."""
    source_group = next(
        (group for group in (groups or []) if track in group.tracks), None
    )
    if source_group is not None and source_group is not target_group:
        source_group.tracks.remove(track)

    if track in target_group.tracks:
        target_group.tracks.remove(track)
    if before in target_group.tracks and before is not track:
        insertion = target_group.tracks.index(before)
    else:
        insertion = len(target_group.tracks)
    target_group.tracks.insert(insertion, track)

    for index, item in enumerate(target_group.tracks, start=1):
        item.index = index

    target_dir = Path(target_group.path)
    target_dir.mkdir(parents=True, exist_ok=True)
    desired = target_path(track, target_dir, config)
    destination = desired if desired == track.file_path else _free_path(desired, config)
    if track.file_path is not None and track.file_path.exists() and destination != track.file_path:
        _replace_with_retry(track.file_path, destination)
    track.file_path = destination
    track.folder_name = target_group.name
    renumber_group(target_group, config)
    if source_group is not None and source_group is not target_group:
        renumber_group(source_group, config)
    return source_group or target_group


def delete_track(
    track: TrackItem, groups: Sequence[FolderGroup], config: AppConfig  # noqa: ARG001
) -> FolderGroup | None:
    """Удаляет файл с диска и из группы."""
    for group in groups:
        if track not in group.tracks:
            continue
        if track.file_path is not None and track.file_path.exists():
            _unlink_with_retry(track.file_path)
        group.tracks.remove(track)
        for index, item in enumerate(group.tracks, start=1):
            item.index = index
        renumber_group(group, config)
        return group
    return None


def refresh_playlists(
    groups: Sequence[FolderGroup],
    root: Path | str,
    config: AppConfig,
    *,
    generate_cue: bool = False,
) -> list[Path]:
    """Перезаписывает .m3u8 и (по запросу) .cue после ручных изменений."""
    plans = [
        DiscPlan(
            name=group.name,
            tracks=list(group.tracks),
            limit_value=float(group.limit_seconds or 0),
            used_value=float(group.duration_sec),
        )
        for group in groups
    ]
    written = generate_playlists(plans, root, enabled=config.generate_m3u)
    if generate_cue:
        written.extend(generate_cue_files(plans, root, enabled=True))
    return written
