"""Verification agent that compiles, runs, and validates configured environments."""

from __future__ import annotations

from pathlib import Path

from app.core.command_runner import resolve_executable, run_safe_command
from app.core.config import detect_os
from app.core.detection import scan_system
from app.database.repository import SetupRepository
from app.models.schemas import InstallationPlan, VerificationResult


def _venv_python(workspace: Path) -> Path:
    if detect_os() == "windows":
        return workspace / ".venv" / "Scripts" / "python.exe"
    return workspace / ".venv" / "bin" / "python"


def verify_environment(
    plan: InstallationPlan,
    *,
    job_id: str | None = None,
    repo: SetupRepository | None = None,
) -> list[VerificationResult]:
    """Run real verification checks for every environment included in `plan`."""
    workspace = Path(plan.project_workspace_dir)
    results: list[VerificationResult] = []
    fresh_scan = scan_system()

    def _record(res: VerificationResult) -> None:
        results.append(res)

    # 1. Python verification
    if "python" in plan.environments:
        venv_py = _venv_python(workspace)
        py_exe = str(venv_py) if venv_py.exists() else (resolve_executable("python") or "python")
        main_py = workspace / "main.py"
        if main_py.exists():
            cmd = [py_exe, str(main_py)]
            res = run_safe_command(cmd, cwd=workspace, timeout_seconds=30)
            passed = res.succeeded and "Verification OK" in res.stdout
            _record(
                VerificationResult(
                    environment="python",
                    check_name="Run sample Python program in virtual environment",
                    passed=passed,
                    command=" ".join(cmd),
                    output=res.stdout,
                    error=res.stderr or (res.error_message or ""),
                    troubleshooting=(
                        ""
                        if passed
                        else "Ensure Python is on PATH and `.venv` was created inside your project folder."
                    ),
                )
            )
        else:
            cmd = [py_exe, "--version"]
            res = run_safe_command(cmd, timeout_seconds=15)
            _record(
                VerificationResult(
                    environment="python",
                    check_name="Check Python interpreter version",
                    passed=res.succeeded,
                    command=" ".join(cmd),
                    output=res.stdout,
                    error=res.stderr or (res.error_message or ""),
                    troubleshooting="" if res.succeeded else "Verify Python installation and PATH.",
                )
            )

    # 2. Java verification
    if "java" in plan.environments:
        java_item = next((i for i in fresh_scan.items if i.key == "jdk"), None)
        javac_exe = (java_item.details.get("javac_executable") if java_item else None) or resolve_executable("javac") or "javac"
        java_exe = (java_item.details.get("java_executable") if java_item else None) or resolve_executable("java") or "java"
        main_java = workspace / "Main.java"

        if main_java.exists():
            compile_cmd = [javac_exe, str(main_java)]
            compile_res = run_safe_command(compile_cmd, cwd=workspace, timeout_seconds=30)
            if compile_res.succeeded:
                run_cmd = [java_exe, "-cp", str(workspace), "Main"]
                run_res = run_safe_command(run_cmd, cwd=workspace, timeout_seconds=30)
                passed = run_res.succeeded and "Verification OK" in run_res.stdout
                _record(
                    VerificationResult(
                        environment="java",
                        check_name="Compile & execute sample Java program",
                        passed=passed,
                        command=f"{' '.join(compile_cmd)} && {' '.join(run_cmd)}",
                        output=run_res.stdout,
                        error=run_res.stderr or (run_res.error_message or ""),
                        troubleshooting="" if passed else "Verify JAVA_HOME and %JAVA_HOME%\\bin on PATH.",
                    )
                )
            else:
                _record(
                    VerificationResult(
                        environment="java",
                        check_name="Compile sample Java program",
                        passed=False,
                        command=" ".join(compile_cmd),
                        output=compile_res.stdout,
                        error=compile_res.stderr or (compile_res.error_message or ""),
                        troubleshooting="Ensure JDK (not just JRE) is installed and javac is on PATH.",
                    )
                )
        else:
            cmd = [javac_exe, "-version"]
            res = run_safe_command(cmd, timeout_seconds=15)
            _record(
                VerificationResult(
                    environment="java",
                    check_name="Check javac compiler version",
                    passed=res.succeeded,
                    command=" ".join(cmd),
                    output=f"{res.stdout} {res.stderr}".strip(),
                    error=res.error_message or "",
                    troubleshooting="" if res.succeeded else "Ensure JDK is installed and JAVA_HOME is set.",
                )
            )

    # 3. C++ verification
    if "cpp" in plan.environments:
        cpp_item = next((i for i in fresh_scan.items if i.key == "cpp"), None)
        compilers = (cpp_item.details.get("compilers") if cpp_item else {}) or {}
        main_cpp = workspace / "main.cpp"
        out_bin = workspace / ("main_verify.exe" if detect_os() == "windows" else "main_verify")

        compile_cmd: list[str] | None = None
        if "gcc" in compilers and compilers["gcc"].get("path"):
            compile_cmd = [compilers["gcc"]["path"], str(main_cpp), "-o", str(out_bin)]
        elif "clang" in compilers and compilers["clang"].get("path"):
            compile_cmd = [compilers["clang"]["path"], str(main_cpp), "-o", str(out_bin)]
        elif "msvc" in compilers and compilers["msvc"].get("path") and compilers["msvc"]["path"].endswith("cl.exe"):
            compile_cmd = [compilers["msvc"]["path"], "/EHsc", str(main_cpp), f"/Fe:{out_bin}"]

        if compile_cmd and main_cpp.exists():
            c_res = run_safe_command(compile_cmd, cwd=workspace, timeout_seconds=45)
            if c_res.succeeded and out_bin.exists():
                r_res = run_safe_command([str(out_bin)], cwd=workspace, timeout_seconds=15)
                passed = r_res.succeeded and "Verification OK" in r_res.stdout
                _record(
                    VerificationResult(
                        environment="cpp",
                        check_name="Compile & execute sample C++ program",
                        passed=passed,
                        command=f"{' '.join(compile_cmd)} && {out_bin.name}",
                        output=r_res.stdout,
                        error=r_res.stderr or (r_res.error_message or ""),
                        troubleshooting="" if passed else "Ensure compiler runtime DLLs are on PATH.",
                    )
                )
            else:
                _record(
                    VerificationResult(
                        environment="cpp",
                        check_name="Compile sample C++ program",
                        passed=False,
                        command=" ".join(compile_cmd),
                        output=c_res.stdout,
                        error=c_res.stderr or (c_res.error_message or ""),
                        troubleshooting="Check that g++, clang++, or MSVC cl.exe is installed and on PATH.",
                    )
                )
        else:
            _record(
                VerificationResult(
                    environment="cpp",
                    check_name="Detect C++ compiler toolchain",
                    passed=bool(cpp_item and cpp_item.installed),
                    command="g++ --version / clang++ --version / cl",
                    output=cpp_item.version or "" if cpp_item else "",
                    error="" if (cpp_item and cpp_item.installed) else "No C++ compiler detected on PATH.",
                    troubleshooting="Install WinLibs GCC or LLVM Clang and open a fresh terminal.",
                )
            )

    # 4. VS Code verification
    if "vscode" in plan.environments or any(
        s.catalog_id.startswith("vscode") for s in plan.steps
    ):
        vscode_item = next((i for i in fresh_scan.items if i.key == "vscode"), None)
        code_exe = (vscode_item.executable_path if vscode_item else None) or resolve_executable("code")
        if code_exe:
            res = run_safe_command([code_exe, "--version"], timeout_seconds=15)
            _record(
                VerificationResult(
                    environment="vscode",
                    check_name="Verify VS Code CLI accessibility",
                    passed=res.succeeded,
                    command=f"{code_exe} --version",
                    output=res.stdout.splitlines()[0] if res.stdout else "",
                    error=res.stderr or (res.error_message or ""),
                    troubleshooting="" if res.succeeded else "Ensure VS Code 'bin' folder is added to PATH.",
                )
            )
        else:
            _record(
                VerificationResult(
                    environment="vscode",
                    check_name="Verify VS Code CLI accessibility",
                    passed=False,
                    command="code --version",
                    error="VS Code CLI (`code`) not found.",
                    troubleshooting="Install VS Code or run 'Shell Command: Install code command in PATH'.",
                )
            )

    return results
