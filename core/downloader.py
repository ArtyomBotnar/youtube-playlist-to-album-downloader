"""Работа с yt-dlp: парсинг плейлиста, скачивание и конвертация в MP3/WAV."""

from __future__ import annotations

import os
import re
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import parse_qs, quote, urlsplit, urlunsplit

import yt_dlp

from .models import ExportFormat, TrackItem, TrackStatus


class DownloadError(RuntimeError):
    """Общая ошибка скачивания/конвертации."""


class DownloadCancelled(DownloadError):
    """Загрузка отменена пользователем."""


class FFmpegNotFoundError(DownloadError):
    """Не найден исполняемый файл FFmpeg."""


class PlaylistFetchError(DownloadError):
    """Не удалось получить список треков из плейлиста."""


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
PLAYLIST_FETCH_FALLBACK = "Не удалось получить список треков."
PLAYLIST_FETCH_HINT = (
    "Убедитесь, что плейлист общедоступен или подключены cookies пользователя, "
    "имеющего доступ к плейлисту."
)


def clean_ytdlp_error(message: object) -> str:
    """Убирает ANSI-коды и служебный префикс ``ERROR:`` из сообщения yt-dlp."""
    text = ANSI_ESCAPE_RE.sub("", str(message or "")).strip()
    if text.upper().startswith("ERROR:"):
        text = text[len("ERROR:") :].strip()
    return text


def format_playlist_error(message: object = "") -> str:
    """Дополняет причину сбоя подсказкой про доступ и cookies."""
    text = clean_ytdlp_error(message) or PLAYLIST_FETCH_FALLBACK
    if PLAYLIST_FETCH_HINT not in text:
        text = f"{text}\n\n{PLAYLIST_FETCH_HINT}"
    return text


