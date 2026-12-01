"""FastAPI REST endpoints for DevSetup AI."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.catalog import get_catalog
from app.models.schemas import (
    AnalyzeRequest,
    AnalyzeResponse,
    ApprovalRequest,
    CatalogPackageSchema,
    HistoryResponse,
    InstallationPlan,
    JobStatusResponse,
    PlanActionResponse,
    PlanRequest,
    RejectionRequest,
    SystemScanResult,
    VerificationResult,
)
from app.services.orchestrator import (
    PlanConflictError,
    PlanExpiredError,
    PlanIntegrityError,
    SetupOrchestrator,
)

router = APIRouter(prefix="/setup", tags=["setup"])

_orchestrator_instance: SetupOrchestrator | None = None


def get_orchestrator() -> SetupOrchestrator:
    global _orchestrator_instance
    if _orchestrator_instance is None:
        _orchestrator_instance = SetupOrchestrator()
    return _orchestrator_instance


@router.get("/catalog", response_model=list[CatalogPackageSchema])
def list_catalog_packages() -> list[CatalogPackageSchema]:
    """Return all allowlisted packages and extensions from the catalog."""
    return get_catalog().list_packages()


@router.get("/scan", response_model=SystemScanResult)
def scan_environment(
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> SystemScanResult:
    """Inspect the local machine for installed and missing development tools."""
    return orchestrator.run_scan()


@router.post("/analyze", response_model=AnalyzeResponse)
def analyze_user_request(
    payload: AnalyzeRequest,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> AnalyzeResponse:
    """Analyze natural-language setup requirements using Groq LLM (with fallback)."""
    return orchestrator.analyze_request(payload.user_request)


@router.post("/plan", response_model=InstallationPlan, status_code=status.HTTP_201_CREATED)
def generate_installation_plan(
    payload: PlanRequest,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> InstallationPlan:
    """Generate a time-limited, allowlisted installation plan requiring approval."""
    if not payload.environments and not (payload.user_request and payload.user_request.strip()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide either a natural-language `user_request` or at least one target environment.",
        )
    return orchestrator.create_plan(payload)


@router.get("/plan/{plan_id}", response_model=InstallationPlan)
def get_installation_plan(
    plan_id: str,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> InstallationPlan:
    """Retrieve a stored installation plan by ID."""
    plan = orchestrator.get_plan(plan_id)
    if not plan:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Plan '{plan_id}' was not found.",
        )
    return plan


@router.post("/approve/{plan_id}", response_model=PlanActionResponse)
def approve_installation_plan(
    plan_id: str,
    payload: ApprovalRequest | None = None,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> PlanActionResponse:
    """Approve a pending plan and execute its allowlisted steps."""
    approval = payload or ApprovalRequest()
    try:
        return orchestrator.approve_plan(plan_id, approval)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PlanExpiredError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except (PlanConflictError, PlanIntegrityError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.post("/reject/{plan_id}", response_model=PlanActionResponse)
def reject_installation_plan(
    plan_id: str,
    payload: RejectionRequest | None = None,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> PlanActionResponse:
    """Reject a pending installation plan without executing any commands."""
    rejection = payload or RejectionRequest()
    try:
        return orchestrator.reject_plan(plan_id, rejection)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PlanConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.get("/status/{job_id}", response_model=JobStatusResponse)
def get_job_status(
    job_id: str,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> JobStatusResponse:
    """Get real-time execution progress, logs, and verification results for a job."""
    job = orchestrator.get_job_status(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job '{job_id}' was not found.",
        )
    return job


@router.get("/history", response_model=HistoryResponse)
def get_setup_history(
    limit: int = Query(default=30, ge=1, le=200),
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> HistoryResponse:
    """Retrieve historical plans, software installations, and error logs."""
    return orchestrator.get_history(limit=limit)


@router.post("/verify/{plan_id}", response_model=list[VerificationResult])
def verify_plan_environment(
    plan_id: str,
    orchestrator: SetupOrchestrator = Depends(get_orchestrator),
) -> list[VerificationResult]:
    """Re-run read-only/sample verification checks for an existing plan workspace."""
    try:
        return orchestrator.reverify_plan_workspace(plan_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
