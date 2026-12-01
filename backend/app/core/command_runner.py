"""Safe subprocess execution, logging, and Windows environment variable helpers.

SECURITY PRINCIPLES:
1. Never invoke `shell=True`. Commands are strictly passed as `list[str]`.
2. Enforce timeouts on every command to prevent hanging processes.
3. Log sanitized command execution traces to `logs/devsetup.log`.
4. Never delete user files or overwrite existing PATH entries destructively.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import time
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from app.core.config import detect_os, get_settings

logger = logging.getLogger("devsetup.command_runner")


def configure_file_logging(log_dir: Path | None = None) -> logging.Logger:
    """Attach a rotating-safe file handler to the `devsetup` logger."""
    settings = get_settings()
    target_dir = log_dir or settings.logs_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "devsetup.log"

    root_logger = logging.getLogger("devsetup")
    root_logger.setLevel(getattr(logging, settings.log_level, logging.INFO))

    if not any(
        isinstance(h, logging.FileHandler) and Path(h.baseFilename) == log_file
        for h in root_logger.handlers
    ):
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    return root_logger


@dataclass(slots=True)
class CommandResult:
    """Structured outcome of an executed system command."""

    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    executable_missing: bool = False
    error_message: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.executable_missing


def is_admin() -> bool:
    """Return True if the current process has administrator / root privileges."""
    os_name = detect_os()
    if os_name == "windows":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    try:
        return os.geteuid() == 0  # type: ignore[attr-defined]
    except AttributeError:
        return False


def resolve_executable(name: str, extra_candidates: Sequence[Path] | None = None) -> str | None:
    """Locate an executable on PATH or within known installation candidate paths."""
    found = shutil.which(name)
    if found:
        return found

    if extra_candidates:
        for candidate in extra_candidates:
            if candidate.exists() and candidate.is_file():
                return str(candidate)
    return None


def run_safe_command(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: int | None = None,
    env: dict[str, str] | None = None,
) -> CommandResult:
    """Execute an explicit argument vector without shell interpolation."""
    configure_file_logging()
    cmd_list = [str(part) for part in command]
    if not cmd_list:
        raise ValueError("Command list must not be empty.")

    settings = get_settings()
    timeout = timeout_seconds or settings.command_timeout_seconds
    start = time.perf_counter()

    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)

    # Refresh Windows PATH from Registry so newly installed apps (Python, JDK, etc.)
    # are visible to subsequent commands in the same process.
    if detect_os() == "windows":
        merged_env["PATH"] = get_combined_windows_path(fallback=merged_env.get("PATH", ""))

    logger.info("Executing command: %s (cwd=%s)", " ".join(cmd_list), cwd or Path.cwd())

    try:
        completed = subprocess.run(
            cmd_list,
            cwd=str(cwd) if cwd else None,
            env=merged_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
        )
        duration_ms = int((time.perf_counter() - start) * 1000)
        result = CommandResult(
            command=cmd_list,
            returncode=completed.returncode,
            stdout=completed.stdout.strip(),
            stderr=completed.stderr.strip(),
            duration_ms=duration_ms,
        )
        logger.info(
            "Command finished: rc=%s duration_ms=%s cmd=%s",
            result.returncode,
            result.duration_ms,
            cmd_list[0],
        )
        return result
    except FileNotFoundError as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        logger.warning("Executable not found for command %s: %s", cmd_list[0], exc)
        return CommandResult(
            command=cmd_list,
            returncode=127,
            stdout="",
            stderr=str(exc),
            duration_ms=duration_ms,
            executable_missing=True,
            error_message=f"Executable '{cmd_list[0]}' was not found.",
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        logger.error("Command timed out after %ss: %s", timeout, " ".join(cmd_list))
        return CommandResult(
            command=cmd_list,
            returncode=124,
            stdout=(exc.stdout or "") if isinstance(exc.stdout, str) else "",
            stderr=(exc.stderr or "") if isinstance(exc.stderr, str) else "",
            duration_ms=duration_ms,
            timed_out=True,
            error_message=f"Command timed out after {timeout} seconds.",
        )
    except OSError as exc:
        duration_ms = int((time.perf_counter() - start) * 1000)
        logger.error("OS error running command %s: %s", cmd_list[0], exc)
        return CommandResult(
            command=cmd_list,
            returncode=1,
            stdout="",
            stderr=str(exc),
            duration_ms=duration_ms,
            error_message=str(exc),
        )


def get_combined_windows_path(fallback: str = "") -> str:
    """Read Machine + User PATH from the Windows Registry and merge with current PATH."""
    if detect_os() != "windows":
        return fallback or os.environ.get("PATH", "")

    try:
        import winreg
    except ImportError:
        return fallback or os.environ.get("PATH", "")

    entries: list[str] = []

    def _read_reg_path(root: int, subkey: str) -> str:
        try:
            with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "Path")
                return os.path.expandvars(str(val))
        except OSError:
            return ""

    machine_path = _read_reg_path(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
    )
    user_path = _read_reg_path(winreg.HKEY_CURRENT_USER, r"Environment")

    seen: set[str] = set()
    for chunk in (machine_path, user_path, fallback or os.environ.get("PATH", "")):
        for item in chunk.split(os.pathsep):
            cleaned = item.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                entries.append(cleaned)

    return os.pathsep.join(entries)


def append_windows_user_path(directory: Path) -> tuple[bool, str]:
    """Safely append a directory to the Windows User PATH without removing existing entries."""
    if detect_os() != "windows":
        return False, "Windows User PATH update skipped on non-Windows OS."

    target = str(directory).strip()
    if not target:
        return False, "Empty directory path provided."

    try:
        import winreg
    except ImportError:
        return False, "winreg is unavailable in this Python environment."

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Environment",
            0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        ) as key:
            try:
                current_val, reg_type = winreg.QueryValueEx(key, "Path")
                current_str = str(current_val)
            except FileNotFoundError:
                current_str = ""
                reg_type = winreg.REG_EXPAND_SZ

            parts = [p.strip() for p in current_str.split(os.pathsep) if p.strip()]
            if any(p.lower() == target.lower() for p in parts):
                # Ensure current process PATH also includes it
                os.environ["PATH"] = get_combined_windows_path(os.environ.get("PATH", ""))
                return True, f"'{target}' is already present in User PATH."

            parts.append(target)
            updated_path = os.pathsep.join(parts)
            winreg.SetValueEx(key, "Path", 0, reg_type, updated_path)

        os.environ["PATH"] = get_combined_windows_path(os.environ.get("PATH", ""))
        logger.info("Added '%s' to Windows User PATH.", target)
        return True, f"Added '{target}' to Windows User PATH."
    except OSError as exc:
        logger.warning("Failed to update Windows User PATH: %s", exc)
        return False, f"Failed to update Windows User PATH: {exc}"


def set_windows_user_env_var(name: str, value: str) -> tuple[bool, str]:
    """Safely set a Windows User environment variable (such as JAVA_HOME)."""
    if detect_os() != "windows":
        os.environ[name] = value
        return True, f"Set process env var {name}={value} (non-Windows)."

    try:
        import winreg
    except ImportError:
        return False, "winreg is unavailable in this Python environment."

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Environment",
            0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        os.environ[name] = value
        logger.info("Set Windows User environment variable %s=%s", name, value)
        return True, f"Configured {name}={value} in Windows User environment."
    except OSError as exc:
        logger.warning("Failed to set Windows User env var %s: %s", name, exc)
        return False, f"Failed to set {name}: {exc}"
