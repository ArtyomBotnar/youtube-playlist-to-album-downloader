"""Метаданные: LLM/Ollama, YouTube Music, обложки, ID3-теги и имена файлов."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol

import requests
from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TRCK
from mutagen.mp3 import MP3
from mutagen.wave import WAVE
from openai import OpenAI
from PIL import Image
from ytmusicapi import YTMusic

from .downloader import DownloadResult
from .models import AppConfig, FilenameBlockKind, TrackItem

MAX_STEM_LENGTH = 180

_JUNK_WORDS = (
    "official", "video", "audio", "lyrics", "lyric", "hq", "hd", "4k", "8k",
    "remaster", "remastered", "live", "visualizer", "teaser", "full album",
    "explicit", "album version", "music video", "clip officiel",
)


class ChatClient(Protocol):
    """Минимальный интерфейс, которому должен соответствовать OpenAI-клиент."""

    chat: Any


@dataclass
class OllamaStatus:
    available: bool
    models: list[str]
    error: str = ""


@dataclass
class TrackMeta:
    artist: str
    title: str
    album: str = ""
    year: int | None = None
    genre: str = ""
    cover_bytes: bytes | None = None


def detect_ollama(
    base_url: str = "http://localhost:11434/v1",
    timeout: float = 0.5,
    session: requests.Session | None = None,
) -> OllamaStatus:
    """Асинхронная проверка Ollama: GET /api/tags с коротким таймаутом."""
    root = base_url.rsplit("/v1", 1)[0].rstrip("/")
    client = session or requests
    try:
        response = client.get(f"{root}/api/tags", timeout=timeout)
        if response.status_code != 200:
            return OllamaStatus(False, [], f"HTTP {response.status_code}")
        payload = response.json()
        models = [
            str(item.get("name") or item.get("model") or "")
            for item in payload.get("models", [])
        ]
        return OllamaStatus(True, [name for name in models if name])
    except Exception as exc:
        return OllamaStatus(False, [], str(exc))


def create_llm_client(base_url: str, api_key: str = "not-needed") -> OpenAI:
    """Создаёт OpenAI-совместимый клиент (Ollama / LocalAI / vLLM)."""
    return OpenAI(base_url=base_url, api_key=api_key)


def _has_junk(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in _JUNK_WORDS)


def clean_title(raw: str) -> str:
    """Убирает мусор в скобках и лишние пробелы, сохраняя значимые части."""
    text = str(raw or "")
    out: list[str] = []
    stack: list[tuple[str, int]] = []

    for char in text:
        if char in "([":
            stack.append((char, len(out)))
            out.append(char)
        elif char in ")]" and stack:
            opening, start = stack.pop()
            if (opening == "[" and char == "]") or (opening == "(" and char == ")"):
                content = "".join(out[start + 1 :])
                if _has_junk(content):
                    del out[start:]
                    continue
            out.append(char)
        else:
            out.append(char)

    text = "".join(out)
    text = re.sub(r"\b(?:Official|Music)\s+Video\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:with\s+)?Lyrics\b", "", text, flags=re.I)
    text = re.sub(r"\b(?:HD|HQ|4K|8K)\b", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" -\u2013\u2014|_")


def split_title(raw: str, channel: str) -> tuple[str, str]:
    """Резервный парсинг без LLM: делим по тире и чистим обе части."""
    cleaned = clean_title(raw)
    for separator in (" - ", " \u2013 ", " \u2014 ", " | ", " -- "):
        if separator in cleaned:
            artist, title = cleaned.split(separator, 1)
            artist = artist.strip() or (channel or "Unknown Artist")
            title = title.strip()
            if title:
                return artist, title
    return (channel.strip() or "Unknown Artist"), cleaned


class TitleParser:
    """Парсинг названия через локальную LLM с надёжным резервным вариантом."""

    def __init__(
        self,
        *,
        llm_client: ChatClient | None = None,
        model: str = "llama3",
        use_llm: bool = True,
    ) -> None:
        self.llm_client = llm_client
        self.model = model
        self.use_llm = use_llm and llm_client is not None
        self.last_error: str = ""

    def parse_title(self, raw_title: str, channel: str) -> tuple[str, str]:
        if self.use_llm and self.llm_client is not None:
            prompt = (
                "Извлеки исполнителя (artist) и название песни (title) из заголовка "
                "видео YouTube и имени канала. Очисти название от мусора вроде "
                "(Official Video), [Official Audio], [HQ], 4K Remaster, Lyrics, ft. "
                "Верни ТОЛЬКО валидный JSON: {\"artist\": \"...\", \"title\": \"...\"}\n"
                f'Заголовок: "{raw_title}"\nКанал: "{channel}"'
            )
            try:
                response = self.llm_client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    response_format={"type": "json_object"},
                )
                data = json.loads(response.choices[0].message.content)
                artist = str(data.get("artist") or "").strip()
                title = clean_title(str(data.get("title") or ""))
                if artist and title:
                    return artist, title
                raise ValueError("LLM вернула пустые поля")
            except Exception as exc:
                self.last_error = str(exc)

        return split_title(raw_title, channel)


def process_cover(
    url: str, session: requests.Session | None = None, timeout: int = 10
) -> bytes | None:
    """Скачивает обложку и обрезает её по центру до квадрата 1:1."""
    if not url:
        return None
    client = session or requests
    try:
        response = client.get(url, timeout=timeout)
        response.raise_for_status()
        image = Image.open(BytesIO(response.content)).convert("RGB")
        width, height = image.size
        if width != height:
            side = min(width, height)
            left = (width - side) // 2
            top = (height - side) // 2
            image = image.crop((left, top, left + side, top + side))
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=92)
        return buffer.getvalue()
    except Exception:
        return None


class MetadataEnricher:
    """Собирает artist/title/album/обложку и записывает их в файл."""

    def __init__(
        self,
        *,
        parser: TitleParser | None = None,
        ytmusic_client: YTMusic | None = None,
        session: requests.Session | None = None,
        use_ytmusic: bool = True,
    ) -> None:
        self.parser = parser or TitleParser()
        self.ytmusic = ytmusic_client
        self.session = session
        self.use_ytmusic = use_ytmusic and ytmusic_client is not None
        self.last_error: str = ""

    def extract(self, info: dict[str, Any], track: TrackItem) -> TrackMeta:
        artist = str(info.get("artist") or "").strip()
        title = str(info.get("track") or "").strip()
        album = str(info.get("album") or "").strip()
        cover_url = str(info.get("thumbnail") or track.cover_url or "")

        if not (artist and title):
            artist, title = self.parser.parse_title(
                track.raw_title or str(info.get("title") or ""),
                track.channel or str(info.get("uploader") or ""),
            )

        meta = TrackMeta(artist=artist, title=title, album=album)
        if self.use_ytmusic and self.ytmusic is not None:
            self._enrich_from_ytmusic(meta, cover_url)
        meta.cover_bytes = process_cover(cover_url, self.session)
        return meta

    def _enrich_from_ytmusic(self, meta: TrackMeta, cover_url: str) -> str:
        try:
            results = self.ytmusic.search(  # type: ignore[union-attr]
                f"{meta.artist} {meta.title}", filter="songs", limit=1
            )
            if not results:
                return cover_url
            item = results[0]
            if not meta.album and item.get("album"):
                meta.album = str(item["album"].get("name") or "")
            if not meta.year and item.get("year"):
                try:
                    meta.year = int(item["year"])
                except (TypeError, ValueError):
                    pass
            if not meta.genre and item.get("genre"):
                meta.genre = str(item["genre"])
            thumbnails = item.get("thumbnails") or []
            if thumbnails:
                candidate = str(thumbnails[-1].get("url") or "")
                if "googleusercontent.com" in candidate:
                    candidate = candidate.split("=")[0] + "=w800-h800-l90-rj"
                if candidate:
                    return candidate
        except Exception as exc:
            self.last_error = str(exc)
        return cover_url

    def finalize(
        self,
        result: DownloadResult,
        output_dir: Path | str,
        config: AppConfig,
        bitrate_kbps: int = 320,
    ) -> TrackItem:
        """Тегирует временный файл, переименовывает его и обновляет модель трека."""
        if result.path is None or not result.path.exists():
            raise FileNotFoundError(f"Файл трека #{result.track.index} не найден")

        track = result.track
        meta = self.extract(result.info, track)
        path = result.path

        if path.suffix.lower() == ".mp3":
            write_id3_tags(
                path,
                artist=meta.artist,
                title=meta.title,
                album=meta.album or "YouTube Playlist",
                cover_bytes=meta.cover_bytes,
                year=meta.year,
                genre=meta.genre,
            )

        final_name = build_filename(
            track=track,
            meta=meta,
            index=track.index,
            template=config.filename_template,
            separator=config.separator,
            extension=path.suffix.lstrip(".").lower(),
            bitrate_kbps=bitrate_kbps if path.suffix.lower() == ".mp3" else None,
        )
        target_dir = Path(output_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / final_name

        if target.exists():
            if not config.overwrite_existing:
                stem, suffix = target.stem, target.suffix
                counter = 2
                while target.exists():
                    target = target_dir / f"{stem} ({counter}){suffix}"
                    counter += 1
            else:
                target.unlink()
        path.replace(target)

        track.artist = meta.artist
        track.title = meta.title
        track.album = meta.album
        track.year = meta.year
        track.genre = meta.genre
        track.cover_bytes = meta.cover_bytes
        track.file_path = target
        track.file_size_bytes = target.stat().st_size
        return track


def sanitize_filename(name: str) -> str:
    """Убирает символы, запрещённые в Windows и ISO9660."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name))
    return re.sub(r"\s+", " ", text).strip().strip(".")


