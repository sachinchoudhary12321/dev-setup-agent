"""Unit tests for planning, pip sanitization, and human-approval security invariants."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.planner import (
    _deterministic_analyze,
    build_installation_plan,
    compute_plan_checksum,
    sanitize_pip_packages,
)
from app.models.schemas import PlanRequest, SoftwareDetectionItem, SystemScanResult
from app.services.installer import PlanSecurityError, is_plan_expired, verify_plan_authorized


def _make_scan(*, python_installed: bool = True, vscode_installed: bool = False) -> SystemScanResult:
    items = [
        SoftwareDetectionItem(key="python", name="Python", category="runtime", installed=python_installed),
        SoftwareDetectionItem(key="jdk", name="Java JDK", category="runtime", installed=False),
        SoftwareDetectionItem(key="cpp", name="C++", category="compiler", installed=False),
        SoftwareDetectionItem(key="vscode", name="VS Code", category="ide", installed=vscode_installed),
        SoftwareDetectionItem(key="vscode_ext_python", name="Py Ext", category="extension", installed=False),
    ]
    return SystemScanResult(
        scan_id="scan_test123",
        scanned_at=datetime.now(timezone.utc),
        os_name="windows",
        os_release="11",
        architecture="AMD64",
        disk_free_gb=50.0,
        items=items,
        installed_count=sum(1 for i in items if i.installed),
        missing_count=sum(1 for i in items if not i.installed),
    )


def test_sanitize_pip_packages_blocks_shell_injection() -> None:
    cleaned = sanitize_pip_packages(["requests>=2.31", "pytest; rm -rf /", "flask && calc.exe", "numpy"])
    assert cleaned == ["requests>=2.31", "numpy"]


def test_deterministic_analysis_parses_python_and_vscode() -> None:
    analysis = _deterministic_analyze("I want to start Python development using VS Code with fastapi")
    assert "python" in analysis.environments
    assert "vscode" in analysis.environments
    assert "fastapi" in analysis.pip_packages


def test_plan_marks_installed_and_enforces_security(tmp_path: Path) -> None:
    scan = _make_scan(python_installed=True, vscode_installed=False)
    plan = build_installation_plan(
        PlanRequest(
            environments=["python", "vscode"],
            pip_packages=["requests"],
            project_name="demo-proj",
            project_dir=str(tmp_path),
        ),
        scan,
    )

    step_by_id = {s.catalog_id: s for s in plan.steps}
    assert step_by_id["python"].action == "already_installed"
    assert step_by_id["vscode"].action == "install_package"
    assert step_by_id["vscode_ext_python"].action == "install_extension"
    assert plan.plan_checksum == compute_plan_checksum(plan)

    # Cannot execute while pending approval
    with pytest.raises(PlanSecurityError):
        verify_plan_authorized(plan)

    # Approve plan -> valid
    plan.status = "approved"
    verify_plan_authorized(plan)

    # Tampered workspace path -> checksum mismatch
    plan.project_workspace_dir = str(tmp_path / "tampered")
    with pytest.raises(PlanSecurityError):
        verify_plan_authorized(plan)


def test_plan_expiration_detection(tmp_path: Path) -> None:
    scan = _make_scan()
    plan = build_installation_plan(
        PlanRequest(environments=["python"], project_dir=str(tmp_path)),
        scan,
    )
    assert is_plan_expired(plan) is False
    plan.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert is_plan_expired(plan) is True
