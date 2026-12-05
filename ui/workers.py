"""Фоновые QThread-воркеры: сеть и конвертация не блокируют GUI."""

from __future__ import annotations

import threading
from functools import partial
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QThread, Signal

from core.downloader import (
    DownloadProgress,
    DownloadResult,
    YtDlpDownloader,
)
from core.updater import check_and_update_ytdlp
from core.file_manager import directory_signature, scan_directory, target_path
from core.metadata import MetadataEnricher, detect_ollama
from core.models import AppConfig, ExportFormat, TrackItem
from core.organizer import DiscPlan, generate_cue_files, generate_playlists


class OllamaCheckWorker(QThread):
    ollama_checked = Signal(object)

    def __init__(self, base_url: str, timeout: float = 0.5, parent=None) -> None:
        super().__init__(parent)
        self.base_url = base_url
        self.timeout = timeout

    def run(self) -> None:
        self.ollama_checked.emit(detect_ollama(self.base_url, self.timeout))


class PlaylistFetchWorker(QThread):
    tracks_ready = Signal(list)
    failed = Signal(str)

    def __init__(
        self, url: str, downloader: YtDlpDownloader, parent=None
    ) -> None:
        super().__init__(parent)
        self.url = url
        self.downloader = downloader

    def run(self) -> None:
        try:
            tracks = self.downloader.fetch_playlist(self.url)
        except Exception as exc:
            self.failed.emit(str(exc))
        else:
            self.tracks_ready.emit(tracks)


class FolderScanWorker(QThread):
    folders_ready = Signal(list)
    failed = Signal(str)

    def __init__(self, root: Path | str, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.root = Path(root)
        self.config = config
        self.signature: tuple[tuple[str, int, int], ...] | None = None

    def run(self) -> None:
        try:
            groups = scan_directory(self.root, self.config)
            self.signature = directory_signature(self.root)
            self.folders_ready.emit(groups)
        except Exception as exc:
            self.failed.emit(str(exc))


class FolderSignatureWorker(QThread):
    """Быстрая проверка изменений в папке без чтения тегов."""

    signature_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, root: Path | str, parent=None) -> None:
        super().__init__(parent)
        self.root = Path(root)

    def run(self) -> None:
        try:
            self.signature_ready.emit(directory_signature(self.root))
        except Exception as exc:
            self.failed.emit(str(exc))


class DownloadWorker(QThread):
    progress = Signal(object)
    track_done = Signal(object)
    track_failed = Signal(object, str)
    download_finished = Signal(int, int)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(
        self,
        tracks: Sequence[TrackItem],
        output_dir: Path | str,
        export_format: ExportFormat,
        downloader: YtDlpDownloader,
        enricher: MetadataEnricher,
        config: AppConfig,
        plans: Sequence[DiscPlan] | None = None,
        generate_cue: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.tracks = list(tracks)
        self.output_dir = Path(output_dir)
        self.export_format = export_format
        self.downloader = downloader
        self.enricher = enricher
        self.config = config
        self.plans = (
            [DiscPlan(tracks=list(self.tracks))]
            if plans is None
            else [DiscPlan(p.name, list(p.tracks), p.limit_value, p.used_value) for p in plans]
        )
        self.generate_cue = generate_cue
        self._cancel_event = threading.Event()
        # Показываем в прогрессе финальное имя файла, а не техническое
        # имя временного .webm, которое сообщает yt-dlp.
        extension = "mp3" if self.export_format is ExportFormat.MP3 else "wav"
        self._final_names: dict[str, str] = {
            track.id: target_path(
                track, self._folder_for(plan), self.config, extension=extension
            ).name
            for plan in self.plans
            for track in plan.tracks
        }

    def cancel(self) -> None:
        self._cancel_event.set()

    def _emit_progress(self, progress: DownloadProgress) -> None:
        final_name = self._final_names.get(progress.track_id)
        if final_name:
            progress.message = final_name
        self.progress.emit(progress)

    def _handle_result(self, result: DownloadResult, folder: Path) -> None:
        if result.error or result.path is None or not result.path.exists():
            if result.error:
                self.track_failed.emit(result.track, result.error)
            return
        track = self.enricher.finalize(result, folder, self.config)
        if track.file_path is not None:
            self._final_names[track.id] = track.file_path.name
        try:
            relative = folder.relative_to(self.output_dir)
        except ValueError:
            relative = folder
        track.folder_name = "" if relative == Path(".") else relative.as_posix()
        self.track_done.emit(track)

    def _folder_for(self, plan: DiscPlan) -> Path:
        return self.output_dir / plan.name if plan.name else self.output_dir

    def run(self) -> None:
        old_progress = self.downloader.progress_callback
        old_cancel = self.downloader.cancel_event
        self.downloader.progress_callback = self._emit_progress
        self.downloader.cancel_event = self._cancel_event
        results: list[DownloadResult] = []
        try:
            for plan in self.plans:
                folder = self._folder_for(plan)
                if self.config.generate_m3u:
                    folder.mkdir(parents=True, exist_ok=True)
                on_result = partial(self._handle_result, folder=folder)
                results.extend(
                    self.downloader.download_all(
                        plan.tracks,
                        folder,
                        self.export_format,
                        on_result=on_result,
                    )
                )
                if self._cancel_event.is_set():
                    self.cancelled.emit()
                    return

            if self.config.generate_m3u:
                generate_playlists(self.plans, self.output_dir)
            if self.generate_cue:
                generate_cue_files(self.plans, self.output_dir)

            done = sum(1 for result in results if not result.error)
            self.download_finished.emit(done, len(results))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.downloader.progress_callback = old_progress
            self.downloader.cancel_event = old_cancel
class YtDlpUpdateWorker(QThread):
    update_checked = Signal(object)

    def run(self) -> None:
        self.update_checked.emit(check_and_update_ytdlp())