def build_filename(
    *,
    track: TrackItem,
    meta: TrackMeta,
    index: int,
    template: list[Any],
    separator: str,
    extension: str,
    bitrate_kbps: int | None = None,
) -> str:
    """Рендерит имя файла по шаблону конструктора."""
    values: dict[FilenameBlockKind, str] = {
        FilenameBlockKind.INDEX: f"{index:02d}",
        FilenameBlockKind.ARTIST: meta.artist,
        FilenameBlockKind.TITLE: meta.title,
        FilenameBlockKind.ALBUM: meta.album,
        FilenameBlockKind.YEAR: str(meta.year) if meta.year else "",
        FilenameBlockKind.GENRE: meta.genre,
        FilenameBlockKind.BITRATE: (
            f"{bitrate_kbps}kbps" if bitrate_kbps is not None else ""
        ),
    }
    parts: list[tuple[str, bool]] = []
    for block in template:
        kind = block.kind if hasattr(block, "kind") else FilenameBlockKind(block)
        value = block.text if kind is FilenameBlockKind.TEXT else values.get(kind, "")
        if value and str(value).strip():
            parts.append((str(value).strip(), kind is FilenameBlockKind.TEXT))

    # Текстовые блоки вставляются как есть (служат разделителем/префиксом),
    # обычные блоки соединяются выбранным разделителем.
    stem = ""
    previous_was_text = False
    for value, is_text in parts:
        if not stem:
            stem = value
        elif is_text or previous_was_text:
            stem += value
        else:
            stem += separator + value
        previous_was_text = is_text

    stem = sanitize_filename(stem) or f"{index:02d} - Track"
    if len(stem) > MAX_STEM_LENGTH:
        stem = stem[:MAX_STEM_LENGTH].rstrip()
    ext = sanitize_filename(extension).lower() or "mp3"
    return f"{stem}.{ext}"


