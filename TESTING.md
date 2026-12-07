# Тестирование

## Быстрый старт

```bash
python -m pytest -q -m "not online"
```

Это основной набор тестов проекта (offline). Он должен проходить перед коммитом.

## Что используется

- `pytest` — тестовый раннер.
- `tests/conftest.py` — общие фикстуры, включая `qapp` для GUI-тестов.
- `pytest.ini` регистрирует marker `online`.

## Структура тестов

- `tests/test_models.py` — модели/сериализация конфигурации.
- `tests/test_downloader.py` — парсинг/загрузка/ошибки `yt-dlp` (через fake).
- `tests/test_metadata.py` — парсинг названий, теги, обложки, Ollama/LLM-логика.
- `tests/test_file_manager.py` — scan/rename/reorder/swap/delete и файловые операции.
- `tests/test_organizer.py` — сортировки, packing, m3u/cue.
- `tests/test_updater.py` — проверка/обновление `yt-dlp`.
- `tests/test_ui.py` — главное окно, прогресс/статусы, cancel, диалоги выбора треков/cookies, интеграционные UI-сценарии.
- `tests/test_main_window_files.py` — файловые операции из UI.
- `tests/test_track_widgets.py` — `TrackCard`/`TrackPanel`/DnD/отображение.
- `tests/test_name_builder.py` — конструктор шаблона имени.
- `tests/test_worker_organizer.py` — воркер скачивания и раскладка по томам.
- `tests/test_fixes.py` — регрессии на ранее исправленные баги.
- `tests/test_online.py` — online smoke (по умолчанию пропускается).

## Маркеры и режимы

### Offline (по умолчанию)

```bash
python -m pytest -q -m "not online"
```

### Online smoke

```bash
# PowerShell
$env:YT_TEST_ONLINE='1'
$env:YT_TEST_PLAYLIST_URL='https://www.youtube.com/playlist?list=...'
python -m pytest -q -m online
```

`tests/test_online.py` пропускается, если `YT_TEST_ONLINE` не включён.

## GUI-тесты (Qt)

- GUI-тесты запускаются в offscreen-режиме через `tests/conftest.py` (`QT_QPA_PLATFORM=offscreen`), чтобы не открывать реальные окна и стабильно работать в CI/локально.
- Используется фикстура `qapp`, которая создаёт/переиспользует `QApplication`.
- Для модальных окон (`QMessageBox`) применяются monkeypatch-заглушки.

### Запуск только GUI/оконных тестов

```bash
python -m pytest -q tests/test_ui.py tests/test_main_window_files.py tests/test_track_widgets.py tests/test_name_builder.py
```

## Полезные команды

```bash
# Все тесты, подробный вывод по упавшим
python -m pytest -vv -m "not online"

# Один файл
python -m pytest -q tests/test_track_widgets.py

# Один тест
python -m pytest -q tests/test_ui.py -k stop_button
```

## Как писать тесты в этом проекте

- Предпочитайте offline-тесты с fake/stub вместо реальных сетевых вызовов.
- Для `yt-dlp`/YouTube используйте фейки (`fake_ydl_factory`, monkeypatch) — см. существующие тесты.
- Для файловых сценариев используйте `tmp_path`.
- Для GUI не завязывайтесь на тайминги; используйте сигналы/события Qt и `qapp.processEvents()` там, где это необходимо.
- Если меняете пользовательские тексты/сигналы, обновляйте и UI-тесты.
- Новые регрессии фиксируйте отдельным тестом (`test_fixes.py` или тематический файл).

## Перед публикацией изменений

1. `python -m pytest -q -m "not online"` (обязательно)
2. При изменениях в загрузке/метаданных — прогнать релевантные online smoke-тесты вручную (если есть cookies/доступ)
3. Проверить, что README/SPEC не расходятся с поведением UI
