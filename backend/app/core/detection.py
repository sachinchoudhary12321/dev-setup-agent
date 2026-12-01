"""System software and toolchain detection engine.

Inspects the local computer in read-only mode to determine installed vs missing
runtimes, compilers, IDEs, extensions, package managers, and disk capacity.
Designed for Windows 10/11 MVP with OS-agnostic interfaces for Linux/macOS.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.core.command_runner import is_admin, resolve_executable, run_safe_command
from app.core.config import detect_os
from app.models.schemas import SoftwareDetectionItem, SystemScanResult


def _extract_version(text: str) -> str | None:
    """Extract the first semantic-like version token from command output."""
    if not text:
        return None
    match = re.search(r"(\d+\.\d+(?:\.\d+)*(?:[._-]\w+)?)", text)
    return match.group(1) if match else text.splitlines()[0].strip()[:80]


def _detect_winget() -> tuple[bool, str | None, str | None]:
    if detect_os() != "windows":
        return False, None, None

    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates = [Path(local_app) / "Microsoft" / "WindowsApps" / "winget.exe"] if local_app else []
    exe = resolve_executable("winget", candidates)
    if not exe:
        return False, None, None

    res = run_safe_command([exe, "--version"], timeout_seconds=4)
    if res.succeeded:
        return True, _extract_version(res.stdout), exe
    return False, None, exe


def _detect_python() -> SoftwareDetectionItem:
    exe = resolve_executable("python") or resolve_executable("python3")
    if exe:
        res = run_safe_command([exe, "--version"], timeout_seconds=4)
        combined = f"{res.stdout} {res.stderr}".strip()
        # WindowsApps python.exe stub exits non-zero or prints Store prompt
        if res.succeeded and "Python " in combined and "was not found" not in combined:
            pip_res = run_safe_command([exe, "-m", "pip", "--version"], timeout_seconds=10)
            return SoftwareDetectionItem(
                key="python",
                name="Python",
                category="runtime",
                installed=True,
                version=_extract_version(combined),
                executable_path=exe,
                details={
                    "pip_available": pip_res.succeeded,
                    "pip_version": _extract_version(pip_res.stdout) if pip_res.succeeded else None,
                },
            )

    return SoftwareDetectionItem(
        key="python",
        name="Python",
        category="runtime",
        installed=False,
        details={"pip_available": False},
    )


def _detect_java() -> tuple[SoftwareDetectionItem, str | None]:
    java_home = os.environ.get("JAVA_HOME")
    candidates_java: list[Path] = []
    candidates_javac: list[Path] = []

    if java_home:
        candidates_java.append(Path(java_home) / "bin" / "java.exe")
        candidates_javac.append(Path(java_home) / "bin" / "javac.exe")

    if detect_os() == "windows":
        for base in (Path("C:/Program Files/Eclipse Adoptium"), Path("C:/Program Files/Java")):
            if base.exists():
                for child in sorted(base.iterdir(), reverse=True):
                    candidates_java.append(child / "bin" / "java.exe")
                    candidates_javac.append(child / "bin" / "javac.exe")

    java_exe = resolve_executable("java", candidates_java)
    javac_exe = resolve_executable("javac", candidates_javac)

    version = None
    installed = False
    if java_exe and javac_exe:
        res = run_safe_command([javac_exe, "-version"], timeout_seconds=4)
        combined = f"{res.stdout} {res.stderr}".strip()
        if res.succeeded and combined:
            installed = True
            version = _extract_version(combined)

    if not java_home and javac_exe:
        # Infer JAVA_HOME from .../jdk-xx/bin/javac.exe
        inferred = Path(javac_exe).resolve().parents[1]
        if (inferred / "bin").exists():
            java_home = str(inferred)

    item = SoftwareDetectionItem(
        key="jdk",
        name="Java JDK",
        category="runtime",
        installed=installed,
        version=version,
        executable_path=javac_exe or java_exe,
        details={
            "java_executable": java_exe,
            "javac_executable": javac_exe,
            "java_home": java_home,
        },
    )
    return item, java_home


def _detect_cpp() -> tuple[SoftwareDetectionItem, list[str]]:
    detected_compilers: list[str] = []
    compiler_details: dict[str, dict[str, str | None]] = {}

    # 1. GCC (g++)
    gcc_candidates: list[Path] = []
    if detect_os() == "windows":
        gcc_candidates.extend([
            Path("C:/msys64/ucrt64/bin/g++.exe"),
            Path("C:/msys64/mingw64/bin/g++.exe"),
            Path("C:/mingw64/bin/g++.exe"),
        ])
    gpp_exe = resolve_executable("g++", gcc_candidates)
    if gpp_exe:
        res = run_safe_command([gpp_exe, "--version"], timeout_seconds=10)
        if res.succeeded:
            detected_compilers.append("gcc")
            compiler_details["gcc"] = {
                "path": gpp_exe,
                "version": _extract_version(res.stdout),
            }

    # 2. Clang (clang++)
    clang_candidates = [Path("C:/Program Files/LLVM/bin/clang++.exe")] if detect_os() == "windows" else []
    clang_exe = resolve_executable("clang++", clang_candidates)
    if clang_exe:
        res = run_safe_command([clang_exe, "--version"], timeout_seconds=10)
        if res.succeeded:
            detected_compilers.append("clang")
            compiler_details["clang"] = {
                "path": clang_exe,
                "version": _extract_version(res.stdout),
            }

    # 3. MSVC (cl.exe or vswhere)
    cl_exe = resolve_executable("cl")
    vswhere_path = Path("C:/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe")
    if cl_exe:
        res = run_safe_command([cl_exe], timeout_seconds=10)
        combined = f"{res.stdout} {res.stderr}".strip()
        detected_compilers.append("msvc")
        compiler_details["msvc"] = {
            "path": cl_exe,
            "version": _extract_version(combined),
        }
    elif detect_os() == "windows" and vswhere_path.exists():
        res = run_safe_command(
            [
                str(vswhere_path),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            timeout_seconds=10,
        )
        if res.succeeded and res.stdout:
            detected_compilers.append("msvc")
            compiler_details["msvc"] = {
                "path": res.stdout.splitlines()[0].strip(),
                "version": "Visual Studio Build Tools",
            }

    primary_version = None
    primary_path = None
    for name in ("gcc", "clang", "msvc"):
        if name in compiler_details:
            primary_version = f"{name.upper()} {compiler_details[name].get('version') or ''}".strip()
            primary_path = compiler_details[name].get("path")
            break

    item = SoftwareDetectionItem(
        key="cpp",
        name="C++ Compiler (GCC / Clang / MSVC)",
        category="compiler",
        installed=len(detected_compilers) > 0,
        version=primary_version,
        executable_path=primary_path,
        details={
            "available_compilers": detected_compilers,
            "compilers": compiler_details,
        },
    )
    return item, detected_compilers


def _detect_vscode() -> tuple[SoftwareDetectionItem, bool, list[str]]:
    local_app = os.environ.get("LOCALAPPDATA", "")
    candidates: list[Path] = []
    if detect_os() == "windows":
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Microsoft VS Code" / "bin" / "code.cmd")
        candidates.append(Path("C:/Program Files/Microsoft VS Code/bin/code.cmd"))

    code_exe = resolve_executable("code", candidates)
    cli_available = False
    version = None
    extensions: list[str] = []

    if code_exe:
        ver_res = run_safe_command([code_exe, "--version"], timeout_seconds=15)
        if ver_res.succeeded and ver_res.stdout:
            cli_available = True
            version = ver_res.stdout.splitlines()[0].strip()

            ext_res = run_safe_command([code_exe, "--list-extensions"], timeout_seconds=20)
            if ext_res.succeeded and ext_res.stdout:
                extensions = [
                    line.strip().lower()
                    for line in ext_res.stdout.splitlines()
                    if line.strip()
                ]

    item = SoftwareDetectionItem(
        key="vscode",
        name="Visual Studio Code",
        category="ide",
        installed=code_exe is not None,
        version=version,
        executable_path=code_exe,
        details={
            "cli_available": cli_available,
            "installed_extensions": extensions,
        },
    )
    return item, cli_available, extensions


def _detect_git() -> SoftwareDetectionItem:
    exe = resolve_executable("git")
    if exe:
        res = run_safe_command([exe, "--version"], timeout_seconds=4)
        if res.succeeded:
            return SoftwareDetectionItem(
                key="git",
                name="Git",
                category="tool",
                installed=True,
                version=_extract_version(res.stdout),
                executable_path=exe,
            )
    return SoftwareDetectionItem(
        key="git",
        name="Git",
        category="tool",
        installed=False,
    )


def _detect_vscode_extension_items(installed_extensions: list[str]) -> list[SoftwareDetectionItem]:
    ext_map = [
        ("vscode_ext_python", "VS Code Python Extension", "ms-python.python"),
        ("vscode_ext_java", "VS Code Java Extension Pack", "vscjava.vscode-java-pack"),
        ("vscode_ext_cpp", "VS Code C/C++ Extension", "ms-vscode.cpptools"),
    ]
    installed_set = {ext.lower() for ext in installed_extensions}
    items: list[SoftwareDetectionItem] = []
    for key, label, ext_id in ext_map:
        items.append(
            SoftwareDetectionItem(
                key=key,
                name=label,
                category="extension",
                installed=ext_id.lower() in installed_set,
                version="installed" if ext_id.lower() in installed_set else None,
                details={"extension_id": ext_id},
            )
        )
    return items


def scan_system() -> SystemScanResult:
    """Perform a complete read-only environment scan of the local computer."""
    anchor = Path.home().anchor or "/"
    usage = shutil.disk_usage(anchor)
    disk_free_gb = round(usage.free / (1024 ** 3), 2)

    winget_available, winget_version, winget_path = _detect_winget()
    python_item = _detect_python()
    java_item, java_home = _detect_java()
    cpp_item, cpp_compilers = _detect_cpp()
    vscode_item, vscode_cli_available, extensions = _detect_vscode()
    git_item = _detect_git()
    ext_items = _detect_vscode_extension_items(extensions)

    winget_item = SoftwareDetectionItem(
        key="winget",
        name="Winget Package Manager",
        category="package_manager",
        installed=winget_available,
        version=winget_version,
        executable_path=winget_path,
    )

    all_items = [
        python_item,
        java_item,
        cpp_item,
        vscode_item,
        git_item,
        winget_item,
        *ext_items,
    ]
    installed_count = sum(1 for item in all_items if item.installed)
    missing_count = len(all_items) - installed_count

    return SystemScanResult(
        scan_id=f"scan_{uuid.uuid4().hex[:12]}",
        scanned_at=datetime.now(timezone.utc),
        os_name=detect_os(),
        os_release=platform.release(),
        architecture=platform.machine(),
        is_admin=is_admin(),
        disk_free_gb=disk_free_gb,
        winget_available=winget_available,
        winget_version=winget_version,
        vscode_cli_available=vscode_cli_available,
        vscode_extensions=extensions,
        java_home=java_home,
        cpp_compilers_detected=cpp_compilers,
        items=all_items,
        installed_count=installed_count,
        missing_count=missing_count,
    )
