"""Backend orchestrator connecting REST API routes, SQLite, and LangGraph execution."""

from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.agent.graph import build_devsetup_graph
from app.agent.nodes import (
    environment_configurator_node,
    error_handler_node,
    final_report_generator_node,
    software_installer_node,
    verification_agent_node,
)
from app.agent.planner import (
    analyze_requirements,
    build_installation_plan,
    compute_plan_checksum,
)
from app.agent.state import DevSetupState
from app.core.catalog import SoftwareCatalog, get_catalog
from app.core.detection import scan_system
from app.database.repository import SetupRepository
from app.models.schemas import (
    AnalyzeResponse,
    ApprovalRequest,
    HistoryResponse,
    InstallationPlan,
    JobStatusResponse,
    PlanActionResponse,
    PlanRequest,
    RejectionRequest,
    SystemScanResult,
    VerificationResult,
)
from app.services.installer import is_plan_expired
from app.services.verifier import verify_environment

logger = logging.getLogger("devsetup.orchestrator")


class PlanConflictError(RuntimeError):
    """Raised when plan state prevents approval or rejection (e.g. already executed)."""


class PlanExpiredError(RuntimeError):
    """Raised when an installation plan has passed its TTL."""


class PlanIntegrityError(RuntimeError):
    """Raised when plan checksum does not match the stored plan."""


