"""LangGraph workflow nodes for DevSetup AI (10-node architecture)."""

from __future__ import annotations

from langgraph.types import interrupt

from app.agent.planner import analyze_requirements, build_installation_plan
from app.agent.state import DevSetupState
from app.core.catalog import get_catalog
from app.core.detection import scan_system
from app.database.repository import SetupRepository
from app.models.schemas import (
    InstallationPlan,
    PlanRequest,
    RequirementAnalysis,
    SystemScanResult,
)
from app.services.configurator import configure_environment
from app.services.installer import execute_installation_plan
from app.services.verifier import verify_environment


def _get_repo(state: DevSetupState) -> SetupRepository:
    from pathlib import Path

    raw_path = state.get("db_path")
    return SetupRepository(Path(raw_path) if raw_path else None)


def requirement_analyzer_node(state: DevSetupState) -> DevSetupState:
    """Node 1: Parse natural language request into structured developer requirements."""
    explicit_envs = state.get("explicit_environments") or []
    user_req = state.get("user_request") or ""

    if explicit_envs and not user_req:
        analysis = RequirementAnalysis(
            raw_request=f"Set up {', '.join(explicit_envs)}",
            environments=explicit_envs,  # type: ignore[arg-type]
            include_vscode=state.get("include_vscode", True),
            cpp_toolchain=state.get("cpp_toolchain", "gcc"),  # type: ignore[arg-type]
            pip_packages=state.get("pip_packages") or [],
            project_name=state.get("project_name"),
            project_dir=state.get("project_dir"),
            summary=f"Set up {', '.join(explicit_envs)} development environment.",
            analysis_source="deterministic_fallback",
        )
    else:
        analysis = analyze_requirements(user_req or "Python development with VS Code")
        if explicit_envs:
            analysis.environments = explicit_envs  # type: ignore[assignment]
        if state.get("pip_packages"):
            analysis.pip_packages = state["pip_packages"]
        if state.get("project_name"):
            analysis.project_name = state["project_name"]

    return {"analysis": analysis.model_dump(mode="json")}


def system_scanner_node(state: DevSetupState) -> DevSetupState:
    """Node 2: Scan local machine for installed/missing runtimes, compilers, IDE, and tools."""
    scan = scan_system()
    repo = _get_repo(state)
    repo.save_system_scan(scan)
    return {"scan_result": scan.model_dump(mode="json")}


def dependency_analyzer_node(state: DevSetupState) -> DevSetupState:
    """Node 3: Resolve allowlisted catalog dependencies and identify missing items."""
    catalog = get_catalog()
    analysis = RequirementAnalysis.model_validate(state["analysis"])
    scan = SystemScanResult.model_validate(state["scan_result"])

    resolved = catalog.resolve_environment_packages(
        list(analysis.environments),
        include_vscode=analysis.include_vscode,
        cpp_toolchain=analysis.cpp_toolchain,
    )

    installed_keys = {item.key for item in scan.items if item.installed}
    missing: list[str] = []
    for cat_id in resolved:
        if cat_id.startswith("cpp_"):
            wanted = cat_id.replace("cpp_", "")
            if wanted not in scan.cpp_compilers_detected:
                missing.append(cat_id)
        elif cat_id not in installed_keys:
            missing.append(cat_id)

    return {
        "resolved_catalog_ids": resolved,
        "missing_catalog_ids": missing,
    }


def installation_planner_node(state: DevSetupState) -> DevSetupState:
    """Node 4: Build an immutable, expiring InstallationPlan requiring approval."""
    analysis = RequirementAnalysis.model_validate(state["analysis"])
    scan = SystemScanResult.model_validate(state["scan_result"])

    plan_req = PlanRequest(
        user_request=analysis.raw_request,
        environments=list(analysis.environments),
        include_vscode=analysis.include_vscode,
        cpp_toolchain=analysis.cpp_toolchain,
        pip_packages=list(analysis.pip_packages),
        project_name=state.get("project_name") or analysis.project_name,
        project_dir=state.get("project_dir") or analysis.project_dir,
    )
    plan = build_installation_plan(
        plan_req,
        scan,
        analysis=analysis,
        request_id=state.get("request_id"),
    )

    repo = _get_repo(state)
    repo.save_plan(plan)

    return {
        "plan": plan.model_dump(mode="json"),
        "approval_status": "pending_approval",
        "retry_count": 0,
        "max_retries": state.get("max_retries", 1),
    }


