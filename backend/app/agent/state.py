"""LangGraph state definition for the DevSetup AI workflow."""

from __future__ import annotations

from typing import Any, Literal, TypedDict


class DevSetupState(TypedDict, total=False):
    """Shared state passed across all 10 DevSetup AI LangGraph nodes."""

    # Input & Request Tracking
    user_request: str
    request_id: str
    explicit_environments: list[str]
    include_vscode: bool
    cpp_toolchain: str
    pip_packages: list[str]
    project_name: str | None
    project_dir: str | None

    # Analysis, Scan, Dependencies & Plan (JSON-serializable dicts)
    analysis: dict[str, Any]
    scan_result: dict[str, Any]
    resolved_catalog_ids: list[str]
    missing_catalog_ids: list[str]
    plan: dict[str, Any]

    # Human-in-the-loop Approval
    approval_status: Literal["pending_approval", "approved", "rejected"]
    approved_by: str
    rejection_reason: str

    # Execution, Configuration, Verification & Recovery
    job_id: str
    db_path: str | None
    install_succeeded: bool
    config_succeeded: bool
    verification_passed: bool
    verification_results: list[dict[str, Any]]
    error_stage: str | None
    error_message: str | None
    troubleshooting_tips: list[str]
    retry_count: int
    max_retries: int
    retrying: bool

    # Final Output
    final_report: str
