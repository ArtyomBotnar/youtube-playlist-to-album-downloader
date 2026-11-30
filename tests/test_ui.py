"""Офлайн-проверки GUI: отбор треков и сохранение настроек (Qt offscreen)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QSizePolicy  # noqa: E402

from core.metadata import OllamaStatus  # noqa: E402
from core.models import AppConfig, ExportFormat, TrackItem  # noqa: E402
from ui.cookies_dialog import CookiesDialog  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.playlist_dialog import PlaylistSelectionDialog  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def make_tracks() -> list[TrackItem]:
    return [
        TrackItem(id="1", index=1, raw_title="Artist One - Song One", duration_sec=180),
        TrackItem(id="2", index=2, raw_title="Artist Two - Song Two", duration_sec=240),
        TrackItem(
            id="3",
            index=3,
            raw_title="Удалённое видео",
            duration_sec=0,
            is_available=False,
            is_selected=False,
        ),
    ]


def test_selection_dialog_checks_and_invert(qapp) -> None:
    tracks = make_tracks()
    dialog = PlaylistSelectionDialog(tracks)
    items = [dialog.list_widget.item(row) for row in range(3)]

    assert items[0].checkState() == Qt.Checked
    assert items[1].checkState() == Qt.Checked
    assert items[2].checkState() == Qt.Unchecked
    assert not (items[2].flags() & Qt.ItemIsEnabled)
    assert "Выбрано: 2 из 2" in dialog.summary_label.text()

    items[0].setSelected(True)
    dialog.uncheck_button.click()
    assert items[0].checkState() == Qt.Unchecked
    assert items[1].checkState() == Qt.Checked

    dialog.invert_button.click()
    assert items[0].checkState() == Qt.Checked
    assert items[1].checkState() == Qt.Unchecked
    assert items[2].checkState() == Qt.Unchecked
    assert "Выбрано: 1 из 2" in dialog.summary_label.text()

    received: list[list[TrackItem]] = []
    dialog.download_requested.connect(lambda selected: received.append(selected))
    dialog.download_button.click()
    assert len(received) == 1
    assert received[0] == [tracks[0]]
    assert tracks[0].is_selected and not tracks[1].is_selected


def test_check_button_applies_to_highlighted_rows(qapp) -> None:
    dialog = PlaylistSelectionDialog(make_tracks())
    items = [dialog.list_widget.item(row) for row in range(2)]
    dialog.uncheck_button.click()  # выделения нет — состояние не меняется
    assert items[0].checkState() == Qt.Checked

    for item in items:
        item.setSelected(True)
    dialog.uncheck_button.click()
    dialog.check_button.click()
    assert all(item.checkState() == Qt.Checked for item in items)


def test_cookies_dialog_contains_security_warning(qapp) -> None:
    dialog = CookiesDialog()
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    assert any("авторизационную сессию" in text for text in labels)
    assert any("токен сессии" in text for text in labels)


def test_main_window_persists_settings(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    config_path = tmp_path / "config.json"
    config = AppConfig(
        output_dir=tmp_path / "music",
        playlist_url="https://youtube.com/playlist?list=test",
    )
    window = MainWindow(config, config_path=config_path)
    try:
        window._on_ollama_status(OllamaStatus(False, []))
        assert window.dir_edit.text() == str(tmp_path / "music")
        assert not window.ollama_check.isEnabled()
        assert not window.ollama_check.isChecked()
        assert window.log_toggle.sizePolicy().horizontalPolicy() == QSizePolicy.Fixed

        window.cd_radio.setChecked(True)
        window.m3u_check.setChecked(False)
        saved = AppConfig.load(config_path)
        assert saved.export_format is ExportFormat.AUDIOCD
        assert not saved.generate_m3u
        assert not saved.use_ollama
    finally:
        window.close()