def human_approval_node(state: DevSetupState) -> DevSetupState:
    """Node 5: Pause execution using LangGraph `interrupt` until user approves or rejects."""
    plan = InstallationPlan.model_validate(state["plan"])
    decision = interrupt(
        {
            "type": "human_approval_required",
            "plan_id": plan.plan_id,
            "summary": plan.summary,
            "total_estimated_disk_mb": plan.total_estimated_disk_mb,
            "requires_admin": plan.requires_admin,
            "steps": [s.model_dump(mode="json") for s in plan.steps],
            "config_actions": [c.model_dump(mode="json") for c in plan.config_actions],
        }
    )

    approved = bool(isinstance(decision, dict) and decision.get("approved"))
    if approved:
        approved_by = str(decision.get("approved_by") or "local_user")
        plan.status = "approved"
        return {
            "plan": plan.model_dump(mode="json"),
            "approval_status": "approved",
            "approved_by": approved_by,
        }

    reason = str(
        (decision.get("reason") if isinstance(decision, dict) else None)
        or "Rejected by user"
    )
    plan.status = "rejected"
    plan.rejection_reason = reason
    return {
        "plan": plan.model_dump(mode="json"),
        "approval_status": "rejected",
        "rejection_reason": reason,
    }


def software_installer_node(state: DevSetupState) -> DevSetupState:
    """Node 6: Execute approved, allowlisted installation steps."""
    plan = InstallationPlan.model_validate(state["plan"])
    repo = _get_repo(state)
    job_id = state["job_id"]

    result = execute_installation_plan(plan, job_id=job_id, repo=repo)
    if result.success:
        return {"install_succeeded": True, "error_stage": None, "error_message": None}

    return {
        "install_succeeded": False,
        "error_stage": "installer",
        "error_message": result.error_message or "Software installation failed.",
        "troubleshooting_tips": result.troubleshooting or [],
    }


def environment_configurator_node(state: DevSetupState) -> DevSetupState:
    """Node 7: Create project folder, venv, PATH/JAVA_HOME, and VS Code settings."""
    plan = InstallationPlan.model_validate(state["plan"])
    repo = _get_repo(state)
    job_id = state["job_id"]

    result = configure_environment(plan, job_id=job_id, repo=repo)
    if result.success:
        return {"config_succeeded": True, "error_stage": None, "error_message": None}

    return {
        "config_succeeded": False,
        "error_stage": "configurator",
        "error_message": result.error_message or "Environment configuration failed.",
        "troubleshooting_tips": result.troubleshooting,
    }


def verification_agent_node(state: DevSetupState) -> DevSetupState:
    """Node 8: Compile/run starter programs and verify CLI/extension readiness."""
    plan = InstallationPlan.model_validate(state["plan"])
    repo = _get_repo(state)
    job_id = state["job_id"]

    repo.update_job_progress(
        job_id,
        progress_percent=85,
        current_step="Verifying installed tools and running sample checks",
    )
    results = verify_environment(plan, job_id=job_id, repo=repo)
    for res in results:
        repo.record_verification_result(job_id, res)
        level = "SUCCESS" if res.passed else "ERROR"
        msg = f"[{res.environment.upper()}] {res.check_name}: {'PASSED' if res.passed else 'FAILED'}"
        repo.append_job_log(job_id, "verifier", msg, level=level)
    all_passed = all(r.passed for r in results) if results else True

    tips = [r.troubleshooting for r in results if not r.passed and r.troubleshooting]
    err_msg = None if all_passed else "One or more verification checks failed."

    return {
        "verification_passed": all_passed,
        "verification_results": [r.model_dump(mode="json") for r in results],
        "error_stage": None if all_passed else "verifier",
        "error_message": err_msg,
        "troubleshooting_tips": tips,
    }