class SetupOrchestrator:
    """Thread-safe coordinator for scanning, planning, approval, and execution."""

    def __init__(
        self,
        repo: SetupRepository | None = None,
        catalog: SoftwareCatalog | None = None,
    ) -> None:
        self.repo = repo or SetupRepository()
        self.catalog = catalog or get_catalog()
        self._checkpointer = MemorySaver()
        self._graph = build_devsetup_graph(checkpointer=self._checkpointer)
        self._active_threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    def run_scan(self) -> SystemScanResult:
        scan = scan_system()
        self.repo.save_system_scan(scan)
        return scan

    def analyze_request(self, user_request: str) -> AnalyzeResponse:
        request_id = f"req_{uuid.uuid4().hex[:12]}"
        analysis = analyze_requirements(user_request)
        self.repo.save_user_request(request_id, analysis)
        return AnalyzeResponse(request_id=request_id, analysis=analysis)

    def create_plan(self, request: PlanRequest) -> InstallationPlan:
        scan = self.run_scan()

        analysis = None
        request_id: str | None = None
        if request.user_request and request.user_request.strip():
            analyzed = self.analyze_request(request.user_request.strip())
            analysis = analyzed.analysis
            request_id = analyzed.request_id

        plan = build_installation_plan(
            request,
            scan,
            analysis=analysis,
            request_id=request_id,
            catalog=self.catalog,
        )
        self.repo.save_plan(plan)

        # Also prime a LangGraph thread up to the `human_approval` interrupt
        initial_state: DevSetupState = {
            "user_request": request.user_request or "",
            "request_id": request_id or "",
            "explicit_environments": list(plan.environments),
            "include_vscode": request.include_vscode,
            "cpp_toolchain": request.cpp_toolchain,
            "pip_packages": list(request.pip_packages),
            "project_name": request.project_name,
            "project_dir": request.project_dir,
            "analysis": analysis.model_dump(mode="json") if analysis else {},
            "scan_result": scan.model_dump(mode="json"),
            "plan": plan.model_dump(mode="json"),
            "approval_status": "pending_approval",
            "db_path": str(self.repo.db_path) if self.repo.db_path else None,
            "max_retries": 1,
            "retry_count": 0,
        }
        try:
            self._graph.invoke(
                initial_state,
                config={"configurable": {"thread_id": plan.plan_id}},
            )
        except Exception as exc:
            # Planning already persisted to SQLite; graph thread priming is best-effort.
            logger.debug("Graph priming info for %s: %s", plan.plan_id, exc)

        return plan

    def get_plan(self, plan_id: str) -> InstallationPlan | None:
        plan = self.repo.get_plan(plan_id)
        if plan and plan.status == "pending_approval" and is_plan_expired(plan):
            plan = self.repo.update_plan_status(plan_id, "expired")
        return plan

    def approve_plan(self, plan_id: str, approval: ApprovalRequest) -> PlanActionResponse:
        plan = self.repo.get_plan(plan_id)
        if not plan:
            raise KeyError(f"Plan '{plan_id}' not found.")

        if plan.status != "pending_approval":
            raise PlanConflictError(
                f"Plan '{plan_id}' cannot be approved because its status is '{plan.status}'."
            )

        if is_plan_expired(plan):
            self.repo.update_plan_status(plan_id, "expired")
            raise PlanExpiredError(
                f"Plan '{plan_id}' expired at {plan.expires_at.isoformat()}. Please generate a new plan."
            )

        computed_checksum = compute_plan_checksum(plan)
        if plan.plan_checksum != computed_checksum:
            raise PlanIntegrityError(
                f"Stored plan '{plan_id}' failed integrity checksum validation."
            )
        if approval.expected_checksum and approval.expected_checksum != plan.plan_checksum:
            raise PlanIntegrityError(
                "Submitted approval checksum does not match the stored plan."
            )

        approved_plan = self.repo.update_plan_status(
            plan_id,
            "approved",
            approved_by=approval.approved_by,
        )
        assert approved_plan is not None

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        self.repo.create_job(job_id, plan_id)
        self.repo.append_job_log(
            job_id,
            "approval",
            f"Plan '{plan_id}' approved by '{approval.approved_by}'. Checksum verified.",
            level="SUCCESS",
        )

        if approval.execute_now:
            worker = threading.Thread(
                target=self._execute_approved_plan_worker,
                args=(approved_plan, job_id, approval.approved_by),
                daemon=True,
            )
            with self._lock:
                self._active_threads[job_id] = worker
            worker.start()
        else:
            self._execute_approved_plan_worker(approved_plan, job_id, approval.approved_by)

        return PlanActionResponse(
            plan_id=plan_id,
            status="approved",
            message="Plan approved and execution started.",
            job_id=job_id,
            plan=approved_plan,
        )

    def _execute_approved_plan_worker(
        self,
        plan: InstallationPlan,
        job_id: str,
        approved_by: str,
    ) -> None:
        """Run the post-approval pipeline (installer -> configurator -> verifier -> report)."""
        try:
            self.repo.update_job_progress(
                job_id,
                status="running",
                progress_percent=5,
                current_step="Starting approved installation workflow",
            )

            state: DevSetupState = {
                "plan": plan.model_dump(mode="json"),
                "approval_status": "approved",
                "approved_by": approved_by,
                "job_id": job_id,
                "db_path": str(self.repo.db_path) if self.repo.db_path else None,
                "retry_count": 0,
                "max_retries": 1,
                "retrying": False,
            }

            # Execute Installer with 1 retry via Error Handler on transient failure
            while True:
                state.update(software_installer_node(state))
                if state.get("install_succeeded"):
                    break
                state.update(error_handler_node(state))
                if not state.get("retrying"):
                    state.update(final_report_generator_node(state))
                    return

            # Execute Environment Configurator
            state.update(environment_configurator_node(state))
            if not state.get("config_succeeded"):
                state.update(error_handler_node(state))
                state.update(final_report_generator_node(state))
                return

            # Execute Verification Agent
            state.update(verification_agent_node(state))
            if not state.get("verification_passed"):
                state.update(error_handler_node(state))

            state.update(final_report_generator_node(state))

            # Resume in-memory graph thread cleanly if present
            try:
                self._graph.invoke(
                    Command(resume={"approved": True, "approved_by": approved_by}),
                    config={"configurable": {"thread_id": plan.plan_id}},
                )
            except Exception:
                pass

        except Exception as exc:
            logger.exception("Unhandled error in worker for job %s", job_id)
            self.repo.record_error(
                job_id=job_id,
                plan_id=plan.plan_id,
                stage="orchestrator",
                error_message=str(exc),
                troubleshooting="Inspect logs/devsetup.log for stack trace details.",
            )
            self.repo.append_job_log(job_id, "orchestrator", f"Unexpected error: {exc}", level="ERROR")
            self.repo.update_plan_status(plan.plan_id, "failed")
            self.repo.update_job_progress(
                job_id,
                status="failed",
                progress_percent=100,
                current_step="Failed",
                error_summary=str(exc),
                completed=True,
            )

    def reject_plan(self, plan_id: str, rejection: RejectionRequest) -> PlanActionResponse:
        plan = self.repo.get_plan(plan_id)
        if not plan:
            raise KeyError(f"Plan '{plan_id}' not found.")

        if plan.status != "pending_approval":
            raise PlanConflictError(
                f"Plan '{plan_id}' cannot be rejected because its status is '{plan.status}'."
            )

        rejected = self.repo.update_plan_status(
            plan_id,
            "rejected",
            rejection_reason=rejection.reason,
        )
        assert rejected is not None

        try:
            self._graph.invoke(
                Command(resume={"approved": False, "reason": rejection.reason}),
                config={"configurable": {"thread_id": plan_id}},
            )
        except Exception:
            pass

        return PlanActionResponse(
            plan_id=plan_id,
            status="rejected",
            message=f"Plan rejected: {rejection.reason}",
            job_id=None,
            plan=rejected,
        )

    def get_job_status(self, job_id: str) -> JobStatusResponse | None:
        return self.repo.get_job(job_id)

    def get_history(self, limit: int = 30) -> HistoryResponse:
        entries, sw_events, errors = self.repo.get_history(limit=limit)
        return HistoryResponse(
            total=len(entries),
            items=entries,
            recent_software_events=sw_events,
            recent_errors=errors,
        )

    def reverify_plan_workspace(self, plan_id: str) -> list[VerificationResult]:
        plan = self.repo.get_plan(plan_id)
        if not plan:
            raise KeyError(f"Plan '{plan_id}' not found.")
        return verify_environment(plan)
