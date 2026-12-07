# AGENTS.md

Короткая карта проекта для AI-агентов и контрибьюторов. Цель — быстро понять структуру, где вносить изменения и как безопасно проверять результат.

## Что это за проект

Десктопное PySide6-приложение для скачивания YouTube-плейлистов в локальную библиотеку (MP3/Audio CD WAV), с метаданными, разбиением на тома, плейлистами и GUI-управлением файлами.

Точки входа:
- `main.py` — GUI по умолчанию; `--cli` делегирует в `cli.py`; перед запуском делает pre-check/update `yt-dlp` (можно отключить `--no-ytdlp-update`).
- `cli.py` — консольный режим, использует то же core.
- `run.bat` — Windows bootstrap (venv + deps + FFmpeg + запуск).
- `availableFormatsTest.py` — отладочный скрипт для просмотра форматов yt-dlp.

## Архитектура (важно)

- `core/` — бизнес-логика без Qt.
- `ui/` — Qt-интерфейс и orchestration.
- `ui/workers.py` — фоновые `QThread` воркеры.
- `tests/` — pytest suite (offline по умолчанию; GUI-фикстуры в `tests/conftest.py`).

Правило: не тащить UI-зависимости в `core/`.

## Структура и ответственность модулей

### Core
- `core/models.py` — dataclasses/enums (`AppConfig`, `TrackItem`, `FolderGroup`, `ExportFormat`, `SortMode`, ...), сериализация конфига.
- `core/downloader.py` — `YtDlpDownloader`: нормализация URL, получение плейлиста (`extract_flat`), скачивание трека/очереди, прогресс, cancel, очистка ошибок yt-dlp.
- `core/metadata.py` — `TitleParser`, `MetadataEnricher`, Ollama detection, ytmusicapi enrichment, обложки, ID3, шаблон имени файла.
- `core/organizer.py` — сортировка (`playlist/alphabet/smart_shuffle`), расчёт размеров, packing по MB/длительности, `.m3u8` и `.cue`.
- `core/file_manager.py` — сканирование папки, rename/update tags, reorder/swap/move/delete, пересборка плейлистов, безопасные файловые операции (Windows locks).
- `core/updater.py` — проверка/обновление `yt-dlp`.
- `core/secure_cookies.py` — безопасный импорт cookies (копирование + удаление исходника).

### UI
- `ui/main_window.py` — главное окно: настройки, запуск fetch/download, обработка сигналов воркеров, прогресс/стоп/лог, файловые операции.
- `ui/playlist_dialog.py` — выбор треков (check/uncheck/invert/range selection).
- `ui/cookies_dialog.py` — импорт cookies с предупреждением.
- `ui/widgets/name_builder.py` — конструктор шаблона имени файла.
- `ui/widgets/track_panel.py` — список папок/плиток, общий `QMediaPlayer`.
- `ui/widgets/track_card.py` — плитка трека (play/seek, edit tags/filename, swap/delete, drag&drop).
- `ui/widgets/folder_header.py` — заголовок группы/тома и заполнение.

## Ключевые потоки

### Получение плейлиста
`MainWindow` -> `PlaylistFetchWorker` -> `YtDlpDownloader.fetch_playlist()` -> `PlaylistSelectionDialog`.

### Скачивание
`MainWindow` -> `DownloadWorker` -> `YtDlpDownloader.download_all()` (+ `MetadataEnricher.finalize`) -> сигналы прогресса/готовности -> rescan папки.

### Панель файлов
`FolderScanWorker`/`FolderSignatureWorker` -> `file_manager.scan_directory()` -> `TrackPanel.rebuild()`.

## Конвенции и осторожности

- **Windows/Qt:** перед rename/delete/move останавливать воспроизведение (`TrackPanel.stop_playback()`), иначе файл может быть занят.
- **Длинные операции** выполнять только в воркерах, не в UI-потоке.
- **Сигналы воркеров**: `DownloadWorker` эмитит `cancelled` при отмене; `download_finished` не эмитится при cancel-пути.
- **UI-строки** сейчас в основном на русском; при изменениях обновлять тесты, которые проверяют текст.
- **Конфиг**: `config.json` — локальный пользовательский файл; для примера использовать `config.example.json`.
- **Не коммитить** `cookies.txt`, приватные плейлисты/пути, артефакты скачивания (`CD_Music/`, медиафайлы), временные скрипты.

## Как проверять изменения

Минимум перед коммитом:

```bash
python -m pytest -q -m "not online"
```

Точечно (примеры):

```bash
python -m pytest -q tests/test_track_widgets.py
python -m pytest -q tests/test_ui.py -k stop
python -m pytest -q tests/test_downloader.py
```

