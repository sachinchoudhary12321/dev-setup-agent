"""Tests for the EmbeddedBackendClient used in standalone / Streamlit Cloud mode."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.repository import SetupRepository
from app.models.schemas import SoftwareDetectionItem, SystemScanResult
from app.services.embedded_client import EmbeddedBackendClient
from app.services.orchestrator import SetupOrchestrator


def test_embedded_client_handles_core_routes(tmp_path: Path, monkeypatch) -> None:
    fake_scan = SystemScanResult(
        scan_id="scan_embed_1",
        scanned_at=datetime.now(timezone.utc),
        os_name="linux",
        os_release="6.8",
        architecture="x86_64",
        disk_free_gb=25.0,
        items=[
            SoftwareDetectionItem(key="python", name="Python", category="runtime", installed=True, version="3.12.0"),
        ],
        installed_count=1,
        missing_count=0,
    )
    monkeypatch.setattr("app.services.orchestrator.scan_system", lambda: fake_scan)
    monkeypatch.setattr("app.agent.nodes.scan_system", lambda: fake_scan)

    repo = SetupRepository(tmp_path / "embedded.db")
    orch = SetupOrchestrator(repo=repo)
    client = EmbeddedBackendClient(orchestrator=orch)

    ok_h, health = client.request("GET", "/health")
    assert ok_h is True
    assert health["status"] == "ok"

    ok_c, catalog = client.request("GET", "/setup/catalog")
    assert ok_c is True
    assert len(catalog) >= 6

    ok_s, scan = client.request("GET", "/setup/scan")
    assert ok_s is True
    assert scan["scan_id"] == "scan_embed_1"

    ok_p, plan = client.request(
        "POST",
        "/setup/plan",
        {"environments": ["python"], "include_vscode": False, "project_dir": str(tmp_path)},
    )
    assert ok_p is True
    plan_id = plan["plan_id"]

    ok_r, rej = client.request("POST", f"/setup/reject/{plan_id}", {"reason": "Cloud demo reject"})
    assert ok_r is True
    assert rej["status"] == "rejected"

    ok_hist, hist = client.request("GET", "/setup/history?limit=10")
    assert ok_hist is True
    assert any(item["plan_id"] == plan_id for item in hist["items"])
