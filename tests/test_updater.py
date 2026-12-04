"""Тесты автообновления yt-dlp."""

from __future__ import annotations

from types import SimpleNamespace

from core import updater


def test_check_and_update_skips_frozen(monkeypatch) -> None:
    monkeypatch.setattr(updater.sys, "frozen", True, raising=False)
    monkeypatch.setattr(updater, "get_installed_version", lambda: "1.0.0")
    result = updater.check_and_update_ytdlp()
    assert result.status == "skipped"
    assert result.installed == "1.0.0"


def test_check_and_update_up_to_date(monkeypatch) -> None:
    monkeypatch.setattr(updater.sys, "frozen", False, raising=False)
    monkeypatch.setattr(updater, "get_installed_version", lambda: "2026.1.1")
    monkeypatch.setattr(updater, "get_latest_version", lambda timeout=5.0: "2026.1.1")
    result = updater.check_and_update_ytdlp()
    assert result.status == "up_to_date"
    assert result.latest == "2026.1.1"


def test_check_and_update_runs_pip_and_reports_new_version(monkeypatch) -> None:
    monkeypatch.setattr(updater.sys, "frozen", False, raising=False)
    monkeypatch.setattr(updater, "get_installed_version", lambda: "2026.1.1")
    monkeypatch.setattr(updater, "get_latest_version", lambda timeout=5.0: "2026.2.2")
    monkeypatch.setattr(updater, "_version_in_subprocess", lambda: "2026.2.2")

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    result = updater.check_and_update_ytdlp()

    assert result.status == "updated"
    assert result.installed == "2026.2.2"
    assert calls and calls[0][:4] == [updater.sys.executable, "-m", "pip", "install"]


def test_check_and_update_reports_failure(monkeypatch) -> None:
    monkeypatch.setattr(updater.sys, "frozen", False, raising=False)
    monkeypatch.setattr(updater, "get_installed_version", lambda: "2026.1.1")
    monkeypatch.setattr(updater, "get_latest_version", lambda timeout=5.0: "2026.2.2")

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)
    result = updater.check_and_update_ytdlp()

    assert result.status == "failed"
    assert "boom" in result.message
