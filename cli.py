"""Консольный режим ядра (совместимость с Этапом 1 и онлайн-проверки)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from core.downloader import DownloadProgress, YtDlpDownloader
from core.metadata import (
    MetadataEnricher,
    TitleParser,
    create_llm_client,
    detect_ollama,
)
from core.models import AppConfig, ExportFormat

CONFIG_PATH = Path("config.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="YouTube Playlist to Album Downloader (консольный режим)"
    )
    parser.add_argument("--url", help="ссылка на плейлист YouTube")
    parser.add_argument("--output-dir", help="папка сохранения")
    parser.add_argument("--cookies", help="путь к cookies.txt в формате Netscape")
    parser.add_argument(
        "--format",
        choices=[item.value for item in ExportFormat],
        help="формат экспорта (по умолчанию из config.json)",
    )
    parser.add_argument("--limit", type=int, help="скачать только первые N треков")
    parser.add_argument(
        "--dry-run", action="store_true", help="только показать список треков"
    )
    parser.add_argument("--no-ollama", action="store_true", help="не использовать LLM")
    parser.add_argument(
        "--save-config", action="store_true", help="сохранить текущие настройки"
    )
    return parser


def build_enricher(config: AppConfig) -> MetadataEnricher:
    status = detect_ollama(config.ollama_base_url)
    use_llm = config.use_ollama and status.available
    client = None
    if use_llm:
        if not config.ollama_model and status.models:
            config.ollama_model = status.models[0]
        client = create_llm_client(config.ollama_base_url, config.llm_api_key)
    parser = TitleParser(
        llm_client=client, model=config.ollama_model, use_llm=use_llm
    )
    try:
        from ytmusicapi import YTMusic

        ytmusic = YTMusic()
    except Exception:
        ytmusic = None
    return MetadataEnricher(parser=parser, ytmusic_client=ytmusic)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = AppConfig.load(CONFIG_PATH)

    if args.url:
        config.playlist_url = args.url
    if args.output_dir:
        config.output_dir = Path(args.output_dir)
    if args.format:
        config.export_format = ExportFormat(args.format)
    if args.no_ollama:
        config.use_ollama = False
    if args.save_config:
        config.save(CONFIG_PATH)
        print(f"Настройки сохранены: {CONFIG_PATH}")

    if not config.playlist_url:
        print("Укажите ссылку: python main.py --cli --url https://youtube.com/playlist?list=...")
        return 2

    def on_progress(progress: DownloadProgress) -> None:
        if progress.status == "finished":
            print(f"  [{progress.index:02d}] скачано: {progress.message}")

    downloader = YtDlpDownloader(
        cookiefile=args.cookies,
        ffmpeg_path=config.ffmpeg_path or None,
        progress_callback=on_progress,
    )

    print("Получаем список треков...")
    tracks = downloader.fetch_playlist(config.playlist_url)
    print(f"Найдено: {len(tracks)}\n")
    for track in tracks:
        flag = "v" if track.is_available else " "
        print(
            f"  [{flag}] {track.index:02d}. {track.raw_title} "
            f"({track.duration_sec // 60:02d}:{track.duration_sec % 60:02d})"
        )

    if args.dry_run:
        return 0

    selected = [track for track in tracks if track.is_available and track.is_selected]
    if args.limit is not None:
        selected = selected[: args.limit]
    if not selected:
        print("Нет треков для скачивания.")
        return 0

    enricher = build_enricher(config)

    def on_result(result) -> None:  # noqa: ANN001 - обратный вызов консольного режима
        if result.path and result.path.exists():
            enricher.finalize(result, config.output_dir, config)

    print(f"\nСкачиваем {len(selected)} треков в {config.output_dir} ...")
    results = downloader.download_all(
        selected, config.output_dir, config.export_format, on_result=on_result
    )
    errors = [result for result in results if result.error]
    print(f"\nГотово: {len(results) - len(errors)} / {len(results)}")
    for result in errors:
        print(f"  [ОШИБКА] #{result.track.index}: {result.error}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
