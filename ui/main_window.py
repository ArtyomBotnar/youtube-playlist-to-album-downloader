"""Главное окно приложения: настройки, отбор треков и фоновое скачивание."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core import file_manager, secure_cookies
from core.downloader import (
    DownloadProgress,
    YtDlpDownloader,
    format_playlist_error,
)
from core.metadata import (
    MetadataEnricher,
    OllamaStatus,
    TitleParser,
    create_llm_client,
)
from core.models import (
    AppConfig,
    ExportFormat,
    FilenameBlockKind,
    FolderGroup,
    SortMode,
    TrackItem,
)
from core.organizer import (
    DiscPlan,
    audio_cd_exceeded,
    pack_by_duration,
    plan_discs,
    sort_tracks,
    summary_text,
    trim_to_duration,
)
from ui.cookies_dialog import CookiesDialog
from ui.playlist_dialog import PlaylistSelectionDialog
from ui.widgets.name_builder import NameBuilder
from ui.widgets.track_card import saved_files_min_width
from ui.widgets.track_panel import TrackPanel
from ui.workers import (
    DownloadWorker,
    FolderScanWorker,
    FolderSignatureWorker,
    OllamaCheckWorker,
    PlaylistFetchWorker,
    YtDlpUpdateWorker,
)

SORT_MODES = [SortMode.PLAYLIST, SortMode.ALPHABET, SortMode.SMART_SHUFFLE]
DISC_PRESETS = [700, 4700, 9400]


class _ElidedLabel(QLabel):
    """Лейбл, который обрезает длинный текст троеточием вместо скролла."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt API
        self._full_text = str(text)
        super().setText(self._elided())
        self.setToolTip(self._full_text if super().text() != self._full_text else "")

    def text(self) -> str:  # noqa: N802 - Qt API
        return self._full_text

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802 - Qt API
        super().resizeEvent(event)
        super().setText(self._elided())
        self.setToolTip(self._full_text if super().text() != self._full_text else "")

    def _elided(self) -> str:
        width = max(self.contentsRect().width(), 0)
        return self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, width
        )