def write_id3_tags(
    path: Path | str,
    *,
    artist: str,
    title: str,
    album: str,
    cover_bytes: bytes | None = None,
    year: int | None = None,
    genre: str = "",
    track_number: int | None = None,
) -> None:
    """Записывает теги ID3v2.3 и обложку в MP3."""
    audio = MP3(path, ID3=ID3)
    try:
        audio.add_tags()
    except Exception:
        pass

    assert audio.tags is not None
    audio.tags.add(TPE1(encoding=3, text=artist))
    audio.tags.add(TIT2(encoding=3, text=title))
    if album:
        audio.tags.add(TALB(encoding=3, text=album))
    if year:
        audio.tags.add(TDRC(encoding=3, text=str(year)))
    if genre:
        audio.tags.add(TCON(encoding=3, text=genre))
    if track_number:
        audio.tags.add(TRCK(encoding=3, text=str(track_number)))
    if cover_bytes:
        audio.tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,
                desc="Cover",
                data=cover_bytes,
            )
        )
    audio.save(v2_version=3)


def read_id3_tags(path: Path | str) -> dict[str, Any]:
    """Читает базовые теги и длительность (используется сканером папки)."""
    path = Path(path)
    result: dict[str, Any] = {
        "artist": "",
        "title": path.stem,
        "album": "",
        "year": None,
        "genre": "",
        "track_number": None,
        "duration_sec": 0,
    }
    try:
        if path.suffix.lower() == ".wav":
            audio = WAVE(path)
            info = audio.info
            tags = audio.tags
        else:
            audio = MP3(path, ID3=ID3)
            info = audio.info
            tags = audio.tags
        result["duration_sec"] = int(info.length)
        if tags:
            def text_of(frame_id: str) -> str:
                frame = tags.get(frame_id)
                return str(frame.text[0]) if frame and getattr(frame, "text", None) else ""

            result["artist"] = text_of("TPE1")
            result["title"] = text_of("TIT2") or path.stem
            result["album"] = text_of("TALB")
            result["genre"] = text_of("TCON")
            number_match = re.match(r"\d+", text_of("TRCK"))
            if number_match:
                result["track_number"] = int(number_match.group(0))
            year_match = re.match(r"\d{4}", text_of("TDRC"))
            if year_match:
                result["year"] = int(year_match.group(0))
    except Exception:
        pass
    return result


def read_cover_bytes(path: Path | str) -> bytes | None:
    """Возвращает встроенную в аудиофайл обложку (APIC), если она есть."""
    path = Path(path)
    try:
        if path.suffix.lower() == ".wav":
            tags = WAVE(path).tags
        else:
            tags = MP3(path, ID3=ID3).tags
        if tags is None:
            return None
        for frame in tags.getall("APIC"):
            data = getattr(frame, "data", None)
            if data:
                return bytes(data)
    except Exception:
        return None
    return None
