"""Сортировка, нарезка на тома и генерация .m3u8 / .cue."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

from .models import AppConfig, ExportFormat, SortMode, TrackItem

MB = 1024 * 1024
MB_PER_MINUTE_320 = 2.4
AUDIO_CD_LIMIT_SEC = 80 * 60
PAUSE_SEC = 2
CD_695_RESERVE_MB = 5


@dataclass
class DiscPlan:
    """Одна папка-том: имя '' означает корень без разбиения."""

    name: str = ""
    tracks: list[TrackItem] = field(default_factory=list)
    limit_value: float = 0.0
    used_value: float = 0.0


def effective_limit_mb(limit_mb: int) -> float:
    """Для пресета 700 МБ оставляем 5 МБ под файловую систему."""
    limit = int(limit_mb)
    return float(limit - CD_695_RESERVE_MB) if limit == 700 else float(limit)


def _artist_key(track: TrackItem) -> str:
    return (track.artist or track.channel or "Unknown Artist").casefold()


def _title_key(track: TrackItem) -> str:
    return (track.title or track.raw_title).casefold()


def _smart_shuffle(tracks: Sequence[TrackItem]) -> list[TrackItem]:
    """Жадное чередование исполнителей: не ставим одного автора подряд."""
    buckets: dict[str, list[TrackItem]] = {}
    for track in tracks:
        buckets.setdefault(_artist_key(track), []).append(track)
    keys = list(buckets)
    result: list[TrackItem] = []

    while True:
        added = False
        last = _artist_key(result[-1]) if result else None
        has_alternatives = any(buckets[key] for key in keys if key != last)
        for key in keys:
            bucket = buckets[key]
            if not bucket:
                continue
            if key == last and has_alternatives:
                continue
            result.append(bucket.pop(0))
            added = True
            break
        if not added:
            break
    return result


def sort_tracks(
    tracks: Sequence[TrackItem], mode: SortMode, *, renumber: bool = True
) -> list[TrackItem]:
    """Возвращает перенумерованный список в выбранном порядке."""
    ordered = list(tracks)
    if mode is SortMode.ALPHABET:
        ordered.sort(key=lambda track: (_artist_key(track), _title_key(track)))
    elif mode is SortMode.SMART_SHUFFLE:
        ordered = _smart_shuffle(ordered)

    if renumber:
        for index, track in enumerate(ordered, start=1):
            track.index = index
    return ordered


def estimate_track_mb(track: TrackItem) -> float:
    if track.file_size_bytes > 0:
        return track.file_size_bytes / MB
    return track.duration_sec / 60.0 * MB_PER_MINUTE_320


def predict_total_mb(tracks: Sequence[TrackItem]) -> float:
    return sum(estimate_track_mb(track) for track in tracks)


def _name_plans(plans: list[DiscPlan]) -> list[DiscPlan]:
    if len(plans) > 1:
        for number, plan in enumerate(plans, start=1):
            plan.name = f"Disc {number:02d}"
    else:
        for plan in plans:
            plan.name = ""
    return plans


def pack_by_size(
    tracks: Sequence[TrackItem], limit_mb: int
) -> list[DiscPlan]:
    """Sequential packing по объёму, без нарушения порядка треков."""
    limit = effective_limit_mb(limit_mb) * MB
    plans: list[DiscPlan] = []
    current: DiscPlan | None = None
    used_bytes = 0

    for track in tracks:
        size_bytes = int(estimate_track_mb(track) * MB)
        if current is None or (used_bytes + size_bytes > limit and current.tracks):
            current = DiscPlan(limit_value=limit / MB)
            plans.append(current)
            used_bytes = 0
        current.tracks.append(track)
        used_bytes += size_bytes
        current.used_value = used_bytes / MB
    return _name_plans(plans)


def _disc_duration(track: TrackItem, *, has_previous: bool) -> int:
    return track.duration_sec + (PAUSE_SEC if has_previous else 0)


def pack_by_duration(
    tracks: Sequence[TrackItem], limit_sec: int = AUDIO_CD_LIMIT_SEC
) -> list[DiscPlan]:
    """Sequential packing по хронометражу с 2-секундными паузами."""
    plans: list[DiscPlan] = []
    current: DiscPlan | None = None

    for track in tracks:
        cost = _disc_duration(track, has_previous=bool(current and current.tracks))
        if current is None or (
            current.used_value + cost > limit_sec and current.tracks
        ):
            current = DiscPlan(limit_value=float(limit_sec))
            plans.append(current)
            cost = _disc_duration(track, has_previous=False)
        current.tracks.append(track)
        current.used_value += cost
    return _name_plans(plans)


def audio_cd_exceeded(tracks: Sequence[TrackItem]) -> tuple[bool, int]:
    """Возвращает (превышен лимит 80 мин, сколько дисков потребуется)."""
    plans = pack_by_duration(tracks)
    total = sum(
        track.duration_sec + (PAUSE_SEC if index else 0)
        for index, track in enumerate(tracks)
    )
    return total > AUDIO_CD_LIMIT_SEC, len(plans)


def trim_to_duration(
    tracks: Sequence[TrackItem], limit_sec: int = AUDIO_CD_LIMIT_SEC
) -> list[TrackItem]:
    """Оставляет первые треки, укладывающиеся в лимит с учётом пауз."""
    selected: list[TrackItem] = []
    used = 0
    for track in tracks:
        cost = _disc_duration(track, has_previous=bool(selected))
        if selected and used + cost > limit_sec:
            break
        selected.append(track)
        used += cost
    return selected


def plan_discs(tracks: Sequence[TrackItem], config: AppConfig) -> list[DiscPlan]:
    if not tracks:
        return []
    if not config.split_enabled:
        plan = DiscPlan(tracks=list(tracks))
        plan.used_value = (
            sum(track.duration_sec for track in tracks)
            if config.export_format is ExportFormat.AUDIOCD
            else predict_total_mb(tracks)
        )
        plan.limit_value = (
            float(AUDIO_CD_LIMIT_SEC)
            if config.export_format is ExportFormat.AUDIOCD
            else effective_limit_mb(config.split_limit_mb)
        )
        return [plan]
    if config.export_format is ExportFormat.AUDIOCD:
        return pack_by_duration(tracks)
    return pack_by_size(tracks, config.split_limit_mb)


def format_size(megabytes: float) -> str:
    return (
        f"{megabytes / 1024:.2f} ГБ"
        if megabytes >= 1024
        else f"{megabytes:.0f} МБ"
    )


def summary_text(tracks: Sequence[TrackItem], config: AppConfig) -> str:
    count = len(tracks)
    if config.export_format is ExportFormat.AUDIOCD:
        total = sum(track.duration_sec for track in tracks)
        total += PAUSE_SEC * max(0, count - 1)
        discs = len(pack_by_duration(tracks))
        return (
            f"Общая длительность: ~{total // 60} мин ({count} треков) "
            f"— потребуется {discs} Audio CD"
        )
    megabytes = predict_total_mb(tracks)
    cds = math.ceil(megabytes / 695.0) if megabytes else 0
    dvds = math.ceil(megabytes / 4700.0) if megabytes else 0
    return (
        f"Общий размер: ~{format_size(megabytes)} ({count} треков) "
        f"— потребуется ~{cds} CD или {dvds} DVD"
    )


def write_m3u8(
    tracks: Sequence[TrackItem], playlist_path: Path, base_dir: Path
) -> Path:
    """Записывает .m3u8 в UTF-8 с относительными путями."""
    lines = ["#EXTM3U"]
    for track in tracks:
        if track.file_path is None:
            continue
        if _is_relative(track.file_path, base_dir):
            relative = Path(track.file_path).relative_to(base_dir).as_posix()
        else:
            relative = Path(track.file_path).name
        duration = int(track.duration_sec) if track.duration_sec else -1
        performer = track.artist or track.channel or "Unknown Artist"
        title = track.title or track.raw_title
        lines.append(f"#EXTINF:{duration},{performer} - {title}")
        lines.append(relative)
    playlist_path.parent.mkdir(parents=True, exist_ok=True)
    playlist_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return playlist_path


def _is_relative(path: Path, base_dir: Path) -> bool:
    try:
        Path(path).relative_to(base_dir)
        return True
    except ValueError:
        return False


def generate_playlists(
    plans: Sequence[DiscPlan], output_dir: Path | str, *, enabled: bool = True
) -> list[Path]:
    """Локальные плейлисты в Disc XX и общий плейлист в корне."""
    if not enabled:
        return []
    root = Path(output_dir)
    written: list[Path] = []
    for plan in plans:
        folder = root / plan.name if plan.name else root
        if plan.name:
            written.append(write_m3u8(plan.tracks, folder / "Playlist.m3u8", folder))
    all_tracks = [track for plan in plans for track in plan.tracks]
    written.append(write_m3u8(all_tracks, root / "Playlist.m3u8", root))
    return written


def _cue_value(text: str) -> str:
    return str(text or "").replace('"', '\\"').replace("\n", " ")


def write_cue(plan: DiscPlan, output_dir: Path | str, number: int) -> Path:
    """Генерирует .cue с CD-Text для папки диска."""
    root = Path(output_dir)
    folder = root / plan.name if plan.name else root
    lines: list[str] = []
    if plan.tracks:
        first = plan.tracks[0]
        genre = next((track.genre for track in plan.tracks if track.genre), "")
        year = next((track.year for track in plan.tracks if track.year), None)
        if genre:
            lines.append(f'REM GENRE "{_cue_value(genre)}"')
        if year:
            lines.append(f"REM DATE {year}")
        lines.append(f'PERFORMER "{_cue_value(first.artist or first.channel)}"')
        lines.append(f'TITLE "{_cue_value(first.album or "Playlist")}"')

    for track_number, track in enumerate(plan.tracks, start=1):
        filename = (
            track.file_path.name
            if track.file_path
            else f"{track.index:02d} - {track.title or track.raw_title}.wav"
        )
        lines.append(f'FILE "{_cue_value(filename)}" WAVE')
        lines.append(f"  TRACK {track_number:02d} AUDIO")
        lines.append(f'    TITLE "{_cue_value(track.title or track.raw_title)}"')
        lines.append(
            f'    PERFORMER "{_cue_value(track.artist or track.channel)}"'
        )
        lines.append("    INDEX 01 00:00:00")

    cue_name = plan.name or f"Disc {number:02d}"
    target = folder / f"{cue_name}.cue"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def generate_cue_files(
    plans: Sequence[DiscPlan], output_dir: Path | str, *, enabled: bool = True
) -> list[Path]:
    if not enabled:
        return []
    return [
        write_cue(plan, output_dir, number)
        for number, plan in enumerate(plans, start=1)
    ]
