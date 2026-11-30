import os
import json
import requests
from io import BytesIO
from PIL import Image
from ytmusicapi import YTMusic
import yt_dlp
from mutagen.mp3 import MP3
from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC
from openai import OpenAI

# --- НАСТРОЙКИ ---
PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLAWsHMoZ_Bok"
OUTPUT_DIR = "CD_Music"
COOKIE_FILE = "cookies.txt"  # Файл, выгруженный через расширение

# Настройки локальной нейросети (Docker: Ollama / LocalAI / vLLM)
LLM_BASE_URL = "http://localhost:11434/v1"
LLM_MODEL = "llama3"
LLM_API_KEY = "not-needed"

os.makedirs(OUTPUT_DIR, exist_ok=True)
ytmusic = YTMusic()
llm_client = OpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY)


def parse_title_with_llm(raw_title: str, channel: str) -> tuple[str, str]:
    """Определяет исполнителя и название трека через локальную LLM."""
    prompt = f"""
    Извлеки исполнителя (artist) и название песни (title) из заголовка видео YouTube и имени канала.
    Очисти название от мусора вроде (Official Video), [Official Audio], [HQ], 4K Remaster, Lyrics, ft. и т.д.
    Верни ТОЛЬКО валидный JSON формата: {{"artist": "...", "title": "..."}}
    
    Заголовок: "{raw_title}"
    Канал: "{channel}"
    """
    try:
        response = llm_client.chat.completions.create(
            model=LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            response_format={"type": "json_object"}
        )
        data = json.loads(response.choices[0].message.content)
        return data.get("artist", channel), data.get("title", raw_title)
    except Exception as e:
        print(f"  [!] Ошибка LLM ({e}), используем базовое разделение.")
        if " - " in raw_title:
            parts = raw_title.split(" - ", 1)
            return parts[0].strip(), parts[1].strip()
        return channel, raw_title


def process_cover(url: str) -> bytes | None:
    """Скачивает обложку и обрезает её по центру до квадрата (1:1), если она 16:9."""
    if not url:
        return None
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        img = Image.open(BytesIO(resp.content)).convert("RGB")
        width, height = img.size

        if width != height:
            min_side = min(width, height)
            left = (width - min_side) // 2
            top = (height - min_side) // 2
            right = left + min_side
            bottom = top + min_side
            img = img.crop((left, top, right, bottom))

        buf = BytesIO()
        img.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception as e:
        print(f"  [!] Не удалось обработать обложку: {e}")
        return None


def write_id3_tags(filepath: str, artist: str, title: str, album: str, cover_bytes: bytes | None):
    """Записывает ID3v2.3 теги и обложку."""
    audio = MP3(filepath, ID3=ID3)
    try:
        audio.add_tags()
    except Exception:
        pass

    audio.tags.add(TPE1(encoding=3, text=artist))
    audio.tags.add(TIT2(encoding=3, text=title))
    if album:
        audio.tags.add(TALB(encoding=3, text=album))
    if cover_bytes:
        audio.tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,
                desc="Cover",
                data=cover_bytes
            )
        )
    audio.save(v2_version=3)


def sanitize_filename(name: str) -> str:
    """Убирает запрещённые в Windows/ISO9660 символы из имени файла."""
    forbidden = '<>:"/\\|?*'
    for ch in forbidden:
        name = name.replace(ch, "")
    return name.strip()


def get_playlist_entries(playlist_url: str) -> list[dict]:
    """Получает список всех треков из плейлиста через файл куки."""
    ydl_opts = {
        "extract_flat": True,
        "cookiefile": COOKIE_FILE,
        "quiet": True,
        "no_warnings": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(playlist_url, download=False)
        return info.get("entries", [])


def process_playlist_item(index: int, video_url: str, fallback_title: str):
    print(f"[{index:02d}] Обрабатываем: {fallback_title}")
    temp_name = f"temp_{index:02d}"
    out_template = os.path.join(OUTPUT_DIR, f"{temp_name}.%(ext)s")

    ydl_opts = {
        "format": "bestaudio/best",
        "cookiefile": COOKIE_FILE,
        "outtmpl": out_template,
        "quiet": True,
        "no_warnings": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }
        ],
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(video_url, download=True)

    raw_title = info.get("title", fallback_title)
    channel = info.get("uploader", "Unknown Artist")
    
    official_artist = info.get("artist")
    official_track = info.get("track")
    album = info.get("album", "")
    thumb_url = info.get("thumbnail")

    if official_artist and official_track:
        artist = official_artist
        title = official_track
        print(f"  -> Официальные метаданные: {artist} - {title}")
    else:
        artist, title = parse_title_with_llm(raw_title, channel)
        print(f"  -> Распознано LLM: {artist} - {title}")
        
        ytm_search = ytmusic.search(f"{artist} {title}", filter="songs", limit=1)
        if ytm_search:
            item = ytm_search[0]
            if not album and item.get("album"):
                album = item["album"].get("name", "")
            if item.get("thumbnails"):
                ytm_thumb = item["thumbnails"][-1]["url"]
                if "://googleusercontent.com" in ytm_thumb:
                    thumb_url = ytm_thumb.split("=")[0] + "=w800-h800-l90-rj"

    temp_mp3 = os.path.join(OUTPUT_DIR, f"{temp_name}.mp3")
    cover_data = process_cover(thumb_url)
    write_id3_tags(temp_mp3, artist, title, album or "YouTube Playlist", cover_data)

    final_name = sanitize_filename(f"{index:02d} - {artist} - {title}.mp3")
    final_path = os.path.join(OUTPUT_DIR, final_name)

    if os.path.exists(final_path):
        os.remove(final_path)
    os.rename(temp_mp3, final_path)
    print(f"  [OK] Сохранено: {final_name}\n")


if __name__ == "__main__":
    if not os.path.exists(COOKIE_FILE):
        print(f"ОШИБКА: Файл '{COOKIE_FILE}' не найден! Сначала экспортируйте куки из браузера.")
        exit(1)

    print("Читаем плейлист с использованием файла cookies.txt...")
    entries = get_playlist_entries(PLAYLIST_URL)
    print(f"Найдено треков: {len(entries)}\n")

    for idx, entry in enumerate(entries, start=1):
        video_id = entry.get("id")
        video_url = entry.get("url") or f"https://youtube.com{video_id}"
        title = entry.get("title", f"Track {idx}")
        
        try:
            process_playlist_item(idx, video_url, title)
        except Exception as e:
            print(f"  [ОШИБКА] Пропуск трека #{idx} ('{title}'): {e}\n")