def error_handler_node(state: DevSetupState) -> DevSetupState:
    """Node 9: Handle installation/config/verification errors and prepare recovery guidance."""
    repo = _get_repo(state)
    job_id = state.get("job_id")
    plan_data = state.get("plan") or {}
    plan_id = plan_data.get("plan_id")

    retry_count = int(state.get("retry_count", 0))
    max_retries = int(state.get("max_retries", 1))
    stage = state.get("error_stage") or "unknown"
    error_message = state.get("error_message") or "An unexpected error occurred."
    tips = list(state.get("troubleshooting_tips") or [])

    if stage == "installer" and retry_count < max_retries:
        next_retry = retry_count + 1
        if job_id:
            repo.append_job_log(
                job_id,
                "error_handler",
                f"Retrying installation step (attempt {next_retry}/{max_retries}) after: {error_message}",
                level="WARNING",
            )
        return {"retry_count": next_retry, "retrying": True}

    if not tips:
        tips = [
            "Inspect logs/devsetup.log for full command output.",
            "Try opening a fresh Administrator PowerShell and re-scanning your environment.",
        ]

    if job_id:
        repo.record_error(
            job_id=job_id,
            plan_id=plan_id,
            stage=stage,
            error_message=error_message,
            troubleshooting="; ".join(tips),
        )
        repo.append_job_log(job_id, "error_handler", error_message, level="ERROR")

    return {"troubleshooting_tips": tips, "retrying": False}


def final_report_generator_node(state: DevSetupState) -> DevSetupState:
    """Node 10: Compile the final completion, rejection, or troubleshooting report."""
    plan = InstallationPlan.model_validate(state["plan"])
    approval_status = state.get("approval_status", plan.status)
    repo = _get_repo(state)
    job_id = state.get("job_id")

    if approval_status == "rejected":
        report = (
            f"Plan `{plan.plan_id}` was rejected before any changes were made.\n"
            f"Reason: {state.get('rejection_reason') or 'Rejected by user'}."
        )
        return {"final_report": report}

    ver_results = state.get("verification_results") or []
    passed_count = sum(1 for v in ver_results if v.get("passed"))
    total_ver = len(ver_results)
    install_ok = bool(state.get("install_succeeded", False))
    config_ok = bool(state.get("config_succeeded", False))
    ver_ok = bool(state.get("verification_passed", False))

    lines = [
        f"### DevSetup AI Summary (`{plan.plan_id}`)",
        f"- **Environments:** {', '.join(plan.environments)}",
        f"- **Workspace:** `{plan.project_workspace_dir}`",
        f"- **Installation:** {'Succeeded' if install_ok else 'Failed'}",
        f"- **Configuration:** {'Succeeded' if config_ok else 'Failed'}",
        f"- **Verification:** {passed_count}/{total_ver} checks passed",
    ]

    if ver_results:
        lines.append("\n#### Verification Checks")
        for item in ver_results:
            icon = "PASS" if item.get("passed") else "FAIL"
            lines.append(f"- **[{icon}]** {item.get('check_name')} (`{item.get('command')}`)")
            if item.get("output"):
                lines.append(f"  - Output: `{item['output']}`")
            if item.get("error") and not item.get("passed"):
                lines.append(f"  - Error: `{item['error']}`")

    tips = state.get("troubleshooting_tips") or []
    if tips and not (install_ok and config_ok and ver_ok):
        lines.append("\n#### Troubleshooting & Rollback Guidance")
        for tip in tips:
            lines.append(f"- {tip}")

    report = "\n".join(lines)

    if job_id:
        overall_ok = install_ok and config_ok and ver_ok
        repo.update_plan_status(plan.plan_id, "executed" if overall_ok else "failed")
        repo.update_job_progress(
            job_id,
            status="completed" if overall_ok else "failed",
            progress_percent=100,
            current_step="Completed" if overall_ok else "Completed with errors",
            error_summary=state.get("error_message"),
            troubleshooting_tips=tips,
            final_report=report,
            completed=True,
        )
        repo.append_job_log(
            job_id,
            "report",
            "Final report generated.",
            level="SUCCESS" if overall_ok else "WARNING",
        )

    return {"final_report": report}