class MainWindow(QMainWindow):
    output_dir_changed = Signal(str)
    track_ready = Signal(object)

    def __init__(
        self,
        config: AppConfig,
        config_path: Path | str = "config.json",
        parent=None,
        *,
        ytdlp_update_result: object | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.config_path = Path(config_path)
        self.cookies_path: Path | None = None
        self._tracks: list[TrackItem] = []
        self._selected_tracks: list[TrackItem] = []
        self._selection_dialog: PlaylistSelectionDialog | None = None
        self._workers: list[object] = []
        self._active_worker: object | None = None
        self._groups: list[FolderGroup] = []
        self._swap_source: str | None = None
        self._ytdlp_update_checked = False
        self._download_total = 0
        self._download_completed = 0
        self._processed_track_ids: set[str] = set()
        self._scan_signature: tuple[tuple[str, int, int], ...] | None = None
        self._scan_worker: object | None = None
        self._signature_worker: object | None = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(300)
        self._refresh_timer.timeout.connect(self._refresh_saved_files)

        self.setWindowTitle("YouTube Playlist to Album Downloader")
        self.resize(1480, 860)
        self.setMinimumSize(1140, 640)
        self._build_ui()
        self._sync_controls_from_config()
        self._connect_signals()
        self._start_ollama_detection()
        self._scan_output_dir()
        if ytdlp_update_result is not None:
            self._ytdlp_update_checked = True
            self._on_ytdlp_update_done(ytdlp_update_result)

    # ---------------------------------------------------------------- UI

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, central)
        self.main_splitter.setChildrenCollapsible(False)

        controls = QWidget()
        self.controls_scroll = QScrollArea()
        self.controls_scroll.setWidgetResizable(True)
        self.controls_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.controls_scroll.setMinimumWidth(600)
        self.controls_scroll.setWidget(controls)
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://youtube.com/playlist?list=...")
        self.list_button = QPushButton("Список")
        self.start_button = QPushButton("Начать")
        url_row.addWidget(self.url_edit)
        url_row.addWidget(self.list_button)
        url_row.addWidget(self.start_button)
        controls_layout.addLayout(url_row)
        self.hint_label = QLabel(
            "Вставьте ссылку на плейлист или на видео из плейлиста. "
            "Убедитесь, что плейлист общедоступен (или подключены cookies)."
        )
        self.hint_label.setWordWrap(True)
        controls_layout.addWidget(self.hint_label)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit()
        self.choose_dir_button = QPushButton("Выбрать...")
        self.cookies_button = QPushButton("Подключить cookies")
        self.cookies_status = QLabel("Не заданы")
        dir_row.addWidget(QLabel("Папка:"))
        dir_row.addWidget(self.dir_edit)
        dir_row.addWidget(self.choose_dir_button)
        dir_row.addWidget(self.cookies_button)
        dir_row.addWidget(self.cookies_status)
        controls_layout.addLayout(dir_row)

        settings = QGroupBox("Настройки экспорта и сортировки")
        form = QFormLayout(settings)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        format_row = QHBoxLayout()
        self.mp3_radio = QRadioButton("MP3 (320 kbps)")
        self.cd_radio = QRadioButton("Audio CD (WAV 44.1 kHz)")
        self.m3u_check = QCheckBox("Генерировать .m3u8")
        format_row.addWidget(self.mp3_radio)
        format_row.addWidget(self.cd_radio)
        format_row.addStretch(1)
        form.addRow("Формат:", format_row)
        form.addRow(self.m3u_check)

        split_row = QHBoxLayout()
        self.split_check = QCheckBox("Разделить по:")
        self.split_combo = QComboBox()
        self.split_combo.addItems(
            ["700 МБ (CD)", "4700 МБ (DVD)", "9400 МБ (DVD-DL)", "Ручной"]
        )
        self.manual_split_spin = QSpinBox()
        self.manual_split_spin.setRange(256, 100000)
        self.manual_split_spin.setSuffix(" МБ")
        self.manual_split_spin.setToolTip("Минимальный размер: 256 МБ")
        split_row.addWidget(self.split_check)
        split_row.addWidget(self.split_combo)
        split_row.addWidget(self.manual_split_spin)
        split_row.addStretch(1)
        form.addRow("Разбивка:", split_row)

        self.sort_combo = QComboBox()
        self.sort_combo.addItems(
            ["Как в плейлисте", "По алфавиту", "Перемешать (Smart Shuffle)"]
        )
        form.addRow("Сортировка:", self.sort_combo)

        ollama_row = QHBoxLayout()
        self.ollama_check = QCheckBox("Использовать локальную LLM (Ollama)")
        self.ollama_model_combo = QComboBox()
        ollama_row.addWidget(self.ollama_check)
        ollama_row.addWidget(self.ollama_model_combo)
        ollama_row.addStretch(1)
        form.addRow("Ollama:", ollama_row)

        self.calculator_label = QLabel(
            "Калькулятор: выберите треки, чтобы увидеть прогноз объёма."
        )
        self.calculator_label.setWordWrap(True)
        form.addRow("Калькулятор:", self.calculator_label)
        controls_layout.addWidget(settings)

        name_group = QGroupBox("Конструктор шаблона имён")
        name_layout = QVBoxLayout(name_group)
        self.name_builder = NameBuilder(
            self.config.filename_template,
            self.config.separator,
            extension=(
                "mp3" if self.config.export_format is ExportFormat.MP3 else "wav"
            ),
        )
        name_layout.addWidget(self.name_builder)
        controls_layout.addWidget(name_group)

        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.stop_button = QPushButton("Остановить")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_download)
        self.status_label = _ElidedLabel("Готов к работе")
        self.status_label.setMinimumWidth(120)
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.stop_button)
        progress_row.addWidget(self.status_label, 1)
        controls_layout.addLayout(progress_row)

        overall_row = QHBoxLayout()
        self.overall_progress_bar = QProgressBar()
        self.overall_progress_bar.setRange(0, 1)
        self.overall_progress_bar.setValue(0)
        self.overall_progress_bar.setTextVisible(False)
        self.overall_label = QLabel("Треки: 0 / 0")
        self.overall_label.setMinimumWidth(90)
        overall_row.addWidget(QLabel("Общий прогресс:"))
        overall_row.addWidget(self.overall_progress_bar, 1)
        overall_row.addWidget(self.overall_label)
        controls_layout.addLayout(overall_row)

        self.log_toggle = QCheckBox("Показать лог выполнения")
        self.log_toggle.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.log_toggle.setChecked(True)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(200)
        log_row = QHBoxLayout()
        log_row.addWidget(self.log_toggle)
        log_row.addStretch(1)
        controls_layout.addLayout(log_row)
        controls_layout.addWidget(self.log_view)
        controls_layout.addStretch(1)

        self.files_group = QGroupBox("Скачанные файлы")
        self.files_group.setToolTip(
            "Перетаскивайте плитки, чтобы изменить порядок или папку"
        )
        self.files_group.setSizePolicy(
            QSizePolicy.Preferred, QSizePolicy.Expanding
        )
        files_width = saved_files_min_width()
        self.files_group.setMinimumWidth(files_width)
        files_layout = QVBoxLayout(self.files_group)
        self.track_panel = TrackPanel(self.config)
        files_layout.addWidget(self.track_panel)

        # Скачанные файлы — справа на всю высоту, настройки — слева.
        self.main_splitter.addWidget(self.controls_scroll)
        self.main_splitter.addWidget(self.files_group)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([720, files_width])
        root.addWidget(self.main_splitter, 1)

    def _sync_controls_from_config(self) -> None:
        self.url_edit.setText(self.config.playlist_url)
        self.dir_edit.setText(str(self.config.output_dir))
        self.mp3_radio.setChecked(self.config.export_format is ExportFormat.MP3)
        self.cd_radio.setChecked(self.config.export_format is ExportFormat.AUDIOCD)
        self.m3u_check.setChecked(self.config.generate_m3u)
        self.split_check.setChecked(self.config.split_enabled)

        if self.config.split_limit_mb in DISC_PRESETS:
            self.split_combo.setCurrentIndex(
                DISC_PRESETS.index(self.config.split_limit_mb)
            )
            self.manual_split_spin.setValue(700)
        else:
            self.split_combo.setCurrentIndex(len(DISC_PRESETS))
            self.manual_split_spin.setValue(self.config.split_limit_mb)
        self._update_format_controls()

        index = SORT_MODES.index(self.config.sort_mode)
        self.sort_combo.setCurrentIndex(index)
        self.ollama_check.setChecked(self.config.use_ollama)
        self.ollama_model_combo.addItem(self.config.ollama_model or "llama3")

    def _connect_signals(self) -> None:
        self.url_edit.textChanged.connect(self._on_url_changed)
        self.start_button.clicked.connect(self._start_parse)
        self.list_button.clicked.connect(self._open_selection_dialog)
        self.choose_dir_button.clicked.connect(self._choose_dir)
        self.dir_edit.editingFinished.connect(self._persist_settings)
        self.cookies_button.clicked.connect(self._open_cookies_dialog)

        self.mp3_radio.toggled.connect(self._persist_settings)
        self.cd_radio.toggled.connect(self._persist_settings)
        self.m3u_check.toggled.connect(self._persist_settings)
        self.split_check.toggled.connect(self._persist_settings)
        self.split_combo.currentIndexChanged.connect(self._persist_settings)
        self.manual_split_spin.valueChanged.connect(self._persist_settings)
        self.sort_combo.currentIndexChanged.connect(self._persist_settings)
        self.ollama_check.toggled.connect(self._persist_settings)
        self.ollama_model_combo.currentTextChanged.connect(self._persist_settings)
        self.log_toggle.toggled.connect(self.log_view.setVisible)
        self.name_builder.template_changed.connect(self._on_template_changed)
        self.name_builder.separator_changed.connect(self._on_separator_changed)
        self.track_panel.swap_requested.connect(self._on_swap_requested)
        self.track_panel.delete_requested.connect(self._on_delete_requested)
        self.track_panel.tags_requested.connect(self._on_tags_requested)
        self.track_panel.filename_requested.connect(self._on_filename_requested)
        self.track_panel.move_requested.connect(self._on_move_requested)

    # ------------------------------------------------------------ settings

    def _persist_settings(self, *_args) -> None:
        self.config.playlist_url = self.url_edit.text().strip()
        self.config.output_dir = Path(self.dir_edit.text().strip() or "CD_Music")
        self.config.export_format = (
            ExportFormat.MP3 if self.mp3_radio.isChecked() else ExportFormat.AUDIOCD
        )
        self.config.generate_m3u = self.m3u_check.isChecked()
        self.config.split_enabled = self.split_check.isChecked()
        self.config.split_limit_mb = (
            self.manual_split_spin.value()
            if self.split_combo.currentIndex() == len(DISC_PRESETS)
            else DISC_PRESETS[self.split_combo.currentIndex()]
        )
        self.config.sort_mode = SORT_MODES[self.sort_combo.currentIndex()]
        self.config.use_ollama = (
            self.ollama_check.isEnabled() and self.ollama_check.isChecked()
        )
        if self.ollama_model_combo.currentText():
            self.config.ollama_model = self.ollama_model_combo.currentText()
        self.name_builder.set_extension(
            "mp3" if self.config.export_format is ExportFormat.MP3 else "wav"
        )
        self._update_format_controls()
        self._update_calculator()
        try:
            self.config.save(self.config_path)
        except OSError as exc:
            self._log(f"Не удалось сохранить настройки: {exc}")

    def _update_format_controls(self) -> None:
        """Audio CD фиксирует лимит в 80 минут и отключает выбор МБ."""
        is_cd = self.config.export_format is ExportFormat.AUDIOCD
        self.split_check.setEnabled(not is_cd)
        self.split_combo.setEnabled(not is_cd and self.split_check.isChecked())
        self.manual_split_spin.setEnabled(
            not is_cd
            and self.split_check.isChecked()
            and self.split_combo.currentIndex() == len(DISC_PRESETS)
        )

    def _update_calculator(self) -> None:
        tracks = self._selected_tracks
        if not tracks:
            self.calculator_label.setText(
                "Калькулятор: выберите треки, чтобы увидеть прогноз объёма."
            )
            return
        self.calculator_label.setText(summary_text(tracks, self.config))

    def _on_selection_changed(self, tracks: list[TrackItem]) -> None:
        self._selected_tracks = list(tracks)
        self._update_calculator()

    def _on_template_changed(self, template: list) -> None:
        self.config.filename_template = list(template)
        try:
            self.config.save(self.config_path)
        except OSError as exc:
            self._log(f"Не удалось сохранить шаблон имён: {exc}")

    def _on_separator_changed(self, separator: str) -> None:
        self.config.separator = separator
        try:
            self.config.save(self.config_path)
        except OSError as exc:
            self._log(f"Не удалось сохранить разделитель: {exc}")

    def _on_url_changed(self) -> None:
        # Кэш диалога живёт до ввода нового URL.
        if self._selection_dialog is not None:
            self._selection_dialog.close()
            self._selection_dialog.deleteLater()
            self._selection_dialog = None
        self._tracks = []
        self._selected_tracks = []
        self._update_calculator()

    def _choose_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка сохранения")
        if not path:
            return
        self.dir_edit.setText(path)
        self._persist_settings()
        self.output_dir_changed.emit(path)
        self._scan_output_dir()

    def _open_cookies_dialog(self) -> None:
        dialog = CookiesDialog(self.cookies_path, self)
        dialog.cookies_selected.connect(self._set_cookies)
        dialog.cookies_cleared.connect(self._clear_cookies)
        dialog.exec()

    def _set_cookies(self, path: str) -> None:
        previous = self.cookies_path
        self.cookies_path = Path(path)
        if previous is not None and previous != self.cookies_path:
            secure_cookies.forget_cookies(previous)
        self.cookies_status.setText("Активны: cookies импортированы")
        self._log(
            "Cookies импортированы. Исходный файл удалён с компьютера, "
            "временная копия будет удалена при выходе."
        )

    def _clear_cookies(self) -> None:
        secure_cookies.forget_cookies(self.cookies_path)
        self.cookies_path = None
        self.cookies_status.setText("Не заданы")
        self._log("Cookies отключены, временная копия удалена")

    # ------------------------------------------------------------- yt-dlp

    def _start_ytdlp_update_check(self) -> None:
        if self._ytdlp_update_checked:
            return
        self._ytdlp_update_checked = True
        self._log("Проверка обновлений yt-dlp...")
        worker = YtDlpUpdateWorker()
        worker.update_checked.connect(self._on_ytdlp_update_done)
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.append(worker)
        worker.start()

    def _on_ytdlp_update_done(self, result: object) -> None:
        status = str(getattr(result, "status", ""))
        installed = str(getattr(result, "installed", "") or "unknown")
        latest = str(getattr(result, "latest", "") or "")
        message = str(getattr(result, "message", "") or "")
        if status == "updated":
            text = f"yt-dlp обновлён: {installed}"
            if latest and latest != installed:
                text = f"yt-dlp обновлён: {installed} (актуальная {latest})"
            self._log(text)
        elif status == "up_to_date":
            self._log(f"yt-dlp актуален: {installed}")
        elif status == "skipped":
            self._log(f"Проверка yt-dlp пропущена: {message or installed}")
        else:
            details = f": {message}" if message else ""
            self._log(f"Не удалось обновить yt-dlp{details}")

    # -------------------------------------------------------------- Ollama

    def _start_ollama_detection(self) -> None:
        worker = OllamaCheckWorker(self.config.ollama_base_url)
        worker.ollama_checked.connect(self._on_ollama_status)
        self._workers.append(worker)
        worker.start()

    def _on_ollama_status(self, status: OllamaStatus) -> None:
        if status.available:
            self.ollama_check.setEnabled(True)
            with QSignalBlocker(self.ollama_check):
                self.ollama_check.setChecked(self.config.use_ollama)
            models = status.models or [self.config.ollama_model or "llama3"]
            with QSignalBlocker(self.ollama_model_combo):
                self.ollama_model_combo.clear()
                self.ollama_model_combo.addItems(models)
                if self.config.ollama_model in models:
                    self.ollama_model_combo.setCurrentText(self.config.ollama_model)
            # Выбор модели доступен независимо от того, включена ли локальная LLM:
            # пользователь может заранее выбрать модель, а затем включить чекбокс.
            self.ollama_model_combo.setEnabled(True)
            self._log(f"Ollama доступна. Модели: {', '.join(models)}")
        else:
            with QSignalBlocker(self.ollama_check):
                self.ollama_check.setChecked(False)
            self.ollama_check.setEnabled(False)
            self.ollama_model_combo.setEnabled(False)
            self.config.use_ollama = False
            self.config.save(self.config_path)
            self._log(f"Ollama недоступна: {status.error or 'нет ответа'}")

    # ------------------------------------------------------------- pipeline

    def _make_downloader(self) -> YtDlpDownloader:
        return YtDlpDownloader(
            cookiefile=self.cookies_path,
            ffmpeg_path=self.config.ffmpeg_path or None,
        )

    def _make_enricher(self) -> MetadataEnricher:
        use_llm = (
            self.config.use_ollama
            and self.ollama_check.isEnabled()
            and self.ollama_check.isChecked()
        )
        client = None
        if use_llm:
            client = create_llm_client(
                self.config.ollama_base_url, self.config.llm_api_key
            )
        parser = TitleParser(
            llm_client=client, model=self.config.ollama_model, use_llm=use_llm
        )
        try:
            from ytmusicapi import YTMusic

            ytmusic = YTMusic()
        except Exception:
            ytmusic = None
        return MetadataEnricher(parser=parser, ytmusic_client=ytmusic)

    def _set_busy(self, busy: bool, message: str) -> None:
        self.start_button.setEnabled(not busy)
        self.list_button.setEnabled(not busy)
        self.stop_button.setEnabled(False)
        self.status_label.setText(message)
        if not busy:
            self.progress_bar.setRange(0, 100)

    def _start_parse(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Ошибка", "Вставьте ссылку на плейлист.")
            return
        self._persist_settings()
        self._set_busy(True, "Получаем список треков...")
        worker = PlaylistFetchWorker(url, self._make_downloader())
        worker.tracks_ready.connect(self._on_tracks_ready)
        worker.failed.connect(self._on_playlist_failed)
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.append(worker)
        self._active_worker = worker
        worker.start()

    def _open_selection_dialog(self) -> None:
        if self._selection_dialog is not None and self._tracks:
            self._selection_dialog.show()
            self._selection_dialog.raise_()
            self._selection_dialog.activateWindow()
            return
        self._start_parse()

    def _on_tracks_ready(self, tracks: list[TrackItem]) -> None:
        self._tracks = tracks
        dialog = self._selection_dialog
        if dialog is None:
            dialog = PlaylistSelectionDialog(tracks, self)
            dialog.download_requested.connect(self._start_download)
            dialog.selection_changed.connect(self._on_selection_changed)
            self._selection_dialog = dialog
        else:
            dialog.set_tracks(tracks)
        self._on_selection_changed(dialog.selected_tracks())
        self._set_busy(False, f"Найдено треков: {len(tracks)}")
        self._log(f"Получен список: {len(tracks)} треков")
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_playlist_failed(self, message: str) -> None:
        """Показывает причину сбоя в окне списка треков и в логе."""
        text = format_playlist_error(message)
        self._tracks = []
        self._on_selection_changed([])
        self._set_busy(False, "Список треков не получен")
        self._log(f"Не удалось получить список треков: {text}")
        dialog = self._selection_dialog
        if dialog is None:
            dialog = PlaylistSelectionDialog([], self)
            dialog.download_requested.connect(self._start_download)
            dialog.selection_changed.connect(self._on_selection_changed)
            self._selection_dialog = dialog
        dialog.set_error(text)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _audio_cd_plans(
        self, tracks: list[TrackItem]
    ) -> tuple[list[DiscPlan], bool] | None:
        """Разрешает превышение 80 минут через диалог с тремя вариантами."""
        exceeded, discs = audio_cd_exceeded(tracks)
        if not exceeded:
            plans = plan_discs(tracks, self.config)
            return plans, True

        box = QMessageBox(self)
        box.setWindowTitle("Audio CD: превышен лимит 80 минут")
        box.setText(
            "Плейлист превышает допустимый объём Audio CD (80 мин). "
            f"Для записи всего плейлиста понадобится {discs} дисков. "
            "Создать альбомы для оставшихся дисков?"
        )
        albums = box.addButton("Создать альбомы", QMessageBox.AcceptRole)
        first_disc = box.addButton(
            "Добавить в альбом первые 80 минут", QMessageBox.ActionRole
        )
        add_all = box.addButton("Добавить все", QMessageBox.ActionRole)
        box.addButton("Отмена", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()

        if clicked is albums:
            self.config.split_enabled = True
            return pack_by_duration(tracks), True
        if clicked is first_disc:
            self.config.split_enabled = False
            return [DiscPlan(tracks=trim_to_duration(tracks))], True
        if clicked is add_all:
            self.config.split_enabled = False
            return [DiscPlan(tracks=list(tracks))], True
        return None

    def _start_download(self, tracks: list[TrackItem]) -> None:
        if not tracks:
            return
        self._persist_settings()
        ordered = sort_tracks(tracks, self.config.sort_mode)

        if self.config.export_format is ExportFormat.AUDIOCD:
            choice = self._audio_cd_plans(ordered)
            if choice is None:
                return
            plans, generate_cue = choice
        else:
            plans = plan_discs(ordered, self.config)
            generate_cue = False

        try:
            self.config.save(self.config_path)
        except OSError as exc:
            self._log(f"Не удалось сохранить настройки: {exc}")

        worker = DownloadWorker(
            tracks=ordered,
            output_dir=self.config.output_dir,
            export_format=self.config.export_format,
            downloader=self._make_downloader(),
            enricher=self._make_enricher(),
            config=self.config,
            plans=plans,
            generate_cue=generate_cue,
        )
        worker.progress.connect(self._on_progress)
        worker.track_done.connect(self._on_track_done)
        worker.track_failed.connect(self._on_track_download_failed)
        worker.download_finished.connect(self._on_download_finished)
        worker.cancelled.connect(self._on_download_cancelled)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.append(worker)
        self._active_worker = worker
        self._download_total = len(ordered)
        self._download_completed = 0
        self._processed_track_ids = set()
        self.overall_progress_bar.setRange(0, max(self._download_total, 1))
        self.overall_progress_bar.setValue(0)
        self.overall_label.setText(f"Треки: 0 / {self._download_total}")
        self._set_busy(True, f"Скачиваем треков: {len(ordered)}")
        self.stop_button.setEnabled(True)
        worker.start()

    def _on_progress(self, progress: DownloadProgress) -> None:
        if progress.percent is not None:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(progress.percent))
        else:
            self.progress_bar.setRange(0, 0)
        self.status_label.setText(f"[{progress.index:02d}] {progress.message}")

    def _on_track_done(self, track: TrackItem) -> None:
        self._mark_download_progress(track.id)
        self._log(f"Сохранено: {track.display_name}")
        self.track_ready.emit(track)

    def _on_track_download_failed(self, track: TrackItem, message: str) -> None:
        self._mark_download_progress(track.id)
        text = str(message or "").strip() or "неизвестная ошибка"
        self.status_label.setText(f"Ошибка: {track.display_name}")
        self._log(f"Не удалось скачать {track.display_name}: {text}")
        if "Requested format is not available" in text:
            self._log(
                "Подсказка: YouTube мог изменить форматы. Обновите yt-dlp. "
                "Для собранного приложения пересоберите его; для запуска из исходников "
                "используйте актуальный yt-dlp или перезапустите приложение."
            )

    def _mark_download_progress(self, track_id: str) -> None:
        """Учитывает трек в общем прогрессе ровно один раз."""
        if not track_id or track_id in self._processed_track_ids:
            return
        self._processed_track_ids.add(track_id)
        self._download_completed += 1
        total = max(self._download_total, self._download_completed)
        self.overall_progress_bar.setRange(0, total)
        self.overall_progress_bar.setValue(self._download_completed)
        self.overall_label.setText(f"Треки: {self._download_completed} / {total}")

    def _stop_download(self) -> None:
        worker = self._active_worker
        if worker is None or not hasattr(worker, "cancel"):
            return
        self.stop_button.setEnabled(False)
        self.status_label.setText("Останавливаем скачивание...")
        self._log("Запрошена остановка скачивания.")
        worker.cancel()  # type: ignore[attr-defined]

    def _on_download_cancelled(self) -> None:
        self._set_busy(False, "Скачивание остановлено")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._log(
            "Скачивание остановлено: "
            f"{self._download_completed} из {self._download_total} треков"
        )
        self._scan_output_dir()

    def _on_download_finished(self, done: int, total: int) -> None:
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        processed = max(self._download_completed, done)
        self.overall_progress_bar.setRange(0, max(self._download_total, processed, 1))
        self.overall_progress_bar.setValue(processed)
        self.overall_label.setText(f"Треки: {processed} / {self._download_total}")
        self._set_busy(False, f"Готово: {done} / {total}")
        self._log(f"Завершено: {done} из {total} треков")
        self._scan_output_dir()

    def _on_worker_failed(self, message: str) -> None:
        self._set_busy(False, "Ошибка")
        self._log(f"Ошибка: {message}")
        QMessageBox.warning(self, "Ошибка", message)
        # Даже при ошибке часть треков могла быть уже сохранена — обновляем плитки.
        self._scan_output_dir()

    def _worker_finished(self, worker: object) -> None:
        if self._active_worker is worker:
            self._active_worker = None
        if worker in self._workers:
            self._workers.remove(worker)
        worker.deleteLater()  # type: ignore[attr-defined]

    # ------------------------------------------------------- saved files UI

    def _scan_output_dir(self) -> None:
        worker = FolderScanWorker(self.config.output_dir, self.config)
        worker.folders_ready.connect(
            lambda groups, w=worker: self._on_folders_ready(
                groups, getattr(w, "signature", None)
            )
        )
        worker.failed.connect(self._on_scan_failed)
        worker.finished.connect(lambda: self._scan_worker_finished(worker))
        self._workers.append(worker)
        self._scan_worker = worker
        worker.start()

    def _scan_worker_finished(self, worker: object) -> None:
        if self._scan_worker is worker:
            self._scan_worker = None
        self._worker_finished(worker)

    def _refresh_saved_files(self) -> None:
        """Проверяет папку на изменения, не читая теги без необходимости."""
        if self._scan_worker is not None and getattr(
            self._scan_worker, "isRunning", lambda: False
        )():
            return
        if self._signature_worker is not None and getattr(
            self._signature_worker, "isRunning", lambda: False
        )():
            return
        if self._active_worker is not None and getattr(
            self._active_worker, "isRunning", lambda: False
        )():
            return

        worker = FolderSignatureWorker(self.config.output_dir)
        worker.signature_ready.connect(self._on_signature_ready)
        worker.failed.connect(self._on_signature_failed)
        worker.finished.connect(lambda: self._signature_worker_finished(worker))
        self._workers.append(worker)
        self._signature_worker = worker
        worker.start()

    def _on_signature_ready(self, signature: tuple[tuple[str, int, int], ...]) -> None:
        if signature == self._scan_signature:
            return
        self._scan_output_dir()

    def _on_signature_failed(self, message: str) -> None:
        self._log(f"Не удалось проверить изменения в папке: {message}")

    def _signature_worker_finished(self, worker: object) -> None:
        if self._signature_worker is worker:
            self._signature_worker = None
        self._worker_finished(worker)

    def _on_folders_ready(
        self,
        groups: list[FolderGroup],
        signature: tuple[tuple[str, int, int], ...] | None = None,
    ) -> None:
        self._groups = groups
        self._swap_source = None
        self.track_panel.rebuild(groups)
        self._scan_signature = (
            signature
            if signature is not None
            else file_manager.directory_signature(self.config.output_dir)
        )
        self._log(f"Сканирование папки: {sum(len(g.tracks) for g in groups)} файлов")

    def _on_scan_failed(self, message: str) -> None:
        self._log(f"Не удалось просканировать папку: {message}")

    def _after_file_change(self) -> None:
        generate_cue = self.config.export_format is ExportFormat.AUDIOCD
        for group in self._groups:
            group.overflow = file_manager.is_group_over_limit(group, self.config)
            header = self.track_panel.headers.get(group.name)
            if header is not None:
                header.set_overflow(group.overflow)
        try:
            file_manager.refresh_playlists(
                self._groups,
                self.config.output_dir,
                self.config,
                generate_cue=generate_cue,
            )
        except Exception as exc:  # обновление плейлиста не должно блокировать рескан
            self._log(f"Не удалось обновить плейлисты: {exc}")
        self._scan_output_dir()

    def _release_files_for_edit(self, action: str) -> None:
        """Останавливает мини-плеер, чтобы Windows отпустил файлы перед изменением."""
        source = self.track_panel.player.source()
        if not source.isEmpty():
            self.track_panel.stop_playback()
            self._log(f"Воспроизведение остановлено перед {action}: файлы освобождены.")

    def _on_tags_requested(self, track: TrackItem, artist: str, title: str) -> None:
        self._release_files_for_edit("изменением тегов")
        try:
            file_manager.update_tags(track, artist, title, self.config)
        except (OSError, FileNotFoundError) as exc:
            self._log(f"Не удалось записать теги: {exc}")
            return
        self._log(f"Теги обновлены: {track.display_name}")
        self._after_file_change()

    def _on_filename_requested(self, track: TrackItem, name: str) -> None:
        self._release_files_for_edit("переименованием")
        try:
            file_manager.rename_track(track, name, self.config)
        except (OSError, FileNotFoundError) as exc:
            self._log(f"Не удалось переименовать файл: {exc}")
            return
        self._log(f"Файл переименован: {name}")
        self._after_file_change()

    def _confirm_delete(self, track: TrackItem) -> bool:
        if not self.config.ask_before_delete:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Удалить трек")
        box.setText("Сохранённый файл будет удалён с диска и из плейлиста")
        checkbox = QCheckBox("Больше не спрашивать")
        box.setCheckBox(checkbox)
        remove = box.addButton("Удалить", QMessageBox.DestructiveRole)
        box.addButton("Отмена", QMessageBox.RejectRole)
        box.exec()
        if checkbox.isChecked():
            self.config.ask_before_delete = False
            try:
                self.config.save(self.config_path)
            except OSError as exc:
                self._log(f"Не удалось сохранить настройку: {exc}")
        return box.clickedButton() is remove

    def _on_delete_requested(self, track: TrackItem) -> None:
        if not self._confirm_delete(track):
            return
        self._release_files_for_edit("удалением")
        try:
            file_manager.delete_track(track, self._groups, self.config)
        except OSError as exc:
            message = f"Не удалось удалить файл: {exc}"
            self.status_label.setText(message)
            self._log(message)
            return
        self._log(f"Удалён: {track.display_name}")
        self._after_file_change()

    def _can_reorder_tracks(self) -> bool:
        template = self.config.filename_template
        if not template or template[0].kind is not FilenameBlockKind.INDEX:
            self.status_label.setText(
                "Перемещение/Swap отключены: добавьте номер первым блоком в шаблоне имён"
            )
            self._log(
                "Перемещение/Swap заблокированы: блок «Номер» должен быть первым в шаблоне имён"
            )
            return False
        return True

    def _on_swap_requested(self, track: TrackItem) -> None:
        if not self._can_reorder_tracks():
            self._swap_source = None
            self.track_panel.set_swap_source(None)
            return
        if self._swap_source is None:
            self._swap_source = track.id
            self.track_panel.set_swap_source(track.id)
            self.status_label.setText("Выберите второй трек для Swap")
            return
        if self._swap_source == track.id:
            self._swap_source = None
            self.track_panel.set_swap_source(None)
            return
        first = self.track_panel.find_track(self._swap_source)
        self._swap_source = None
        self.track_panel.set_swap_source(None)
        if first is None:
            return
        if self._confirm_overflow_for_swap(first, track):
            return
        self._release_files_for_edit("swap")
        try:
            file_manager.swap_tracks(first, track, self.config, self._groups)
        except (OSError, ValueError) as exc:
            self._log(f"Не удалось поменять треки местами: {exc}")
            return
        self._log(f"Swap: {first.display_name} ↔ {track.display_name}")
        self._after_file_change()

    def _confirm_overflow_for_swap(self, first: TrackItem, second: TrackItem) -> bool:
        """Возвращает True, если пользователь отменил перенос."""
        first_group = self.track_panel.group_of(first)
        second_group = self.track_panel.group_of(second)
        if first_group is None or second_group is None or first_group is second_group:
            return False
        overflow = file_manager.is_group_over_limit(
            first_group, self.config, extra=second, excluding=first
        ) or file_manager.is_group_over_limit(
            second_group, self.config, extra=first, excluding=second
        )
        return overflow and not self._confirm_overflow()

    def _confirm_overflow(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("Объём файлов превышает допустимый")
        box.setText(
            "После переноса суммарный размер/длительность папки превысит "
            "лимит носителя. Что сделать?"
        )
        box.addButton("Отменить перенос", QMessageBox.RejectRole)
        ignore = box.addButton("Игнорировать", QMessageBox.AcceptRole)
        box.exec()
        return box.clickedButton() is ignore

    def _on_move_requested(self, source_id: str, target: str, before: bool) -> None:
        if not self._can_reorder_tracks():
            return
        source = self.track_panel.find_track(source_id)
        if source is None:
            return
        if target.startswith("group:"):
            name = target.split(":", 1)[1]
            target_group = next(
                (group for group in self._groups if group.name == name), None
            )
            target_track = None
        else:
            target_track = self.track_panel.find_track(target)
            target_group = (
                self.track_panel.group_of(target_track) if target_track else None
            )
        if target_group is None:
            return

        source_group = self.track_panel.group_of(source)
        must_confirm = source_group is not target_group and file_manager.is_group_over_limit(
            target_group, self.config, extra=source
        )
        if must_confirm and not self._confirm_overflow():
            return
        self._release_files_for_edit("переносом")
        try:
            file_manager.move_track(
                source,
                target_group,
                self.config,
                self._groups,
                before=target_track if before else None,
            )
        except OSError as exc:
            self._log(f"Не удалось перенести файл: {exc}")
            return
        self._log(f"Перенесено в {target_group.name or 'корневую папку'}")
        self._after_file_change()

    # ---------------------------------------------------------------- misc

    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {message}")

    def changeEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        """При возврате фокуса проверяем, не изменилась ли папка с файлами."""
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
        ):
            self._refresh_timer.start()

    def closeEvent(self, event) -> None:  # noqa: ANN001 - Qt-сигнал
        self._refresh_timer.stop()
        for worker in list(self._workers):
            if hasattr(worker, "cancel"):
                worker.cancel()  # type: ignore[attr-defined]
            if hasattr(worker, "isRunning") and worker.isRunning():  # type: ignore[attr-defined]
                worker.wait(3000)  # type: ignore[attr-defined]
        secure_cookies.forget_cookies(self.cookies_path)
        self.cookies_path = None
        super().closeEvent(event)
