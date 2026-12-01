"""End-to-end REST API tests using FastAPI TestClient and isolated SQLite DB."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.routes.setup import get_orchestrator
from app.database.repository import SetupRepository
from app.main import create_app
from app.models.schemas import SoftwareDetectionItem, SystemScanResult, VerificationResult
from app.services.configurator import ConfigurationResult
from app.services.installer import InstallExecutionResult
from app.services.orchestrator import SetupOrchestrator


def _fake_scan() -> SystemScanResult:
    items = [
        SoftwareDetectionItem(key="python", name="Python", category="runtime", installed=True, version="3.13.3"),
        SoftwareDetectionItem(key="jdk", name="Java JDK", category="runtime", installed=False),
        SoftwareDetectionItem(key="cpp", name="C++", category="compiler", installed=False),
        SoftwareDetectionItem(key="vscode", name="VS Code", category="ide", installed=False),
    ]
    return SystemScanResult(
        scan_id="scan_fast_test",
        scanned_at=datetime.now(timezone.utc),
        os_name="windows",
        os_release="11",
        architecture="AMD64",
        disk_free_gb=100.0,
        items=items,
        installed_count=1,
        missing_count=3,
    )


def _build_test_client(tmp_path: Path, monkeypatch=None) -> tuple[TestClient, SetupOrchestrator]:
    if monkeypatch is not None:
        monkeypatch.setattr("app.services.orchestrator.scan_system", _fake_scan)
        monkeypatch.setattr("app.agent.nodes.scan_system", _fake_scan)
    repo = SetupRepository(tmp_path / "api_test.db")
    orch = SetupOrchestrator(repo=repo)
    app = create_app()
    app.dependency_overrides[get_orchestrator] = lambda: orch
    return TestClient(app), orch


def test_health_and_catalog_endpoints(tmp_path: Path) -> None:
    client, _ = _build_test_client(tmp_path)
    root = client.get("/")
    assert root.status_code == 200
    assert "DevSetup AI" in root.text

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["database_connected"] is True
    assert body["catalog_loaded"] is True

    catalog = client.get("/setup/catalog")
    assert catalog.status_code == 200
    assert len(catalog.json()) >= 6


def test_plan_reject_and_history_flow(tmp_path: Path, monkeypatch) -> None:
    client, _ = _build_test_client(tmp_path, monkeypatch)

    scan_resp = client.get("/setup/scan")
    assert scan_resp.status_code == 200
    assert scan_resp.json()["scan_id"].startswith("scan_")

    analyze_resp = client.post(
        "/setup/analyze",
        json={"user_request": "I want to learn Java programming with VS Code"},
    )
    assert analyze_resp.status_code == 200
    assert "java" in analyze_resp.json()["analysis"]["environments"]

    plan_resp = client.post(
        "/setup/plan",
        json={
            "environments": ["python", "vscode"],
            "project_name": "api-demo",
            "project_dir": str(tmp_path),
        },
    )
    assert plan_resp.status_code == 201
    plan = plan_resp.json()
    plan_id = plan["plan_id"]

    # Get plan
    get_resp = client.get(f"/setup/plan/{plan_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] == "pending_approval"

    # Reject plan
    rej_resp = client.post(f"/setup/reject/{plan_id}", json={"reason": "Not now"})
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "rejected"

    # Approving a rejected plan must return 409 Conflict
    dup_resp = client.post(f"/setup/approve/{plan_id}", json={"approved_by": "tester"})
    assert dup_resp.status_code == 409

    # History contains the plan
    hist_resp = client.get("/setup/history")
    assert hist_resp.status_code == 200
    assert any(item["plan_id"] == plan_id for item in hist_resp.json()["items"])


def test_approve_plan_checksum_expiry_and_execution(tmp_path: Path, monkeypatch) -> None:
    client, orch = _build_test_client(tmp_path, monkeypatch)

    monkeypatch.setattr(
        "app.agent.nodes.execute_installation_plan",
        lambda plan, *, job_id, repo, catalog=None: InstallExecutionResult(
            success=True, installed_items=[], skipped_items=["Python 3.12"]
        ),
    )
    monkeypatch.setattr(
        "app.agent.nodes.configure_environment",
        lambda plan, *, job_id, repo: ConfigurationResult(
            success=True, configured_items=["Workspace ready"]
        ),
    )
    monkeypatch.setattr(
        "app.agent.nodes.verify_environment",
        lambda plan, *, job_id=None, repo=None: [
            VerificationResult(
                environment="python",
                check_name="Python check",
                passed=True,
                command="python --version",
                output="Python 3.13.3",
            )
        ],
    )

    plan_resp = client.post(
        "/setup/plan",
        json={"environments": ["python"], "include_vscode": False, "project_dir": str(tmp_path)},
    )
    assert plan_resp.status_code == 201
    plan = plan_resp.json()
    plan_id = plan["plan_id"]

    # Wrong checksum must return 409 Conflict
    bad_chk = client.post(
        f"/setup/approve/{plan_id}",
        json={"expected_checksum": "0" * 64, "execute_now": False},
    )
    assert bad_chk.status_code == 409

    # Valid approval executes and creates job
    ok_resp = client.post(
        f"/setup/approve/{plan_id}",
        json={"approved_by": "api_tester", "expected_checksum": plan["plan_checksum"], "execute_now": False},
    )
    assert ok_resp.status_code == 200
    job_id = ok_resp.json()["job_id"]
    assert job_id.startswith("job_")

    # Status returns completed job + verification results
    status_resp = client.get(f"/setup/status/{job_id}")
    assert status_resp.status_code == 200
    job = status_resp.json()
    assert job["status"] == "completed"
    assert job["progress_percent"] == 100
    assert len(job["verification_results"]) == 1

    # Expired plan must return 410 Gone
    exp_plan_resp = client.post(
        "/setup/plan",
        json={"environments": ["python"], "include_vscode": False, "project_dir": str(tmp_path)},
    )
    exp_id = exp_plan_resp.json()["plan_id"]
    stored = orch.repo.get_plan(exp_id)
    assert stored is not None
    stored.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    orch.repo.save_plan(stored)

    exp_approve = client.post(f"/setup/approve/{exp_id}", json={})
    assert exp_approve.status_code == 410
