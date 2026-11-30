"""Тесты LLM, обложек, ID3-тегов и генерации имён файлов."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from core.downloader import DownloadResult
from core.metadata import (
    MetadataEnricher,
    OllamaStatus,
    TitleParser,
    build_filename,
    clean_title,
    detect_ollama,
    process_cover,
    read_cover_bytes,
    read_id3_tags,
    sanitize_filename,
    write_id3_tags,
)
from core.models import AppConfig, FilenameBlock, FilenameBlockKind, TrackItem


class FakeLLMClient:
    def __init__(self, content: str = "") -> None:
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **_: SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(content=content)
                        )
                    ]
                )
            )
        )


class FakeYTMusic:
    def search(self, query: str, filter: str, limit: int):
        return [
            {
                "album": {"name": "Album X"},
                "year": 1982,
                "genre": "Pop",
                "thumbnails": [
                    {"url": "https://googleusercontent.com/thumb=s0"}
                ],
            }
        ]


class FakeSession:
    def __init__(self, content: bytes, status: int = 200) -> None:
        self.content = content
        self.status = status

    def get(self, url: str, timeout: float):
        return SimpleNamespace(
            status_code=self.status,
            content=self.content,
            raise_for_status=lambda: None,
        )


def image_bytes(width: int, height: int) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), "blue").save(buffer, format="JPEG")
    return buffer.getvalue()


def test_clean_title_removes_junk() -> None:
    result = clean_title("Bobby Caldwell - What You Won't Do for Love [HQ] (Official Video)")
    assert result == "Bobby Caldwell - What You Won't Do for Love"


def test_title_parser_fallback(sample_track: TrackItem) -> None:
    parser = TitleParser(use_llm=False)
    artist, title = parser.parse_title(sample_track.raw_title, sample_track.channel)
    assert artist == "Bobby Caldwell"
    assert title == "What You Won't Do for Love"


def test_title_parser_uses_llm_when_available() -> None:
    client = FakeLLMClient('{"artist": "A", "title": "Song [Lyrics]"}')
    parser = TitleParser(llm_client=client, model="llama3", use_llm=True)
    assert parser.parse_title("garbage", "channel") == ("A", "Song")


def test_title_parser_falls_back_on_bad_llm_json() -> None:
    client = FakeLLMClient("not json")
    parser = TitleParser(llm_client=client, use_llm=True)
    assert parser.last_error == ""
    assert parser.parse_title("Artist - Title", "Channel") == ("Artist", "Title")
    assert parser.last_error


def test_detect_ollama_success_and_failure() -> None:
    success = FakeSession(b"")
    success.get = lambda url, timeout: SimpleNamespace(  # type: ignore[assignment]
        status_code=200,
        json=lambda: {"models": [{"name": "llama3"}, {"name": "gemma"}]},
    )
    status = detect_ollama("http://localhost:11434/v1", session=success)  # type: ignore[arg-type]
    assert status == OllamaStatus(True, ["llama3", "gemma"])

    class BrokenSession:
        def get(self, url: str, timeout: float):
            raise ConnectionError("offline")

    status = detect_ollama(session=BrokenSession())  # type: ignore[arg-type]
    assert not status.available
    assert "offline" in status.error


def test_process_cover_center_crops_to_square() -> None:
    cover = process_cover(
        "https://example.com/cover.jpg", session=FakeSession(image_bytes(200, 100))  # type: ignore[arg-type]
    )
    assert cover is not None
    with Image.open(BytesIO(cover)) as image:
        assert image.size == (100, 100)
        assert image.format == "JPEG"


def test_enricher_uses_official_metadata_and_ytmusic(sample_track: TrackItem) -> None:
    enricher = MetadataEnricher(
        ytmusic_client=FakeYTMusic(),  # type: ignore[arg-type]
        session=FakeSession(image_bytes(80, 80)),  # type: ignore[arg-type]
    )
    meta = enricher.extract(
        {
            "artist": "Official Artist",
            "track": "Official Title",
            "thumbnail": "https://googleusercontent.com/preview=s0",
        },
        sample_track,
    )
    assert meta.artist == "Official Artist"
    assert meta.title == "Official Title"
    assert meta.album == "Album X"
    assert meta.year == 1982
    assert meta.genre == "Pop"
    assert meta.cover_bytes is not None


def test_build_filename_template_and_sanitizer(sample_track: TrackItem) -> None:
    meta = SimpleNamespace(
        artist="AC/DC: Band", title="Song? Name", album="Album", year=1980, genre="Rock"
    )
    template = [
        FilenameBlock(FilenameBlockKind.INDEX),
        FilenameBlock(FilenameBlockKind.TEXT, "_"),
        FilenameBlock(FilenameBlockKind.TITLE),
        FilenameBlock(FilenameBlockKind.TEXT, "_"),
        FilenameBlock(FilenameBlockKind.YEAR),
    ]
    name = build_filename(
        track=sample_track,
        meta=meta,  # type: ignore[arg-type]
        index=7,
        template=template,
        separator=" - ",
        extension="mp3",
    )
    assert name == "07_Song Name_1980.mp3"
    assert sanitize_filename('a<b>c:"d/e\\f|g?h*i') == "abcdefghi"


def test_write_and_read_id3(silent_mp3: Path) -> None:
    cover = process_cover(
        "https://example.com/cover.jpg", session=FakeSession(image_bytes(60, 60))  # type: ignore[arg-type]
    )
    write_id3_tags(
        silent_mp3,
        artist="Artist",
        title="Title",
        album="Album",
        cover_bytes=cover,
        year=1999,
        genre="Pop",
    )
    tags = read_id3_tags(silent_mp3)
    assert tags["artist"] == "Artist"
    assert tags["title"] == "Title"
    assert tags["album"] == "Album"
    assert tags["year"] == 1999
    assert tags["genre"] == "Pop"
    assert tags["duration_sec"] > 0
    assert cover
    assert read_cover_bytes(silent_mp3) == cover


def test_finalize_renames_and_tags(
    tmp_path: Path, silent_mp3: Path, sample_track: TrackItem
) -> None:
    config = AppConfig(output_dir=tmp_path / "out")
    enricher = MetadataEnricher(
        ytmusic_client=FakeYTMusic(),  # type: ignore[arg-type]
        session=FakeSession(b""),  # type: ignore[arg-type]
    )
    result = DownloadResult(
        track=sample_track,
        path=silent_mp3,
        info={
            "artist": "Bobby Caldwell",
            "track": "What You Won't Do for Love",
            "album": "Album X",
        },
    )

    track = enricher.finalize(result, config.output_dir, config)
    target = tmp_path / "out" / "03 - Bobby Caldwell - What You Won't Do for Love.mp3"
    assert target.exists()
    assert track.file_path == target
    assert track.file_size_bytes > 0
    assert read_id3_tags(target)["artist"] == "Bobby Caldwell"
