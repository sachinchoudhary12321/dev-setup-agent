"""Pydantic schemas for DevSetup AI domain models, agent I/O, and REST APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

EnvironmentType = Literal["python", "java", "cpp", "vscode"]
CppToolchainType = Literal["gcc", "clang", "msvc"]
PlanStatus = Literal["pending_approval", "approved", "rejected", "expired", "executed", "failed"]
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
StepActionType = Literal["install_package", "install_extension", "already_installed"]


# ---------------------------------------------------------------------------
# Health & Catalog
# ---------------------------------------------------------------------------
class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"] = "ok"
    app_name: str
    app_version: str
    target_os: str
    groq_model: str
    groq_api_key_configured: bool
    database_connected: bool
    catalog_loaded: bool


class ErrorResponse(BaseModel):
    error: str
    detail: str
    code: str


class CatalogPackageSchema(BaseModel):
    id: str
    name: str
    category: str
    description: str
    package_manager: str
    package_id: str
    source: str
    version: str
    estimated_disk_mb: int = Field(ge=0)
    requires_admin: bool = False
    dependencies: list[str] = Field(default_factory=list)
    install_commands: dict[str, list[list[str]]] = Field(default_factory=dict)
    verify_commands: dict[str, list[list[str]]] = Field(default_factory=dict)
    rollback_guidance: str = ""


class EnvironmentProfileSchema(BaseModel):
    display_name: str
    description: str
    required_packages: list[str]
    ide_packages: list[str]
    default_project_name: str
    default_pip_packages: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# System Scanner
# ---------------------------------------------------------------------------
class SoftwareDetectionItem(BaseModel):
    key: str
    name: str
    category: str
    installed: bool
    version: str | None = None
    executable_path: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class SystemScanResult(BaseModel):
    scan_id: str
    scanned_at: datetime
    os_name: str
    os_release: str
    architecture: str
    is_admin: bool = False
    disk_free_gb: float = Field(ge=0.0)
    winget_available: bool = False
    winget_version: str | None = None
    vscode_cli_available: bool = False
    vscode_extensions: list[str] = Field(default_factory=list)
    java_home: str | None = None
    cpp_compilers_detected: list[str] = Field(default_factory=list)
    items: list[SoftwareDetectionItem] = Field(default_factory=list)
    installed_count: int = 0
    missing_count: int = 0


# ---------------------------------------------------------------------------
# Requirement Analysis
# ---------------------------------------------------------------------------
class AnalyzeRequest(BaseModel):
    user_request: str = Field(min_length=2, max_length=2000)


class RequirementAnalysis(BaseModel):
    raw_request: str
    environments: list[EnvironmentType] = Field(default_factory=list)
    include_vscode: bool = True
    cpp_toolchain: CppToolchainType = "gcc"
    pip_packages: list[str] = Field(default_factory=list)
    project_name: str | None = None
    project_dir: str | None = None
    summary: str = ""
    analysis_source: Literal["groq_llm", "deterministic_fallback"] = "deterministic_fallback"
    warnings: list[str] = Field(default_factory=list)


class AnalyzeResponse(BaseModel):
    request_id: str
    analysis: RequirementAnalysis


# ---------------------------------------------------------------------------
# Installation Planning & Human Approval
# ---------------------------------------------------------------------------
class PlanRequest(BaseModel):
    user_request: str | None = Field(default=None, max_length=2000)
    environments: list[EnvironmentType] = Field(default_factory=list)
    include_vscode: bool = True
    cpp_toolchain: CppToolchainType = "gcc"
    pip_packages: list[str] = Field(default_factory=list)
    project_name: str | None = None
    project_dir: str | None = None
    configure_system_env: bool = True


class PlanStep(BaseModel):
    step_number: int
    catalog_id: str
    software_name: str
    version: str
    package_id: str
    source: str
    package_manager: str
    action: StepActionType
    estimated_disk_mb: int = Field(ge=0)
    requires_admin: bool = False
    command_preview: str
    rollback_guidance: str


class ConfigAction(BaseModel):
    action_id: str
    environment: EnvironmentType
    title: str
    description: str
    target_path: str | None = None
    requires_admin: bool = False


class InstallationPlan(BaseModel):
    plan_id: str
    request_id: str | None = None
    scan_id: str
    created_at: datetime
    expires_at: datetime
    status: PlanStatus = "pending_approval"
    summary: str
    environments: list[EnvironmentType]
    project_workspace_dir: str
    steps: list[PlanStep] = Field(default_factory=list)
    config_actions: list[ConfigAction] = Field(default_factory=list)
    verification_checks: list[str] = Field(default_factory=list)
    total_estimated_disk_mb: int = Field(ge=0)
    requires_admin: bool = False
    already_satisfied_items: list[str] = Field(default_factory=list)
    rollback_guidance: list[str] = Field(default_factory=list)
    plan_checksum: str
    rejection_reason: str | None = None


class ApprovalRequest(BaseModel):
    approved_by: str = Field(default="local_user", min_length=1, max_length=100)
    expected_checksum: str | None = None
    execute_now: bool = True


class RejectionRequest(BaseModel):
    reason: str = Field(default="Rejected by user", max_length=500)


class PlanActionResponse(BaseModel):
    plan_id: str
    status: PlanStatus
    message: str
    job_id: str | None = None
    plan: InstallationPlan


# ---------------------------------------------------------------------------
# Execution, Verification & History
# ---------------------------------------------------------------------------
class ExecutionLogEntry(BaseModel):
    timestamp: datetime
    stage: str
    level: Literal["INFO", "WARNING", "ERROR", "SUCCESS"] = "INFO"
    message: str


class VerificationResult(BaseModel):
    environment: EnvironmentType
    check_name: str
    passed: bool
    command: str
    output: str = ""
    error: str = ""
    troubleshooting: str = ""


class JobStatusResponse(BaseModel):
    job_id: str
    plan_id: str
    status: JobStatus
    progress_percent: int = Field(ge=0, le=100)
    current_step: str
    started_at: datetime | None = None
    completed_at: datetime | None = None
    logs: list[ExecutionLogEntry] = Field(default_factory=list)
    verification_results: list[VerificationResult] = Field(default_factory=list)
    error_summary: str | None = None
    troubleshooting_tips: list[str] = Field(default_factory=list)
    final_report: str | None = None


class HistoryEntry(BaseModel):
    plan_id: str
    created_at: datetime
    status: PlanStatus
    summary: str
    environments: list[str]
    job_id: str | None = None
    job_status: JobStatus | None = None
    total_estimated_disk_mb: int = 0


class HistoryResponse(BaseModel):
    total: int
    items: list[HistoryEntry] = Field(default_factory=list)
    recent_software_events: list[dict[str, Any]] = Field(default_factory=list)
    recent_errors: list[dict[str, Any]] = Field(default_factory=list)
