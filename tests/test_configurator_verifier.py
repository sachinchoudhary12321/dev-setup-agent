"""Tests for environment configuration (non-destructive workspace setup) and verification."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.planner import build_installation_plan
from app.database.repository import SetupRepository
from app.models.schemas import PlanRequest, SoftwareDetectionItem, SystemScanResult
from app.services.configurator import configure_environment
from app.services.verifier import verify_environment


def test_configurator_creates_non_destructive_workspace_and_verifier_runs(tmp_path: Path, monkeypatch) -> None:
    scan = SystemScanResult(
        scan_id="scan_cfg_1",
        scanned_at=datetime.now(timezone.utc),
        os_name="windows",
        os_release="11",
        architecture="AMD64",
        disk_free_gb=50.0,
        items=[
            SoftwareDetectionItem(
                key="python",
                name="Python",
                category="runtime",
                installed=True,
                version="3.13.3",
                executable_path=sys.executable,
            ),
            SoftwareDetectionItem(key="vscode", name="VS Code", category="ide", installed=False),
        ],
        installed_count=1,
        missing_count=1,
    )
    monkeypatch.setattr("app.services.configurator.scan_system", lambda: scan)
    monkeypatch.setattr("app.services.verifier.scan_system", lambda: scan)

    plan = build_installation_plan(
        PlanRequest(
            environments=["python", "vscode"],
            pip_packages=[],
            project_name="cfg-demo",
            project_dir=str(tmp_path),
        ),
        scan,
    )

    workspace = Path(plan.project_workspace_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    # Pre-create a user file to ensure configurator never deletes or overwrites it
    existing_note = workspace / "README_USER.txt"
    existing_note.write_text("keep me", encoding="utf-8")

    # Skip network pip install in offline test by writing empty requirements.txt
    (workspace / "requirements.txt").write_text("", encoding="utf-8")

    repo = SetupRepository(tmp_path / "cfg_test.db")
    repo.save_system_scan(scan)
    repo.save_plan(plan)
    repo.create_job("job_cfg_1", plan.plan_id)

    cfg_res = configure_environment(plan, job_id="job_cfg_1", repo=repo)
    assert cfg_res.success is True
    assert existing_note.read_text(encoding="utf-8") == "keep me"
    assert (workspace / "main.py").exists()
    assert (workspace / ".vscode" / "settings.json").exists()

    vscode_cfg = json.loads((workspace / ".vscode" / "settings.json").read_text(encoding="utf-8"))
    assert "python.defaultInterpreterPath" in vscode_cfg

    ver_results = verify_environment(plan)
    py_checks = [r for r in ver_results if r.environment == "python"]
    assert len(py_checks) == 1
    assert py_checks[0].passed is True
    assert "DevSetup AI Python Verification OK!" in py_checks[0].output