Online-тесты (`-m online`) запускать только при наличии сети/окружения и явно включённом `YT_TEST_ONLINE=1`.

## Если меняете...

- **Загрузку/yt-dlp:** смотрите `core/downloader.py`, `ui/workers.py`, `tests/test_downloader.py`, `tests/test_worker_organizer.py`.
- **Метаданные/имена:** `core/metadata.py`, `core/file_manager.py`, `tests/test_metadata.py`, `tests/test_file_manager.py`.
- **GUI-поведение:** `ui/main_window.py` и/или виджеты + соответствующие UI-тесты.
- **Прогресс/стоп:** `ui/main_window.py`, `ui/workers.py`, `core/downloader.py`, `tests/test_ui.py`.

## Полезные документы

- `README.md` — пользовательская документация.
- `SPEC.md` — актуальная спецификация.
- `TESTING.md` — тесты и команды.
- `TODO.md` — backlog.
- `CONTRIBUTING.md` — правила вклада.
- `CODE_OF_CONDUCT.md` — кодекс поведения.
- `SECURITY.md` — политика безопасности.
- `CHANGELOG.md` — история изменений.
- `LICENSE` — GNU General Public License v3.0 (GPL-3.0-only).

## Карта методов/классов (быстрый ориентир)

### `core/models.py`
- `AppConfig.load(path)` / `save(path)` / `to_dict()` / `from_dict()`
- `TrackItem.display_name`
- `FolderGroup.size_bytes` / `duration_sec`

### `core/downloader.py`
- `normalize_playlist_url(url)` — нормализация ссылки плейлиста.
- `clean_ytdlp_error()` / `format_playlist_error()` — человекочитаемые ошибки.
- `YtDlpDownloader.fetch_playlist(url)` — получить `TrackItem` без скачивания.
- `YtDlpDownloader.download_track(track, output_dir, export_format)`
- `YtDlpDownloader.download_all(tracks, output_dir, export_format, on_result=...)`
- `YtDlpDownloader.progress_callback` / `cancel_event` — интеграция с UI.

### `core/metadata.py`
- `detect_ollama(base_url, timeout)` -> `OllamaStatus`.
- `TitleParser.parse_title(raw_title, channel)` — LLM/эвристический разбор.
- `MetadataEnricher.extract(info, track)` / `finalize(result, output_dir, config)`.
- `build_filename()`, `sanitize_filename()`, `write_id3_tags()`, `read_id3_tags()`, `read_cover_bytes()`.

### `core/organizer.py`
- `sort_tracks(tracks, sort_mode)`.
- `predict_total_mb()`, `summary_text()`.
- `plan_discs()` / `pack_by_size()` / `pack_by_duration()`.
- `generate_playlists()` / `generate_cue_files()`.

### `core/file_manager.py`
- `directory_signature(root)` — дешёвая проверка изменений.
- `scan_directory(root, config)` -> `list[FolderGroup]`.
- `rename_track()` / `rename_to_template()` / `update_tags()`.
- `reorder_group()` / `swap_tracks()` / `move_track()` / `delete_track()`.
- `refresh_playlists()`.

### `core/updater.py`
- `check_and_update_ytdlp()` -> `YtDlpUpdateResult`.

### `core/secure_cookies.py`
- `import_cookies(source)` — копирует cookies в рабочую папку, удаляет исходник.
- `forget_cookies(path)`.

### `ui/workers.py`
- `PlaylistFetchWorker` (`tracks_ready`, `failed`)
- `DownloadWorker` (`progress`, `track_done`, `track_failed`, `download_finished`, `cancelled`, `failed`) + `cancel()`
- `FolderScanWorker` / `FolderSignatureWorker`
- `OllamaCheckWorker` / `YtDlpUpdateWorker`

### `ui/main_window.py` (MainWindow)
- Настройка/состояние: `_build_ui()`, `_sync_controls_from_config()`, `_persist_settings()`.
- Плейлист/скачивание: `_start_parse()`, `_start_download()`, `_on_progress()`, `_stop_download()`, `_on_download_cancelled()`.
- Файлы: `_scan_output_dir()`, `_refresh_saved_files()`, `_on_tags_requested()`, `_on_filename_requested()`, `_on_delete_requested()`, `_on_swap_requested()`, `_on_move_requested()`.
- Важное: `_release_files_for_edit()` останавливает плеер перед файловыми операциями.

### UI widgets
- `TrackPanel.rebuild(groups)` / `stop_playback()` / `set_swap_source()`.
- `TrackCard.refresh()`, `set_swap_active()`, edit-режимы для имени/тегов.
- `NameBuilder` — редактирование `filename_template` и `separator`.
- `PlaylistSelectionDialog` — выбор треков и emit `download_requested`.
