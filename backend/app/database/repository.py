"""SQLite repository for DevSetup AI persistence and audit history.

SECURITY: API keys and secrets are never persisted to SQLite.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database.db import get_connection, init_db
from app.models.schemas import (
    ExecutionLogEntry,
    HistoryEntry,
    InstallationPlan,
    JobStatus,
    JobStatusResponse,
    PlanStatus,
    RequirementAnalysis,
    SystemScanResult,
    VerificationResult,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SetupRepository:
    """Data-access layer over SQLite tables."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path
        init_db(self.db_path)

    def check_health(self) -> bool:
        """Verify SQLite database connectivity."""
        try:
            with get_connection(self.db_path) as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Requests & Scans
    # ------------------------------------------------------------------
    def save_user_request(self, request_id: str, analysis: RequirementAnalysis) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO user_requests (request_id, raw_request, analysis_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (request_id, analysis.raw_request, analysis.model_dump_json(), _utc_now_iso()),
            )

    def save_system_scan(self, scan: SystemScanResult) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO system_scans (scan_id, scanned_at, os_name, scan_json)
                VALUES (?, ?, ?, ?)
                """,
                (scan.scan_id, scan.scanned_at.isoformat(), scan.os_name, scan.model_dump_json()),
            )

    def get_latest_scan(self) -> SystemScanResult | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT scan_json FROM system_scans ORDER BY scanned_at DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        return SystemScanResult.model_validate_json(row["scan_json"])

    # ------------------------------------------------------------------
    # Plans & Approval State
    # ------------------------------------------------------------------
    def save_plan(self, plan: InstallationPlan) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO installation_plans (
                    plan_id, request_id, scan_id, status, summary,
                    plan_checksum, plan_json, created_at, expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan.plan_id,
                    plan.request_id,
                    plan.scan_id,
                    plan.status,
                    plan.summary,
                    plan.plan_checksum,
                    plan.model_dump_json(),
                    plan.created_at.isoformat(),
                    plan.expires_at.isoformat(),
                ),
            )

    def get_plan(self, plan_id: str) -> InstallationPlan | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT plan_json, status, rejection_reason
                FROM installation_plans
                WHERE plan_id = ?
                """,
                (plan_id,),
            ).fetchone()
        if not row:
            return None
        plan = InstallationPlan.model_validate_json(row["plan_json"])
        plan.status = row["status"]
        plan.rejection_reason = row["rejection_reason"]
        return plan

    def update_plan_status(
        self,
        plan_id: str,
        status: PlanStatus,
        *,
        approved_by: str | None = None,
        rejection_reason: str | None = None,
    ) -> InstallationPlan | None:
        plan = self.get_plan(plan_id)
        if not plan:
            return None

        plan.status = status
        if rejection_reason is not None:
            plan.rejection_reason = rejection_reason

        now_iso = _utc_now_iso()
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                UPDATE installation_plans
                SET status = ?,
                    plan_json = ?,
                    approved_at = CASE WHEN ? = 'approved' THEN ? ELSE approved_at END,
                    approved_by = COALESCE(?, approved_by),
                    rejected_at = CASE WHEN ? = 'rejected' THEN ? ELSE rejected_at END,
                    rejection_reason = COALESCE(?, rejection_reason)
                WHERE plan_id = ?
                """,
                (
                    status,
                    plan.model_dump_json(),
                    status,
                    now_iso,
                    approved_by,
                    status,
                    now_iso,
                    rejection_reason,
                    plan_id,
                ),
            )
        return plan

    # ------------------------------------------------------------------
    # Jobs, Logs, Verification & History
    # ------------------------------------------------------------------
    def create_job(self, job_id: str, plan_id: str) -> JobStatusResponse:
        now = datetime.now(timezone.utc)
        job = JobStatusResponse(
            job_id=job_id,
            plan_id=plan_id,
            status="queued",
            progress_percent=0,
            current_step="Queued for execution",
            started_at=now,
        )
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO installation_jobs (
                    job_id, plan_id, status, progress_percent, current_step, started_at, logs_json
                )
                VALUES (?, ?, ?, ?, ?, ?, '[]')
                """,
                (job_id, plan_id, job.status, 0, job.current_step, now.isoformat()),
            )
        return job

    def append_job_log(
        self,
        job_id: str,
        stage: str,
        message: str,
        level: str = "INFO",
    ) -> None:
        entry = ExecutionLogEntry(
            timestamp=datetime.now(timezone.utc),
            stage=stage,
            level=level,  # type: ignore[arg-type]
            message=message,
        )
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT logs_json FROM installation_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if not row:
                return
            logs = json.loads(row["logs_json"])
            logs.append(entry.model_dump(mode="json"))
            conn.execute(
                "UPDATE installation_jobs SET logs_json = ? WHERE job_id = ?",
                (json.dumps(logs), job_id),
            )

    def update_job_progress(
        self,
        job_id: str,
        *,
        status: JobStatus | None = None,
        progress_percent: int | None = None,
        current_step: str | None = None,
        error_summary: str | None = None,
        troubleshooting_tips: list[str] | None = None,
        final_report: str | None = None,
        completed: bool = False,
    ) -> None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM installation_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if not row:
                return

            new_status = status or row["status"]
            new_progress = progress_percent if progress_percent is not None else row["progress_percent"]
            new_step = current_step or row["current_step"]
            new_err = error_summary if error_summary is not None else row["error_summary"]
            new_tips = (
                json.dumps(troubleshooting_tips)
                if troubleshooting_tips is not None
                else row["troubleshooting_json"]
            )
            new_report = final_report if final_report is not None else row["final_report"]
            completed_at = _utc_now_iso() if completed else row["completed_at"]

            conn.execute(
                """
                UPDATE installation_jobs
                SET status = ?,
                    progress_percent = ?,
                    current_step = ?,
                    error_summary = ?,
                    troubleshooting_json = ?,
                    final_report = ?,
                    completed_at = ?
                WHERE job_id = ?
                """,
                (
                    new_status,
                    new_progress,
                    new_step,
                    new_err,
                    new_tips,
                    new_report,
                    completed_at,
                    job_id,
                ),
            )

    def get_job(self, job_id: str) -> JobStatusResponse | None:
        with get_connection(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM installation_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if not row:
                return None

            ver_rows = conn.execute(
                "SELECT * FROM verification_results WHERE job_id = ? ORDER BY id ASC",
                (job_id,),
            ).fetchall()

        logs = [ExecutionLogEntry.model_validate(item) for item in json.loads(row["logs_json"])]
        tips = json.loads(row["troubleshooting_json"] or "[]")
        verifications = [
            VerificationResult(
                environment=vr["environment"],
                check_name=vr["check_name"],
                passed=bool(vr["passed"]),
                command=vr["command"],
                output=vr["output"],
                error=vr["error"],
                troubleshooting=vr["troubleshooting"],
            )
            for vr in ver_rows
        ]
        return JobStatusResponse(
            job_id=row["job_id"],
            plan_id=row["plan_id"],
            status=row["status"],
            progress_percent=row["progress_percent"],
            current_step=row["current_step"],
            started_at=datetime.fromisoformat(row["started_at"]) if row["started_at"] else None,
            completed_at=datetime.fromisoformat(row["completed_at"]) if row["completed_at"] else None,
            logs=logs,
            verification_results=verifications,
            error_summary=row["error_summary"],
            troubleshooting_tips=tips,
            final_report=row["final_report"],
        )

    def record_software_event(
        self,
        *,
        job_id: str,
        plan_id: str,
        catalog_id: str,
        package_id: str,
        action: str,
        status: str,
        message: str,
    ) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO software_history (
                    job_id, plan_id, catalog_id, package_id, action, status, message, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_id, plan_id, catalog_id, package_id, action, status, message, _utc_now_iso()),
            )

    def record_error(
        self,
        *,
        stage: str,
        error_message: str,
        job_id: str | None = None,
        plan_id: str | None = None,
        troubleshooting: str | None = None,
    ) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO error_logs (job_id, plan_id, stage, error_message, troubleshooting, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, plan_id, stage, error_message, troubleshooting, _utc_now_iso()),
            )

    def record_verification_result(self, job_id: str, result: VerificationResult) -> None:
        with get_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO verification_results (
                    job_id, environment, check_name, passed, command, output, error, troubleshooting, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    result.environment,
                    result.check_name,
                    1 if result.passed else 0,
                    result.command,
                    result.output,
                    result.error,
                    result.troubleshooting,
                    _utc_now_iso(),
                ),
            )

    def get_history(self, limit: int = 30) -> tuple[list[HistoryEntry], list[dict[str, Any]], list[dict[str, Any]]]:
        with get_connection(self.db_path) as conn:
            plan_rows = conn.execute(
                """
                SELECT p.plan_id, p.created_at, p.status, p.summary, p.plan_json,
                       j.job_id, j.status AS job_status
                FROM installation_plans p
                LEFT JOIN installation_jobs j ON j.plan_id = p.plan_id
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

            sw_rows = conn.execute(
                """
                SELECT job_id, plan_id, catalog_id, package_id, action, status, message, created_at
                FROM software_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

            err_rows = conn.execute(
                """
                SELECT job_id, plan_id, stage, error_message, troubleshooting, created_at
                FROM error_logs
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        entries: list[HistoryEntry] = []
        for row in plan_rows:
            plan = InstallationPlan.model_validate_json(row["plan_json"])
            entries.append(
                HistoryEntry(
                    plan_id=row["plan_id"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                    status=row["status"],
                    summary=row["summary"],
                    environments=list(plan.environments),
                    job_id=row["job_id"],
                    job_status=row["job_status"],
                    total_estimated_disk_mb=plan.total_estimated_disk_mb,
                )
            )

        return (
            entries,
            [dict(r) for r in sw_rows],
            [dict(r) for r in err_rows],
        )
