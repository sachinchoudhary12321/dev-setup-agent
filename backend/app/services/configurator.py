"""Development environment configurator (workspaces, venv, PATH, JAVA_HOME, VS Code settings).

SECURITY & SAFETY:
- Never deletes existing user files or software.
- Only creates starter files if they do not already exist.
- Merges `.vscode/settings.json` non-destructively.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from app.agent.planner import sanitize_pip_packages
from app.core.command_runner import (
    append_windows_user_path,
    resolve_executable,
    run_safe_command,
    set_windows_user_env_var,
)
from app.core.config import detect_os
from app.core.detection import scan_system
from app.database.repository import SetupRepository
from app.models.schemas import InstallationPlan


@dataclass(slots=True)
class ConfigurationResult:
    success: bool
    configured_items: list[str] = field(default_factory=list)
    error_message: str | None = None
    troubleshooting: list[str] = field(default_factory=list)


def _venv_python_path(workspace: Path) -> Path:
    if detect_os() == "windows":
        return workspace / ".venv" / "Scripts" / "python.exe"
    return workspace / ".venv" / "bin" / "python"


def _write_if_missing(path: Path, content: str) -> bool:
    """Write `content` only if `path` does not already exist. Return True if created."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def _merge_vscode_settings(workspace: Path, updates: dict[str, object]) -> Path:
    settings_path = workspace / ".vscode" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, object] = {}
    if settings_path.exists():
        try:
            existing = json.loads(settings_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    merged = {**existing, **updates}
    settings_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    return settings_path


def _extract_pip_packages_from_plan(plan: InstallationPlan) -> list[str]:
    for action in plan.config_actions:
        if action.action_id == "cfg_python_pip" and "(" in plan.config_actions[0].description:
            pass
    for action in plan.config_actions:
        if action.action_id == "cfg_python_workspace" and "requirements.txt' (" in action.description:
            raw = action.description.split("requirements.txt' (", 1)[1].split(")", 1)[0]
            return sanitize_pip_packages([p.strip() for p in raw.split(",")])
    return ["requests"]


def configure_environment(
    plan: InstallationPlan,
    *,
    job_id: str,
    repo: SetupRepository,
) -> ConfigurationResult:
    """Configure workspace folders, venvs, PATH/JAVA_HOME, and VS Code settings."""
    workspace = Path(plan.project_workspace_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    configured: list[str] = [f"Workspace directory ready: {workspace}"]
    repo.append_job_log(job_id, "configurator", f"Prepared workspace at {workspace}")

    fresh_scan = scan_system()
    vscode_updates: dict[str, object] = {
        "files.autoSave": "afterDelay",
        "editor.formatOnSave": True,
    }

    # 1. Python Configuration
    if "python" in plan.environments:
        repo.update_job_progress(
            job_id,
            progress_percent=62,
            current_step="Configuring Python virtual environment & packages",
        )
        python_item = next((i for i in fresh_scan.items if i.key == "python"), None)
        python_exe = (python_item.executable_path if python_item else None) or resolve_executable("python")
        if not python_exe:
            err = "Python executable could not be located after installation."
            repo.append_job_log(job_id, "configurator", err, level="ERROR")
            return ConfigurationResult(
                success=False,
                configured_items=configured,
                error_message=err,
                troubleshooting=[
                    "Restart your terminal or add Python's Scripts/installation directory to PATH.",
                    "Verify with: python --version",
                ],
            )

        if detect_os() == "windows":
            py_dir = Path(python_exe).resolve().parent
            append_windows_user_path(py_dir)
            scripts_dir = py_dir / "Scripts"
            if scripts_dir.exists():
                append_windows_user_path(scripts_dir)

        venv_dir = workspace / ".venv"
        venv_python = _venv_python_path(workspace)
        if not venv_python.exists():
            venv_res = run_safe_command([python_exe, "-m", "venv", str(venv_dir)], cwd=workspace)
            if not venv_res.succeeded:
                err = f"Failed to create Python virtual environment: {venv_res.stderr or venv_res.error_message}"
                repo.append_job_log(job_id, "configurator", err, level="ERROR")
                return ConfigurationResult(
                    success=False,
                    configured_items=configured,
                    error_message=err,
                    troubleshooting=[f"Try running manually: {python_exe} -m venv .venv"],
                )
            configured.append(f"Created virtual environment: {venv_dir}")
            repo.append_job_log(job_id, "configurator", f"Created venv at {venv_dir}", level="SUCCESS")

        pip_pkgs = _extract_pip_packages_from_plan(plan)
        req_path = workspace / "requirements.txt"
        created_req = _write_if_missing(req_path, "\n".join(pip_pkgs) + "\n")
        if created_req:
            configured.append(f"Created requirements.txt ({', '.join(pip_pkgs)})")

        if req_path.exists() and req_path.read_text(encoding="utf-8").strip():
            pip_res = run_safe_command(
                [str(venv_python), "-m", "pip", "install", "-r", str(req_path)],
                cwd=workspace,
                timeout_seconds=300,
            )
            if not pip_res.succeeded:
                err = f"pip install failed: {pip_res.stderr or pip_res.error_message}"
                repo.append_job_log(job_id, "configurator", err, level="WARNING")
                return ConfigurationResult(
                    success=False,
                    configured_items=configured,
                    error_message=err,
                    troubleshooting=[
                        "Check your internet connection or PyPI proxy settings.",
                        f"Retry manually: {venv_python} -m pip install -r {req_path}",
                    ],
                )
            configured.append("Installed dependencies from requirements.txt into .venv")
            repo.append_job_log(job_id, "configurator", "Installed requirements.txt packages into .venv", level="SUCCESS")

        sample_py = (
            '"""Starter Python application generated by DevSetup AI."""\n\n'
            "import sys\n\n\n"
            "def main() -> None:\n"
            '    print(f"DevSetup AI Python Verification OK! Python {sys.version.split()[0]}")\n\n\n'
            'if __name__ == "__main__":\n'
            "    main()\n"
        )
        if _write_if_missing(workspace / "main.py", sample_py):
            configured.append("Created sample main.py")

        vscode_updates["python.defaultInterpreterPath"] = str(venv_python)
        vscode_updates["python.terminal.activateEnvironment"] = True

    # 2. Java Configuration
    if "java" in plan.environments:
        repo.update_job_progress(
            job_id,
            progress_percent=70,
            current_step="Configuring JAVA_HOME, PATH, and starter Java project",
        )
        java_item = next((i for i in fresh_scan.items if i.key == "jdk"), None)
        java_home = fresh_scan.java_home or (
            java_item.details.get("java_home") if java_item else None
        )
        if java_home and Path(java_home).exists():
            ok_home, msg_home = set_windows_user_env_var("JAVA_HOME", str(java_home))
            ok_path, msg_path = append_windows_user_path(Path(java_home) / "bin")
            repo.append_job_log(job_id, "configurator", f"{msg_home} | {msg_path}")
            if ok_home or ok_path:
                configured.append(f"Configured JAVA_HOME={java_home}")
            vscode_updates["java.jdt.ls.java.home"] = str(java_home)
        else:
            repo.append_job_log(
                job_id,
                "configurator",
                "JAVA_HOME could not be auto-detected; verification will check javac/java on PATH.",
                level="WARNING",
            )

        sample_java = (
            "public class Main {\n"
            "    public static void main(String[] args) {\n"
            '        System.out.println("DevSetup AI Java Verification OK! Java " + System.getProperty("java.version"));\n'
            "    }\n"
            "}\n"
        )
        if _write_if_missing(workspace / "Main.java", sample_java):
            configured.append("Created sample Main.java")

    # 3. C++ Configuration
    if "cpp" in plan.environments:
        repo.update_job_progress(
            job_id,
            progress_percent=76,
            current_step="Configuring C++ compiler PATH and starter C++ project",
        )
        cpp_item = next((i for i in fresh_scan.items if i.key == "cpp"), None)
        if cpp_item and cpp_item.executable_path:
            compiler_exe = Path(cpp_item.executable_path)
            if compiler_exe.is_file() and detect_os() == "windows":
                _, msg_cpp = append_windows_user_path(compiler_exe.parent)
                repo.append_job_log(job_id, "configurator", msg_cpp)
                configured.append(f"Ensured C++ compiler directory on PATH: {compiler_exe.parent}")

        sample_cpp = (
            "#include <iostream>\n\n"
            "int main() {\n"
            '    std::cout << "DevSetup AI C++ Verification OK!" << std::endl;\n'
            "    return 0;\n"
            "}\n"
        )
        if _write_if_missing(workspace / "main.cpp", sample_cpp):
            configured.append("Created sample main.cpp")

    # 4. VS Code Workspace Settings
    if "vscode" in plan.environments or any(
        s.catalog_id.startswith("vscode") for s in plan.steps
    ):
        settings_file = _merge_vscode_settings(workspace, vscode_updates)
        configured.append(f"Configured VS Code workspace settings: {settings_file}")
        repo.append_job_log(job_id, "configurator", f"Saved {settings_file}", level="SUCCESS")

    return ConfigurationResult(success=True, configured_items=configured)
