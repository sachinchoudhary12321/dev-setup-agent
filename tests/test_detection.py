"""Unit tests for system software detection."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.command_runner import CommandResult
from app.core.detection import scan_system


def test_scan_system_smoke() -> None:
    """Real read-only scan should return valid counts and system metadata."""
    scan = scan_system()
    assert scan.scan_id.startswith("scan_")
    assert scan.disk_free_gb >= 0.0
    assert scan.installed_count + scan.missing_count == len(scan.items)
    keys = {i.key for i in scan.items}
    assert {"python", "jdk", "cpp", "vscode", "winget"}.issubset(keys)


def test_scan_system_with_mocked_tools(monkeypatch) -> None:
    """Mocked detection should accurately parse versions and VS Code extensions."""
    fake_paths = {
        "winget": "C:/Windows/winget.exe",
        "python": "C:/Python312/python.exe",
        "java": "C:/Program Files/Eclipse Adoptium/jdk-21/bin/java.exe",
        "javac": "C:/Program Files/Eclipse Adoptium/jdk-21/bin/javac.exe",
        "g++": "C:/msys64/ucrt64/bin/g++.exe",
        "clang++": None,
        "cl": None,
        "code": "C:/Program Files/Microsoft VS Code/bin/code.cmd",
        "git": "C:/Program Files/Git/cmd/git.exe",
    }

    def fake_resolve(name: str, extra_candidates=None):
        return fake_paths.get(name)

    def fake_run(cmd, **kwargs):
        exe = cmd[0].lower()
        args = " ".join(cmd[1:]).lower()
        if "winget" in exe:
            return CommandResult(cmd, 0, "v1.8.1911", "", 10)
        if "python" in exe and "--version" in args:
            return CommandResult(cmd, 0, "Python 3.12.4", "", 10)
        if "python" in exe and "pip" in args:
            return CommandResult(cmd, 0, "pip 24.1", "", 10)
        if "javac" in exe:
            return CommandResult(cmd, 0, "javac 21.0.3", "", 10)
        if "g++" in exe:
            return CommandResult(cmd, 0, "g++.exe (Rev1) 14.1.0", "", 10)
        if "code" in exe and "--version" in args:
            return CommandResult(cmd, 0, "1.95.0", "", 10)
        if "code" in exe and "--list-extensions" in args:
            return CommandResult(cmd, 0, "ms-python.python\nms-vscode.cpptools\n", "", 10)
        if "git" in exe:
            return CommandResult(cmd, 0, "git version 2.46.0", "", 10)
        return CommandResult(cmd, 1, "", "not found", 10)

    monkeypatch.setattr("app.core.detection.resolve_executable", fake_resolve)
    monkeypatch.setattr("app.core.detection.run_safe_command", fake_run)

    scan = scan_system()
    assert scan.winget_available is True
    assert scan.vscode_cli_available is True
    assert "gcc" in scan.cpp_compilers_detected
    assert "ms-python.python" in scan.vscode_extensions

    by_key = {item.key: item for item in scan.items}
    assert by_key["python"].installed is True
    assert by_key["python"].version == "3.12.4"
    assert by_key["jdk"].installed is True
    assert by_key["vscode_ext_python"].installed is True
    assert by_key["vscode_ext_java"].installed is False
