"""Тесты конструктора шаблона имён и его интеграции с главным окном."""

from __future__ import annotations

from pathlib import Path

import pytest

from PySide6.QtCore import QMimeData, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QDropEvent  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from core.metadata import OllamaStatus  # noqa: E402
from core.models import AppConfig, FilenameBlock, FilenameBlockKind  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.widgets.name_builder import DRAG_MIME, NameBuilder  # noqa: E402


def default_template() -> list[FilenameBlock]:
    return [
        FilenameBlock(kind)
        for kind in (
            FilenameBlockKind.INDEX,
            FilenameBlockKind.ARTIST,
            FilenameBlockKind.TITLE,
        )
    ]


def test_default_preview_and_index_warning(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    builder = NameBuilder(default_template(), " - ")
    assert (
        builder.preview_label.text()
        == "01 - Bobby Caldwell - What You Won't Do for Love.mp3"
    )
    assert builder.warning_label.isHidden()

    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)
    builder._remove_block(0)
    assert not builder.warning_label.isHidden()
    assert builder.preview_label.text().startswith("Bobby Caldwell")


def test_guardrails(qapp, monkeypatch: pytest.MonkeyPatch) -> None:
    single = NameBuilder([FilenameBlock(FilenameBlockKind.TITLE)], " - ")
    assert not single.cards[0].delete_button.isEnabled()
    single._remove_block(0)
    assert len(single.blocks) == 1

    builder = NameBuilder(
        [FilenameBlock(FilenameBlockKind.INDEX), FilenameBlock(FilenameBlockKind.TITLE)],
        " - ",
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.No
    )
    builder._remove_block(1)
    assert len(builder.blocks) == 2

    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes
    )
    builder._remove_block(1)
    assert [block.kind for block in builder.blocks] == [FilenameBlockKind.INDEX]

    index_builder = NameBuilder(
        [FilenameBlock(FilenameBlockKind.INDEX), FilenameBlock(FilenameBlockKind.TITLE)],
        " - ",
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.No
    )
    index_builder._remove_block(0)
    assert len(index_builder.blocks) == 2

    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes
    )
    index_builder._remove_block(0)
    assert [block.kind for block in index_builder.blocks] == [FilenameBlockKind.TITLE]


def test_move_buttons_and_add_block(qapp) -> None:
    builder = NameBuilder(default_template(), " - ")
    changes: list[list[FilenameBlock]] = []
    builder.template_changed.connect(lambda template: changes.append(template))

    assert not builder.cards[0].left_button.isEnabled()
    builder.cards[0].right_button.click()
    assert [block.kind for block in builder.blocks] == [
        FilenameBlockKind.ARTIST,
        FilenameBlockKind.INDEX,
        FilenameBlockKind.TITLE,
    ]
    assert changes

    builder._add_block(FilenameBlockKind.ALBUM)
    assert len(builder.blocks) == 4
    assert [block.kind for block in builder.blocks][-1] is FilenameBlockKind.ALBUM

    builder._add_block(FilenameBlockKind.INDEX)
    builder._add_block(FilenameBlockKind.ARTIST)
    builder._add_block(FilenameBlockKind.TITLE)
    assert [b.kind for b in builder.blocks[-3:]] == [
        FilenameBlockKind.INDEX,
        FilenameBlockKind.ARTIST,
        FilenameBlockKind.TITLE,
    ]


def test_separator_and_extension_preview(qapp) -> None:
    builder = NameBuilder(default_template(), " - ")
    builder.separator_combo.setCurrentText("_")
    assert builder.preview_label.text().startswith("01_Bobby Caldwell_")

    builder.set_extension("wav")
    assert builder.preview_label.text().endswith(".wav")


def test_drop_event_moves_block(qapp) -> None:
    builder = NameBuilder(default_template(), " - ")
    mime = QMimeData()
    mime.setData(DRAG_MIME, b"0")
    event = QDropEvent(
        QPointF(1, 1),
        Qt.DropAction.MoveAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    builder.dropEvent(event)
    assert [block.kind for block in builder.blocks] == [
        FilenameBlockKind.ARTIST,
        FilenameBlockKind.TITLE,
        FilenameBlockKind.INDEX,
    ]


def test_main_window_persists_name_template(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "ui.workers.detect_ollama", lambda *args, **kwargs: OllamaStatus(False, [])
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes
    )
    config_path = tmp_path / "config.json"
    window = MainWindow(AppConfig(), config_path=config_path)
    try:
        window.name_builder._remove_block(0)
        saved = AppConfig.load(config_path)
        assert [block.kind for block in saved.filename_template] == [
            FilenameBlockKind.ARTIST,
            FilenameBlockKind.TITLE,
        ]
        window.cd_radio.setChecked(True)
        assert window.name_builder.preview_label.text().endswith(".wav")
    finally:
        window.close()
