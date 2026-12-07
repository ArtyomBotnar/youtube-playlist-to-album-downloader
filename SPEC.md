# Спецификация проекта (актуальная)

Этот документ описывает **текущее состояние** проекта после завершения этапов из roadmap (GUI, выбор треков, шаблон имени, организация/тома, панель файлов). Исторические идеи и backlog вынесены в [`TODO.md`](TODO.md).

## 1. Назначение

**YouTube Playlist to Album Downloader** — десктопное приложение (PySide6) для:
- получения списка треков плейлиста YouTube;
- выбора треков перед скачиванием;
- скачивания аудио через `yt-dlp` + `FFmpeg`;
- нормализации метаданных/имён файлов;
- раскладки файлов по томам и генерации плейлистов (`.m3u8`, `.cue`);
- управления уже скачанными файлами в GUI.

## 2. Технологический стек

- Python 3.10+
- GUI: `PySide6` (`QtWidgets`, `QThread`, `QMediaPlayer`)
- Загрузка: `yt-dlp`
- Конвертация/аудио: `FFmpeg` (внешняя зависимость)
- Метаданные: `mutagen` (ID3), `Pillow` (обложка), `ytmusicapi` (поиск альбома/обложки)
- LLM (опционально): `openai` SDK к OpenAI-compatible endpoint (обычно Ollama)
- Тесты: `pytest` (GUI-тесты используют собственные Qt-фикстуры в `tests/conftest.py` и запускаются в offscreen-режиме)

## 3. Архитектура (актуальная)

```text
project_root/
├── main.py                  # Точка входа: GUI по умолчанию, --cli для консоли, pre-check yt-dlp
├── cli.py                   # Консольный режим (тот же core)
├── run.bat                  # Windows bootstrap: venv/deps/ffmpeg + запуск
├── config.json              # Локальные настройки пользователя (не обязательно коммитить)
├── config.example.json      # Пример настроек
├── availableFormatsTest.py  # Отладочный скрипт: форматы yt-dlp для видео
├── core/
│   ├── models.py            # Dataclasses/enum: AppConfig, TrackItem, FolderGroup, etc.
│   ├── downloader.py        # YtDlpDownloader: fetch playlist, download track/all, progress/cancel
│   ├── metadata.py          # TitleParser, MetadataEnricher, Ollama detection, ID3/cover/filename
│   ├── organizer.py         # sort/smart shuffle, packing, m3u8/cue, summary
│   ├── file_manager.py      # scan/rename/reorder/swap/delete + безопасные file ops
│   ├── updater.py           # Проверка/обновление yt-dlp
│   └── secure_cookies.py    # Импорт/удаление cookies.txt
├── ui/
│   ├── main_window.py       # Главное окно, orchestration, сигналы/воркеры
│   ├── playlist_dialog.py   # Диалог выбора треков (кэшируется)
│   ├── cookies_dialog.py    # Диалог безопасного импорта cookies
│   └── widgets/
│       ├── name_builder.py  # Конструктор шаблона имени файла
│       ├── track_panel.py   # Панель папок/плиток + общий QMediaPlayer
│       ├── track_card.py    # Плитка трека: плеер/редактирование/drag&drop/swap
│       └── folder_header.py # Заголовок папки/тома и индикатор заполнения
└── tests/                   # pytest suite (offline по умолчанию)
```

### Принципы

- **Core не зависит от Qt.** UI вызывает core и отображает результаты.
- **Длительные операции — в `QThread`-воркерах** (`ui/workers.py`), GUI не блокируется.
- **Состояние UI собирается из `AppConfig` + результатов сканирования/скачивания.**
- **Файловые операции защищены от гонок с плеером** (перед операцией вызывается `stop_playback()`).

## 4. Модель данных (`core/models.py`)

### Enum
- `ExportFormat`: `mp3`, `audiocd`
- `SortMode`: `playlist`, `alphabet`, `smart_shuffle`
- `TrackStatus`: `pending`, `downloading`, `done`, `error`
- `FilenameBlockKind`: `index`, `artist`, `title`, `album`, `year`, `genre`, `bitrate`, `text`

### Dataclasses
- `FilenameBlock(kind, text="")`
- `TrackItem` — метаданные трека, состояние скачивания, путь к файлу, обложка, флаги выбора.
- `FolderGroup` — логическая папка/том (`Disc XX` или корень), лимиты и список `TrackItem`.
- `AppConfig` — настройки приложения (формат, сортировка, split, шаблон имени, Ollama, пути и т.д.).

`AppConfig` сериализуется в JSON (`save/load`, `to_dict/from_dict`).

## 5. Основные пользовательские сценарии

### 5.1. Получение списка треков
1. Пользователь вводит URL плейлиста (или видео из плейлиста).
2. `PlaylistFetchWorker` вызывает `YtDlpDownloader.fetch_playlist(...)` (`extract_flat`).
3. Результат открывается в `PlaylistSelectionDialog`.
4. Ошибка получения показывается и в логе, и в диалоге (с причиной и подсказкой про доступ/cookies).

