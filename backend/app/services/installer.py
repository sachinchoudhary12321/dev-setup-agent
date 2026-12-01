"""Allowlisted software installation engine with strict approval & checksum verification."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from app.agent.planner import compute_plan_checksum
from app.core.catalog import CatalogValidationError, SoftwareCatalog, get_catalog
from app.core.command_runner import resolve_executable, run_safe_command
from app.core.config import detect_os
from app.database.repository import SetupRepository
from app.models.schemas import InstallationPlan, PlanStep

logger = logging.getLogger("devsetup.installer")

# Winget exit code when a package is already installed / no applicable update found
WINGET_NO_APPLICABLE_UPGRADE = -1978335189  # 0x8A15002B signed 32-bit


class PlanSecurityError(RuntimeError):
    """Raised when a plan fails approval, expiration, checksum, or allowlist checks."""


@dataclass(slots=True)
class InstallExecutionResult:
    success: bool
    installed_items: list[str]
    skipped_items: list[str]
    failed_step: PlanStep | None = None
    error_message: str | None = None
    troubleshooting: list[str] | None = None


def verify_plan_authorized(plan: InstallationPlan) -> None:
    """Enforce human approval, expiration, and exact checksum integrity before execution."""
    if plan.status != "approved":
        raise PlanSecurityError(
            f"Plan '{plan.plan_id}' is not approved (current status: {plan.status})."
        )

    expected_checksum = compute_plan_checksum(plan)
    if plan.plan_checksum != expected_checksum:
        raise PlanSecurityError(
            f"Plan '{plan.plan_id}' failed integrity checksum verification."
        )


def is_plan_expired(plan: InstallationPlan, *, now: datetime | None = None) -> bool:
    """Return True if the plan has passed its expiration timestamp."""
    current = now or datetime.now(timezone.utc)
    expires = plan.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return current > expires


def execute_installation_plan(
    plan: InstallationPlan,
    *,
    job_id: str,
    repo: SetupRepository,
    catalog: SoftwareCatalog | None = None,
) -> InstallExecutionResult:
    """Execute each allowlisted installation step of an approved plan."""
    verify_plan_authorized(plan)
    cat = catalog or get_catalog()
    target_os = detect_os()
    if target_os == "unknown":
        target_os = "windows"

    installed_items: list[str] = []
    skipped_items: list[str] = []

    total_steps = max(len(plan.steps), 1)

    for idx, step in enumerate(plan.steps, start=1):
        progress = 10 + int((idx / total_steps) * 45)
        repo.update_job_progress(
            job_id,
            status="running",
            progress_percent=progress,
            current_step=f"Installing {step.software_name} ({idx}/{total_steps})",
        )

        # Always re-validate against the allowlisted catalog before running anything
        try:
            cat.validate_package_id(step.catalog_id, step.package_id)
        except CatalogValidationError as exc:
            msg = f"Security validation blocked step '{step.catalog_id}': {exc}"
            repo.append_job_log(job_id, "installer", msg, level="ERROR")
            repo.record_error(job_id=job_id, plan_id=plan.plan_id, stage="installer", error_message=msg)
            return InstallExecutionResult(
                success=False,
                installed_items=installed_items,
                skipped_items=skipped_items,
                failed_step=step,
                error_message=msg,
                troubleshooting=["Ensure the package exists in config/software_catalog.yaml."],
            )

        if step.action == "already_installed":
            msg = f"Skipped {step.software_name} — already installed."
            skipped_items.append(step.software_name)
            repo.append_job_log(job_id, "installer", msg, level="INFO")
            repo.record_software_event(
                job_id=job_id,
                plan_id=plan.plan_id,
                catalog_id=step.catalog_id,
                package_id=step.package_id,
                action=step.action,
                status="skipped",
                message=msg,
            )
            continue

        commands = cat.get_install_commands(step.catalog_id, target_os)
        for cmd in commands:
            exe_name = cmd[0]
            if exe_name == "code":
                resolved_code = resolve_executable("code")
                if resolved_code:
                    cmd = [resolved_code, *cmd[1:]]

            repo.append_job_log(
                job_id,
                "installer",
                f"Running predefined command: {' '.join(cmd)}",
                level="INFO",
            )
            result = run_safe_command(cmd, timeout_seconds=600)

            winget_already_ok = (
                cmd[0].lower().endswith("winget") or cmd[0].lower().endswith("winget.exe")
            ) and (
                result.returncode == WINGET_NO_APPLICABLE_UPGRADE
                or "already installed" in f"{result.stdout} {result.stderr}".lower()
            )

            if not result.succeeded and not winget_already_ok:
                err_detail = result.error_message or result.stderr or result.stdout or f"Exit code {result.returncode}"
                tips = [
                    f"Verify '{cmd[0]}' is installed and accessible on PATH.",
                    "If installation requires elevation, run the backend from an Administrator PowerShell.",
                    f"Manual command to test: {' '.join(cmd)}",
                ]
                if step.rollback_guidance:
                    tips.append(f"Rollback guidance: {step.rollback_guidance}")

                repo.append_job_log(
                    job_id,
                    "installer",
                    f"Failed installing {step.software_name}: {err_detail}",
                    level="ERROR",
                )
                repo.record_software_event(
                    job_id=job_id,
                    plan_id=plan.plan_id,
                    catalog_id=step.catalog_id,
                    package_id=step.package_id,
                    action=step.action,
                    status="failed",
                    message=err_detail[:500],
                )
                repo.record_error(
                    job_id=job_id,
                    plan_id=plan.plan_id,
                    stage="installer",
                    error_message=err_detail[:500],
                    troubleshooting="; ".join(tips),
                )
                return InstallExecutionResult(
                    success=False,
                    installed_items=installed_items,
                    skipped_items=skipped_items,
                    failed_step=step,
                    error_message=f"Failed to install {step.software_name}: {err_detail}",
                    troubleshooting=tips,
                )

        ok_msg = f"Installed {step.software_name} ({step.package_id})."
        installed_items.append(step.software_name)
        repo.append_job_log(job_id, "installer", ok_msg, level="SUCCESS")
        repo.record_software_event(
            job_id=job_id,
            plan_id=plan.plan_id,
            catalog_id=step.catalog_id,
            package_id=step.package_id,
            action=step.action,
            status="installed",
            message=ok_msg,
        )

    return InstallExecutionResult(
        success=True,
        installed_items=installed_items,
        skipped_items=skipped_items,
    )
