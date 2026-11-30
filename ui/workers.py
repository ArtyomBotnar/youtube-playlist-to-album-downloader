"""Фоновые QThread-воркеры: сеть и конвертация не блокируют GUI."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QThread, Signal

from core.downloader import (
    DownloadProgress,
    DownloadResult,
    YtDlpDownloader,
)
from core.metadata import MetadataEnricher, detect_ollama
from core.models import AppConfig, ExportFormat, TrackItem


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


class DownloadWorker(QThread):
    progress = Signal(object)
    track_done = Signal(object)
    download_finished = Signal(int, int)
    failed = Signal(str)

    def __init__(
        self,
        tracks: Sequence[TrackItem],
        output_dir: Path | str,
        export_format: ExportFormat,
        downloader: YtDlpDownloader,
        enricher: MetadataEnricher,
        config: AppConfig,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.tracks = list(tracks)
        self.output_dir = Path(output_dir)
        self.export_format = export_format
        self.downloader = downloader
        self.enricher = enricher
        self.config = config
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def _emit_progress(self, progress: DownloadProgress) -> None:
        self.progress.emit(progress)

    def _handle_result(self, result: DownloadResult) -> None:
        if result.path is None or not result.path.exists():
            return
        track = self.enricher.finalize(
            result, self.output_dir, self.config
        )
        self.track_done.emit(track)

    def run(self) -> None:
        old_progress = self.downloader.progress_callback
        old_cancel = self.downloader.cancel_event
        self.downloader.progress_callback = self._emit_progress
        self.downloader.cancel_event = self._cancel_event
        try:
            results = self.downloader.download_all(
                self.tracks,
                self.output_dir,
                self.export_format,
                on_result=self._handle_result,
            )
            if self._cancel_event.is_set():
                return
            done = sum(1 for result in results if not result.error)
            self.download_finished.emit(done, len(results))
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.downloader.progress_callback = old_progress
            self.downloader.cancel_event = old_cancel