### 5.2. Скачивание
1. Пользователь подтверждает выбранные треки.
2. `MainWindow` формирует порядок (`organizer.sort_tracks`) и план томов (`plan_discs`).
3. Для Audio CD при превышении 80 минут предлагается выбор: разбить / обрезать до 80 мин / добавить всё.
4. `DownloadWorker` скачивает треки, эмитит прогресс, `track_done/track_failed`, общий `download_finished` или `cancelled`.
5. После завершения/ошибки/отмены папка сканируется заново и UI обновляет плитки.

### 5.3. Управление файлами в панели
- Редактирование имени файла (rename).
- Редактирование artist/title (перезапись тегов и переименование по шаблону).
- Удаление (с подтверждением по настройке).
- `Swap` двух треков (обмен позициями/именами в рамках логики `file_manager`).
- Drag-and-Drop перестановка треков/перемещение между группами (когда шаблон поддерживает индекс).
- При файловых операциях плеер останавливается, чтобы не держать файл занятым.

## 6. Поведение UI (важные детали)

### Главное окно
- Ссылка + кнопки `Список` / `Начать`.
- Настройки формата/разбиения/сортировки/Ollama/M3U/шаблона имени.
- Прогресс текущего трека + кнопка `Остановить`.
- Общий прогресс по количеству треков.
- Сворачиваемый лог.
- Правая панель: скачанные файлы (сканируемая папка).

### Плитка трека (`TrackCard`)
- Показывает обложку (если есть), индекс/длительность, имя файла, исполнителя и название.
- Длинный текст обрезается с `...` (лимиты отображения: имя 80 символов, artist/title по 40).
- В режиме редактирования показывается полный текст; курсор ставится в конец (можно прокрутить к началу).
- Ширина стартового окна подобрана так, чтобы кнопки плитки помещались без горизонтального скролла; при расширении окна плитки расширяются.

### Автообновление списка файлов
- При `WindowActivate` планируется отложенный refresh (`QTimer`, 300 мс).
- Сначала снимается дешёвая сигнатура папки (`directory_signature`), и только при изменении запускается полный `scan_directory`.

## 7. Core-поведение (ключевые правила)

### Downloader (`core/downloader.py`)
- `normalize_playlist_url()` нормализует ссылку (в т.ч. `list=` из URL видео).
- `fetch_playlist()` возвращает `TrackItem`-ы (без скачивания).
- `download_track()` скачивает один трек (MP3/WAV postprocessor в зависимости от формата).
- `download_all()` изолирует ошибки отдельных треков и продолжает очередь.
- Поддерживает `cancel_event` и `progress_callback`.
- Ошибки yt-dlp очищаются (`clean_ytdlp_error`) и для playlist-фейла дополняются подсказкой.

### Metadata (`core/metadata.py`)
- `detect_ollama()` делает быстрый health-check (`/api/tags`, короткий timeout).
- `TitleParser`:
  - сначала детерминированный парсинг (`artist - title`, очистка мусора),
  - при необходимости LLM.
- `MetadataEnricher`:
  - извлекает метаданные из info yt-dlp,
  - может обогатить через ytmusicapi (альбом/обложка),
  - применяет шаблон имени, пишет теги, переименовывает/финализирует файл.

### Organizer (`core/organizer.py`)
- Сортировки: `playlist`, `alphabet`, `smart_shuffle`.
- Разбиение по размеру (`pack_by_size`) и по длительности (`pack_by_duration`, Audio CD).
- Расчёт итогового размера/сводки (`predict_total_mb`, `summary_text`).
- Генерация `m3u8` и `cue`.

### File manager (`core/file_manager.py`)
- Сканирует папку, собирает `FolderGroup`/`TrackItem` из аудиофайлов.
- Переименование по шаблону/вручную, обновление тегов.
- `reorder_group`, `swap_tracks`, `move_track`, `delete_track`.
- Устойчивые операции с файлами (повторы для transient Windows lock ошибок).
- После операций пересобирает плейлисты/обновляет индексы в рамках группы.

### Updater / Cookies
- `core/updater.py` проверяет/обновляет `yt-dlp` (используется при старте GUI и вручную через воркер/логику).
- `core/secure_cookies.py` импортирует cookies в рабочую папку приложения и удаляет исходный файл.

## 8. Конфигурация и файлы

- `config.example.json` — шаблон.
- `config.json` — локальная конфигурация (путь сохраняется/читается из `main.py` / `MainWindow`).
- `CD_Music/` — типичная папка для скачанных файлов (локальная, не обязана коммититься).

## 9. Тестирование (сводка)

- Offline suite: `python -m pytest -q -m "not online"`
- GUI-тесты используют собственные Qt-фикстуры и запускаются в offscreen-режиме (см. `tests/conftest.py`).
- Online-тесты помечены `@pytest.mark.online` и по умолчанию исключены.

Подробности: [`TESTING.md`](TESTING.md).

## 10. Ограничения / допущения

- Проект ориентирован на личное использование и локальную библиотеку.
- Стабильность скачивания зависит от YouTube/`yt-dlp`/наличия cookies.
- Тексты UI в основном на русском (локализация/английский — задача backlog).
- Нет отдельного слоя БД: источником истины для скачанных файлов является файловая система + теги.

## 11. Лицензия

Проект распространяется по **GNU General Public License v3.0 (GPL-3.0-only)** (см. [`LICENSE`](LICENSE)). Разрешены использование, изменение и распространение проекта, в том числе в коммерческих целях, при соблюдении условий GPLv3 (включая предоставление исходного кода производных работ).