class _YtDlpErrorLogger:
    """Перехватывает сообщения yt-dlp, чтобы показать причину сбоя пользователю."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def debug(self, message: object) -> None:
        return None

    def info(self, message: object) -> None:
        return None

    def warning(self, message: object) -> None:
        return None

    def error(self, message: object) -> None:
        self.errors.append(clean_ytdlp_error(message))


YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}


def normalize_playlist_url(url: str) -> str:
    """Приводит watch-ссылку с `list=` к канонической ссылке на плейлист."""
    raw = str(url or "").strip()
    if not raw:
        return raw
    parts = urlsplit(raw)
    if (parts.hostname or "").lower() not in YOUTUBE_HOSTS:
        return raw
    if parts.path.lower() == "/playlist":
        return raw

    playlist_ids = parse_qs(parts.query).get("list") or []
    if not playlist_ids or not playlist_ids[0]:
        return raw
    playlist_id = quote(playlist_ids[0], safe="")
    return urlunsplit(
        ("https", "www.youtube.com", "/playlist", f"list={playlist_id}", "")
    )


@dataclass
class DownloadProgress:
    index: int
    status: str
    percent: float | None = None
    downloaded_bytes: int = 0
    total_bytes: int = 0
    message: str = ""
    track_id: str = ""


ProgressCallback = Callable[[DownloadProgress], None]


@dataclass
class DownloadResult:
    """Результат одного трека: путь временного файла и сырые метаданные."""

    track: TrackItem
    path: Path | None = None
    info: dict[str, Any] = field(default_factory=dict)
    error: str = ""


ResultCallback = Callable[[DownloadResult], None]


def resolve_ffmpeg_path(
    explicit: Path | str | None = None, app_dir: Path | str | None = None
) -> str | None:
    """Ищет FFmpeg: явный путь -> env -> PATH -> папка приложения."""
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate)
        return None

    env_path = os.environ.get("FFMPEG_BINARY")
    if env_path and Path(env_path).is_file():
        return env_path

    found = shutil.which("ffmpeg")
    if found:
        return found

    if app_dir:
        base = Path(app_dir)
        for name in ("ffmpeg.exe", "ffmpeg", "bin/ffmpeg.exe", "bin/ffmpeg"):
            candidate = base / name
            if candidate.is_file():
                return str(candidate)
    return None


def _safe_stem(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", value)
    return cleaned.strip().strip(".") or "track"


class YtDlpDownloader:
    """Инкапсулирует все обращения к yt-dlp и FFmpeg."""

    def __init__(
        self,
        *,
        cookiefile: Path | str | None = None,
        cookiesfrombrowser: tuple[str, str | None] | None = None,
        ffmpeg_path: Path | str | None = None,
        progress_callback: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
        ydl_factory: Callable[..., Any] = yt_dlp.YoutubeDL,
    ) -> None:
        self.cookiefile = Path(cookiefile) if cookiefile else None
        self.cookiesfrombrowser = cookiesfrombrowser
        self.ffmpeg_path = Path(ffmpeg_path) if ffmpeg_path else None
        self.progress_callback = progress_callback
        self.cancel_event = cancel_event
        self._ydl_factory = ydl_factory

    def _cookie_options(self) -> dict[str, Any]:
        if self.cookiefile:
            return {"cookiefile": str(self.cookiefile)}
        if self.cookiesfrombrowser:
            browser, profile = self.cookiesfrombrowser
            return {"cookiesfrombrowser": (browser, profile)}
        return {}

    def _make_options(self, extra: dict[str, Any]) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            **self._cookie_options(),
            **extra,
        }
        ffmpeg = resolve_ffmpeg_path(self.ffmpeg_path, Path.cwd())
        if ffmpeg:
            options["ffmpeg_location"] = ffmpeg
        return options

    def fetch_playlist(self, url: str) -> list[TrackItem]:
        """Быстрый парсинг списка видео без скачивания аудио.

        Если плейлист недоступен, поднимает :class:`PlaylistFetchError` с
        причиной, которую сообщил yt-dlp (например, «плейлист не существует»).
        """
        logger = _YtDlpErrorLogger()
        options = self._make_options(
            {
                "extract_flat": True,
                "skip_download": True,
                "ignoreerrors": True,
                "logger": logger,
            }
        )
        try:
            with self._ydl_factory(options) as ydl:
                info = ydl.extract_info(normalize_playlist_url(url), download=False)
        except Exception as exc:
            reason = clean_ytdlp_error(exc)
            if not reason:
                reason = next(
                    (item for item in reversed(logger.errors) if item),
                    PLAYLIST_FETCH_FALLBACK,
                )
            raise PlaylistFetchError(format_playlist_error(reason)) from exc

        info = info or {}
        entries: list[dict[str, Any] | None] = list(info.get("entries") or [])
        if not entries:
            reason = next(
                (item for item in reversed(logger.errors) if item),
                PLAYLIST_FETCH_FALLBACK,
            )
            raise PlaylistFetchError(format_playlist_error(reason))
        tracks: list[TrackItem] = []
        for index, entry in enumerate(entries, start=1):
            if not entry:
                tracks.append(
                    TrackItem(
                        id=f"unavailable-{index:04d}",
                        index=index,
                        raw_title="[Удалённое видео — недоступно]",
                        is_available=False,
                        is_selected=False,
                        status=TrackStatus.ERROR,
                    )
                )
                continue

            video_id = str(entry.get("id") or "")
            video_url = entry.get("url") or (
                f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
            )
            availability = str(entry.get("availability") or "")
            is_available = (
                availability.lower() not in {"private", "unavailable", "removed"}
                and not bool(entry.get("is_unavailable"))
            )
            duration = entry.get("duration") or 0
            try:
                duration_sec = int(duration)
            except (TypeError, ValueError):
                duration_sec = 0

            tracks.append(
                TrackItem(
                    id=video_id,
                    url=str(video_url),
                    index=index,
                    raw_title=str(entry.get("title") or f"Track {index}"),
                    channel=str(
                        entry.get("channel")
                        or entry.get("uploader")
                        or entry.get("channel_title")
                        or ""
                    ),
                    duration_sec=duration_sec,
                    is_available=is_available,
                    is_selected=is_available,
                    cover_url=str(entry.get("thumbnail") or ""),
                )
            )
        return tracks

    def download_track(
        self,
        track: TrackItem,
        output_dir: Path | str,
        export_format: ExportFormat = ExportFormat.MP3,
    ) -> DownloadResult:
        """Скачивает один трек во временный файл и возвращает сырые метаданные."""
        if self.cancel_event and self.cancel_event.is_set():
            raise DownloadCancelled("Загрузка отменена")

        export_format = ExportFormat(export_format)
        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)

        ffmpeg = resolve_ffmpeg_path(self.ffmpeg_path, Path.cwd())
        if not ffmpeg:
            raise FFmpegNotFoundError(
                "FFmpeg не найден. Установите его или укажите путь в настройках."
            )

        stem = _safe_stem(f"temp_{track.index:04d}_{track.id[:8]}")
        extension = "mp3" if export_format is ExportFormat.MP3 else "wav"
        postprocessors: list[dict[str, Any]]
        if export_format is ExportFormat.MP3:
            postprocessors = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }
            ]
        else:
            # `postprocessor_args` — опция верхнего уровня yt-dlp, а не поле
            # отдельного постпроцессора (иначе FFmpegExtractAudioPP падает).
            postprocessors = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "wav",
                }
            ]

        def progress_hook(payload: dict[str, Any]) -> None:
            if self.cancel_event and self.cancel_event.is_set():
                raise DownloadCancelled(f"Загрузка трека #{track.index} отменена")
            if self.progress_callback is None:
                return
            total = int(
                payload.get("total_bytes")
                or payload.get("total_bytes_estimate")
                or 0
            )
            downloaded = int(payload.get("downloaded_bytes") or 0)
            self.progress_callback(
                DownloadProgress(
                    index=track.index,
                    status=str(payload.get("status") or ""),
                    percent=(downloaded / total * 100.0) if total else None,
                    downloaded_bytes=downloaded,
                    total_bytes=total,
                    message=str(payload.get("filename") or track.raw_title),
                    track_id=track.id,
                )
            )

        extra: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": str(target_dir / f"{stem}.%(ext)s"),
            "postprocessors": postprocessors,
            "progress_hooks": [progress_hook],
        }
        if export_format is ExportFormat.AUDIOCD:
            # Red Book: PCM 16-bit / 44.1 kHz / stereo.
            extra["postprocessor_args"] = {
                "extractaudio+ffmpeg": [
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                ]
            }
        options = self._make_options(extra)

        with self._ydl_factory(options) as ydl:
            info = ydl.extract_info(track.url, download=True) or {}

        return DownloadResult(
            track=track,
            path=target_dir / f"{stem}.{extension}",
            info=info,
        )

    def download_all(
        self,
        tracks: Sequence[TrackItem],
        output_dir: Path | str,
        export_format: ExportFormat = ExportFormat.MP3,
        on_result: ResultCallback | None = None,
    ) -> list[DownloadResult]:
        """Скачивает выбранные треки, изолируя ошибки каждого трека."""
        results: list[DownloadResult] = []
        for track in tracks:
            if self.cancel_event and self.cancel_event.is_set():
                break
            if not track.is_available:
                continue

            track.status = TrackStatus.DOWNLOADING
            try:
                result = self.download_track(track, output_dir, export_format)
            except Exception as exc:  # один плохой трек не должен рушить очередь
                if self.cancel_event and self.cancel_event.is_set():
                    track.status = TrackStatus.PENDING
                    break
                track.status = TrackStatus.ERROR
                track.error = str(exc)
                result = DownloadResult(track=track, error=str(exc))
                results.append(result)
                if on_result:
                    try:
                        on_result(result)
                    except Exception:
                        pass
                continue

            if on_result:
                try:
                    on_result(result)
                except Exception as exc:
                    track.status = TrackStatus.ERROR
                    track.error = str(exc)
                    result = DownloadResult(track=track, error=str(exc), info=result.info)
                    results.append(result)
                    if on_result:
                        try:
                            on_result(result)
                        except Exception:
                            pass
                    continue

            track.status = TrackStatus.DONE
            track.error = ""
            results.append(result)
        return results
