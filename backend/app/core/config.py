"""Application configuration and runtime environment settings for DevSetup AI.

Loads settings from environment variables and the project's `.env` file using
Pydantic Settings, while ensuring sensitive values such as API keys are wrapped
in `SecretStr` and never exposed in logs or database records.
"""

from __future__ import annotations

import os
import platform
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the repository root: backend/app/core/config.py -> dev-setup-agent/
BACKEND_ROOT: Path = Path(__file__).resolve().parents[2]
PROJECT_ROOT: Path = Path(__file__).resolve().parents[3]
IS_VERCEL: bool = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))


def _default_catalog_path() -> Path:
    root_catalog = PROJECT_ROOT / "config" / "software_catalog.yaml"
    if root_catalog.exists():
        return root_catalog
    return Path(__file__).resolve().parent / "software_catalog.yaml"


def _default_writable_dir(subpath: str) -> Path:
    if IS_VERCEL:
        return Path("/tmp") / subpath
    return PROJECT_ROOT / subpath


def detect_os() -> Literal["windows", "linux", "macos", "unknown"]:
    """Return a normalized operating system identifier for cross-platform routing."""
    system_name = platform.system().lower()
    if system_name == "windows":
        return "windows"
    if system_name == "linux":
        return "linux"
    if system_name == "darwin":
        return "macos"
    return "unknown"


class Settings(BaseSettings):
    """Centralized, validated configuration for DevSetup AI."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application metadata
    app_name: str = Field(default="DevSetup AI")
    app_version: str = Field(default="0.1.0")
    app_env: Literal["development", "production", "test"] = Field(default="development")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(default="INFO")

    # LLM settings (Groq)
    groq_api_key: SecretStr | None = Field(default=None)
    groq_model: str = Field(default="openai/gpt-oss-120b")

    # Filesystem paths
    project_root: Path = Field(default=PROJECT_ROOT)
    database_path: Path = Field(
        default_factory=lambda: Path("/tmp/devsetup.db") if IS_VERCEL else PROJECT_ROOT / "devsetup.db"
    )
    catalog_path: Path = Field(default_factory=_default_catalog_path)
    logs_dir: Path = Field(default_factory=lambda: _default_writable_dir("logs"))
    default_workspace_dir: Path = Field(
        default_factory=lambda: Path("/tmp/DevSetupProjects") if IS_VERCEL else Path.home() / "DevSetupProjects"
    )

    # Backend server
    backend_host: str = Field(default="127.0.0.1")
    backend_port: int = Field(default=8000, ge=1, le=65535)
    backend_url: str = Field(default="http://127.0.0.1:8000")

    # Security and execution guardrails
    plan_ttl_minutes: int = Field(default=30, ge=1, le=1440)
    command_timeout_seconds: int = Field(default=300, ge=10, le=3600)

    @field_validator("groq_api_key", mode="before")
    @classmethod
    def _treat_placeholder_or_blank_as_none(cls, value: str | SecretStr | None) -> str | SecretStr | None:
        """Ignore blank or template placeholder API keys so status checks stay accurate."""
        if value is None:
            return None
        raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        cleaned = raw.strip()
        if not cleaned or cleaned == "your_groq_api_key_here":
            return None
        return value

    @property
    def target_os(self) -> Literal["windows", "linux", "macos", "unknown"]:
        """Return the normalized host OS."""
        return detect_os()

    @property
    def has_groq_api_key(self) -> bool:
        """Return True if a non-empty Groq API key is configured."""
        return self.groq_api_key is not None

    def ensure_runtime_directories(self) -> None:
        """Create required runtime directories (such as logs) if they do not exist."""
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)

    def safe_summary(self) -> dict[str, str | int | bool]:
        """Return a non-sensitive configuration summary safe for logs and health checks."""
        return {
            "app_name": self.app_name,
            "app_version": self.app_version,
            "app_env": self.app_env,
            "target_os": self.target_os,
            "groq_model": self.groq_model,
            "groq_api_key_configured": self.has_groq_api_key,
            "database_path": str(self.database_path),
            "catalog_path": str(self.catalog_path),
            "plan_ttl_minutes": self.plan_ttl_minutes,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings instance and ensure runtime directories exist."""
    settings = Settings()
    settings.ensure_runtime_directories()
    return settings


if __name__ == "__main__":
    current = get_settings()
    print("DevSetup AI Configuration Summary:")
    for key, val in current.safe_summary().items():
        print(f"  {key}: {val}")
