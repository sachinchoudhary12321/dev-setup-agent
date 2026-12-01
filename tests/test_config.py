"""Unit tests for Phase 1 configuration module."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure `backend/` is importable when running pytest from the project root
BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import PROJECT_ROOT, Settings, detect_os


def test_default_settings_load(tmp_path: Path, monkeypatch) -> None:
    """Settings should load cleanly with safe defaults and no exposed secrets."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = Settings(_env_file=None, logs_dir=tmp_path / "logs", database_path=tmp_path / "test.db")
    settings.ensure_runtime_directories()

    assert settings.app_name == "DevSetup AI"
    assert settings.project_root == PROJECT_ROOT
    assert settings.has_groq_api_key is False
    assert (tmp_path / "logs").is_dir()
    assert settings.plan_ttl_minutes == 30


def test_placeholder_api_key_is_ignored(monkeypatch) -> None:
    """Template placeholder GROQ_API_KEY should be treated as unset."""
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")
    settings = Settings(_env_file=None)
    assert settings.has_groq_api_key is False


def test_real_api_key_is_masked_in_summary(monkeypatch) -> None:
    """Configured API key must never appear in safe_summary()."""
    secret = "gsk_test_secret_12345"
    monkeypatch.setenv("GROQ_API_KEY", secret)
    settings = Settings(_env_file=None)

    assert settings.has_groq_api_key is True
    summary = settings.safe_summary()
    assert summary["groq_api_key_configured"] is True
    assert secret not in str(summary)


def test_detect_os_returns_known_platform() -> None:
    """detect_os should return one of the supported normalized OS identifiers."""
    assert detect_os() in {"windows", "linux", "macos", "unknown"}
