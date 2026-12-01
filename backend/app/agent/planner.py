"""Requirement analyzer (Groq LLM + deterministic fallback) and installation planner."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.catalog import SoftwareCatalog, get_catalog
from app.core.config import detect_os, get_settings
from app.models.schemas import (
    ConfigAction,
    CppToolchainType,
    EnvironmentType,
    InstallationPlan,
    PlanRequest,
    PlanStep,
    RequirementAnalysis,
    SystemScanResult,
)

logger = logging.getLogger("devsetup.planner")

SAFE_PIP_SPEC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?:[<>=!~]{1,2}[A-Za-z0-9.*_-]+)?$")
SAFE_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{2,48}$")


def sanitize_pip_packages(packages: list[str]) -> list[str]:
    """Filter pip package specs to safe PyPI names/version constraints."""
    cleaned: list[str] = []
    for pkg in packages:
        candidate = pkg.strip()
        if candidate and SAFE_PIP_SPEC_RE.match(candidate) and candidate not in cleaned:
            cleaned.append(candidate)
    return cleaned


def sanitize_project_name(name: str | None, environments: list[EnvironmentType]) -> str:
    """Return a filesystem-safe project folder name."""
    if name:
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip()).strip("-")
        if SAFE_PROJECT_NAME_RE.match(slug):
            return slug
    if environments:
        return f"{environments[0]}-starter"
    return "devsetup-workspace"


def _deterministic_analyze(user_request: str) -> RequirementAnalysis:
    """Parse user intent deterministically when LLM is unavailable or offline."""
    text = user_request.lower()
    envs: list[EnvironmentType] = []

    if any(tok in text for tok in ("python", "django", "flask", "fastapi", "pytest", "data science", "ml", "ai")):
        envs.append("python")
    if any(tok in text for tok in ("java", "jdk", "spring", "maven", "gradle")):
        envs.append("java")
    if re.search(r"\b(c\+\+|cpp|gcc|g\+\+|clang|msvc|cmake)\b", text):
        envs.append("cpp")
    if any(tok in text for tok in ("vs code", "vscode", "visual studio code")):
        envs.append("vscode")

    if not envs:
        envs = ["python", "vscode"]

    cpp_toolchain: CppToolchainType = "gcc"
    if "clang" in text or "llvm" in text:
        cpp_toolchain = "clang"
    elif "msvc" in text or "visual studio build tools" in text:
        cpp_toolchain = "msvc"

    include_vscode = ("no ide" not in text and "without vscode" not in text) or ("vscode" in envs)
    if include_vscode and "vscode" not in envs:
        envs.append("vscode")

    pip_packages: list[str] = []
    for pkg in ("fastapi", "flask", "django", "requests", "pytest", "numpy", "pandas"):
        if pkg in text:
            pip_packages.append(pkg)
    if "python" in envs and not pip_packages:
        pip_packages = ["requests"]

    summary = (
        f"Prepare {', '.join(envs)} development environment"
        + (f" with {cpp_toolchain.upper()} toolchain" if "cpp" in envs else "")
        + "."
    )

    return RequirementAnalysis(
        raw_request=user_request,
        environments=envs,
        include_vscode=include_vscode,
        cpp_toolchain=cpp_toolchain,
        pip_packages=pip_packages,
        project_name=sanitize_project_name(None, envs),
        summary=summary,
        analysis_source="deterministic_fallback",
    )


def analyze_requirements(user_request: str) -> RequirementAnalysis:
    """Analyze natural-language developer requirements using Groq LLM with safe fallback."""
    settings = get_settings()
    if not settings.has_groq_api_key or settings.groq_api_key is None:
        return _deterministic_analyze(user_request)

    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_groq import ChatGroq

        llm = ChatGroq(
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.groq_model,
            temperature=0.0,
            max_tokens=512,
        )

        system_prompt = (
            "You are DevSetup AI's Requirement Analyzer. "
            "Extract developer environment requirements from the user's request. "
            "Return ONLY a valid JSON object with keys:\n"
            '- "environments": array subset of ["python", "java", "cpp", "vscode"]\n'
            '- "include_vscode": boolean\n'
            '- "cpp_toolchain": one of "gcc", "clang", "msvc"\n'
            '- "pip_packages": array of safe PyPI package names if Python is requested\n'
            '- "project_name": short kebab-case project folder name\n'
            '- "summary": concise 1-sentence summary of the user goal\n'
            "Do NOT include shell commands or markdown fences."
        )

        response = llm.invoke(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_request),
            ]
        )
        content = str(response.content).strip()
        json_match = re.search(r"\{.*\}", content, flags=re.DOTALL)
        if not json_match:
            raise ValueError("LLM response did not contain JSON.")

        parsed: dict[str, Any] = json.loads(json_match.group(0))
        valid_envs = [
            e for e in parsed.get("environments", [])
            if e in ("python", "java", "cpp", "vscode")
        ]
        if not valid_envs:
            return _deterministic_analyze(user_request)

        include_vscode = bool(parsed.get("include_vscode", True))
        if include_vscode and "vscode" not in valid_envs:
            valid_envs.append("vscode")

        toolchain = parsed.get("cpp_toolchain", "gcc")
        if toolchain not in ("gcc", "clang", "msvc"):
            toolchain = "gcc"

        pip_pkgs = sanitize_pip_packages(
            [str(p) for p in parsed.get("pip_packages", [])]
        )
        if "python" in valid_envs and not pip_pkgs:
            pip_pkgs = ["requests"]

        return RequirementAnalysis(
            raw_request=user_request,
            environments=valid_envs,  # type: ignore[arg-type]
            include_vscode=include_vscode,
            cpp_toolchain=toolchain,  # type: ignore[arg-type]
            pip_packages=pip_pkgs,
            project_name=sanitize_project_name(parsed.get("project_name"), valid_envs),  # type: ignore[arg-type]
            summary=str(parsed.get("summary") or f"Set up {', '.join(valid_envs)} environment."),
            analysis_source="groq_llm",
        )
    except Exception as exc:
        logger.warning("Groq requirement analysis failed; using deterministic fallback: %s", exc)
        fallback = _deterministic_analyze(user_request)
        fallback.warnings.append(
            f"LLM analysis fell back to deterministic parser ({type(exc).__name__})."
        )
        return fallback


def compute_plan_checksum(plan: InstallationPlan) -> str:
    """Compute a deterministic SHA-256 checksum for an immutable InstallationPlan."""
    payload = {
        "plan_id": plan.plan_id,
        "scan_id": plan.scan_id,
        "environments": plan.environments,
        "project_workspace_dir": plan.project_workspace_dir,
        "steps": [
            {
                "step_number": s.step_number,
                "catalog_id": s.catalog_id,
                "package_id": s.package_id,
                "action": s.action,
                "command_preview": s.command_preview,
            }
            for s in plan.steps
        ],
        "config_actions": [
            {
                "action_id": c.action_id,
                "environment": c.environment,
                "target_path": c.target_path,
            }
            for c in plan.config_actions
        ],
    }
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _is_catalog_item_installed(
    catalog_id: str,
    scan: SystemScanResult,
    cpp_toolchain: str,
) -> bool:
    """Check whether a catalog item is already satisfied on the scanned machine."""
    item_map = {item.key: item for item in scan.items}

    if catalog_id == "python":
        return bool(item_map.get("python") and item_map["python"].installed)
    if catalog_id == "jdk":
        return bool(item_map.get("jdk") and item_map["jdk"].installed)
    if catalog_id == "vscode":
        return bool(item_map.get("vscode") and item_map["vscode"].installed)
    if catalog_id == "git":
        return bool(item_map.get("git") and item_map["git"].installed)
    if catalog_id in ("cpp_gcc", "cpp_clang", "cpp_msvc"):
        wanted = catalog_id.replace("cpp_", "")
        return wanted in scan.cpp_compilers_detected or (
            cpp_toolchain == wanted and bool(item_map.get("cpp") and item_map["cpp"].installed)
        )
    if catalog_id in ("vscode_ext_python", "vscode_ext_java", "vscode_ext_cpp"):
        return bool(item_map.get(catalog_id) and item_map[catalog_id].installed)
    return False


def build_installation_plan(
    request: PlanRequest,
    scan: SystemScanResult,
    *,
    analysis: RequirementAnalysis | None = None,
    request_id: str | None = None,
    catalog: SoftwareCatalog | None = None,
) -> InstallationPlan:
    """Create a complete, allowlisted, expiring InstallationPlan requiring human approval."""
    settings = get_settings()
    cat = catalog or get_catalog()
    target_os = scan.os_name if scan.os_name in ("windows", "linux", "macos") else detect_os()
    if target_os == "unknown":
        target_os = "windows"

    environments: list[EnvironmentType] = list(
        dict.fromkeys(
            request.environments
            or (analysis.environments if analysis else ["python", "vscode"])
        )
    )
    include_vscode = (
        request.include_vscode
        if request.environments
        else (analysis.include_vscode if analysis else True)
    )
    if include_vscode and "vscode" not in environments:
        environments.append("vscode")

    cpp_toolchain = request.cpp_toolchain
    if not request.environments and analysis:
        cpp_toolchain = analysis.cpp_toolchain

    pip_packages = sanitize_pip_packages(
        request.pip_packages or (analysis.pip_packages if analysis else [])
    )
    if "python" in environments and not pip_packages:
        pip_packages = ["requests"]

    project_name = sanitize_project_name(
        request.project_name or (analysis.project_name if analysis else None),
        environments,
    )
    base_dir = Path(request.project_dir) if request.project_dir else settings.default_workspace_dir
    workspace_dir = str((base_dir / project_name).resolve())

    ordered_catalog_ids = cat.resolve_environment_packages(
        list(environments),
        include_vscode=include_vscode,
        cpp_toolchain=cpp_toolchain,
    )

    steps: list[PlanStep] = []
    already_satisfied: list[str] = []
    rollback_guidance: list[str] = []
    total_disk_mb = 0
    requires_admin = False

    for idx, catalog_id in enumerate(ordered_catalog_ids, start=1):
        pkg = cat.get_package(catalog_id)
        installed = _is_catalog_item_installed(catalog_id, scan, cpp_toolchain)

        if installed:
            already_satisfied.append(f"{pkg.name} ({pkg.package_id})")
            action = "already_installed"
            cmd_preview = f"# Already installed: {pkg.name}"
            step_disk = 0
            step_admin = False
        else:
            cmds = cat.get_install_commands(catalog_id, target_os)
            cmd_preview = " && ".join(" ".join(c) for c in cmds)
            action = "install_extension" if pkg.category == "extension" else "install_package"
            step_disk = pkg.estimated_disk_mb
            step_admin = pkg.requires_admin
            total_disk_mb += step_disk
            if step_admin:
                requires_admin = True
            if pkg.rollback_guidance:
                rollback_guidance.append(f"{pkg.name}: {pkg.rollback_guidance}")

        steps.append(
            PlanStep(
                step_number=idx,
                catalog_id=pkg.id,
                software_name=pkg.name,
                version=pkg.version,
                package_id=pkg.package_id,
                source=pkg.source,
                package_manager=pkg.package_manager,
                action=action,  # type: ignore[arg-type]
                estimated_disk_mb=step_disk,
                requires_admin=step_admin,
                command_preview=cmd_preview,
                rollback_guidance=pkg.rollback_guidance,
            )
        )

    # Configuration & Verification actions
    config_actions: list[ConfigAction] = []
    verification_checks: list[str] = []

    if "python" in environments:
        config_actions.extend(
            [
                ConfigAction(
                    action_id="cfg_python_workspace",
                    environment="python",
                    title="Create Python project folder & virtual environment",
                    description=f"Create '{workspace_dir}', initialize '.venv', generate 'requirements.txt' ({', '.join(pip_packages)}), and create 'main.py'.",
                    target_path=workspace_dir,
                    requires_admin=False,
                ),
                ConfigAction(
                    action_id="cfg_python_pip",
                    environment="python",
                    title="Install Python packages in virtual environment",
                    description=f"Install {', '.join(pip_packages)} inside '{workspace_dir}\\.venv' using requirements.txt.",
                    target_path=str(Path(workspace_dir) / "requirements.txt"),
                    requires_admin=False,
                ),
            ]
        )
        verification_checks.append("Python: verify interpreter, .venv, and execute sample main.py")

    if "java" in environments:
        config_actions.append(
            ConfigAction(
                action_id="cfg_java_env",
                environment="java",
                title="Configure JAVA_HOME, PATH, and sample Java project",
                description=f"Set User JAVA_HOME and PATH (if needed) and create 'Main.java' in '{workspace_dir}'.",
                target_path=workspace_dir,
                requires_admin=False,
            )
        )
        verification_checks.append("Java: compile Main.java with javac and execute with java")

    if "cpp" in environments:
        config_actions.append(
            ConfigAction(
                action_id="cfg_cpp_env",
                environment="cpp",
                title="Configure C++ compiler PATH and sample C++ project",
                description=f"Ensure compiler bin folder is on User PATH and create 'main.cpp' in '{workspace_dir}'.",
                target_path=workspace_dir,
                requires_admin=False,
            )
        )
        verification_checks.append("C++: compile main.cpp and execute compiled binary")

    if include_vscode or "vscode" in environments:
        config_actions.append(
            ConfigAction(
                action_id="cfg_vscode_settings",
                environment="vscode",
                title="Configure VS Code workspace settings",
                description="Generate '.vscode/settings.json' tailored to your selected languages.",
                target_path=str(Path(workspace_dir) / ".vscode" / "settings.json"),
                requires_admin=False,
            )
        )
        verification_checks.append("VS Code: verify 'code' CLI accessibility and installed extensions")

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.plan_ttl_minutes)
    plan_id = f"plan_{uuid.uuid4().hex[:12]}"

    summary = (
        analysis.summary
        if analysis and analysis.summary
        else f"Install and configure {', '.join(environments)} development environment."
    )

    plan = InstallationPlan(
        plan_id=plan_id,
        request_id=request_id,
        scan_id=scan.scan_id,
        created_at=now,
        expires_at=expires_at,
        status="pending_approval",
        summary=summary,
        environments=environments,
        project_workspace_dir=workspace_dir,
        steps=steps,
        config_actions=config_actions,
        verification_checks=verification_checks,
        total_estimated_disk_mb=total_disk_mb,
        requires_admin=requires_admin,
        already_satisfied_items=already_satisfied,
        rollback_guidance=rollback_guidance,
        plan_checksum="",
    )
    plan.plan_checksum = compute_plan_checksum(plan)
    return plan
