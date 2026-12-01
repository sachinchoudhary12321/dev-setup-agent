"""Integration tests for the 10-node LangGraph workflow and human-approval interrupt."""

from __future__ import annotations

import sys
from pathlib import Path

from datetime import datetime, timezone
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.graph import build_devsetup_graph
from app.models.schemas import SoftwareDetectionItem, SystemScanResult, VerificationResult
from app.services.configurator import ConfigurationResult
from app.services.installer import InstallExecutionResult


def _mock_scan() -> SystemScanResult:
    items = [
        SoftwareDetectionItem(key="python", name="Python", category="runtime", installed=True, version="3.13.3"),
        SoftwareDetectionItem(key="vscode", name="VS Code", category="ide", installed=False),
    ]
    return SystemScanResult(
        scan_id="scan_graph_test",
        scanned_at=datetime.now(timezone.utc),
        os_name="windows",
        os_release="11",
        architecture="AMD64",
        disk_free_gb=80.0,
        items=items,
        installed_count=1,
        missing_count=1,
    )


def test_langgraph_pauses_at_human_approval_and_handles_rejection(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.agent.nodes.scan_system", _mock_scan)
    db_path = tmp_path / "graph_reject.db"
    graph = build_devsetup_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "thread_reject_1"}}

    called_installer = False

    def spy_installer(*args, **kwargs):
        nonlocal called_installer
        called_installer = True
        return InstallExecutionResult(success=True, installed_items=[], skipped_items=[])

    monkeypatch.setattr("app.agent.nodes.execute_installation_plan", spy_installer)

    first_state = graph.invoke(
        {
            "user_request": "Set up Python with VS Code",
            "db_path": str(db_path),
            "project_dir": str(tmp_path),
        },
        config=config,
    )

    assert "__interrupt__" in first_state
    assert first_state["approval_status"] == "pending_approval"
    assert called_installer is False

    final_state = graph.invoke(
        Command(resume={"approved": False, "reason": "Declined in test"}),
        config=config,
    )
    assert final_state["approval_status"] == "rejected"
    assert "rejected" in final_state["final_report"].lower()
    assert called_installer is False


def test_langgraph_executes_and_retries_on_transient_install_failure(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("app.agent.nodes.scan_system", _mock_scan)
    db_path = tmp_path / "graph_approve.db"
    graph = build_devsetup_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "thread_approve_1"}}

    attempts = 0

    def flaky_installer(plan, *, job_id, repo, catalog=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return InstallExecutionResult(
                success=False,
                installed_items=[],
                skipped_items=[],
                error_message="Transient network glitch",
                troubleshooting=["Retry winget"],
            )
        return InstallExecutionResult(success=True, installed_items=["VS Code"], skipped_items=["Python 3.12"])

    def fake_configurator(plan, *, job_id, repo):
        return ConfigurationResult(success=True, configured_items=["Created .venv"])

    def fake_verifier(plan, *, job_id=None, repo=None):
        return [
            VerificationResult(
                environment="python",
                check_name="Run sample Python",
                passed=True,
                command="python main.py",
                output="DevSetup AI Python Verification OK!",
            )
        ]

    monkeypatch.setattr("app.agent.nodes.execute_installation_plan", flaky_installer)
    monkeypatch.setattr("app.agent.nodes.configure_environment", fake_configurator)
    monkeypatch.setattr("app.agent.nodes.verify_environment", fake_verifier)

    paused = graph.invoke(
        {
            "user_request": "I want Python development with VS Code",
            "db_path": str(db_path),
            "project_dir": str(tmp_path),
            "max_retries": 1,
        },
        config=config,
    )
    assert "__interrupt__" in paused

    # Create job record in SQLite so report node can update it cleanly
    from app.database.repository import SetupRepository

    repo = SetupRepository(db_path)
    repo.create_job("job_test_1", paused["plan"]["plan_id"])

    # Inject job_id into state and resume approval
    graph.update_state(config, {"job_id": "job_test_1"})
    final_state = graph.invoke(
        Command(resume={"approved": True, "approved_by": "pytest_user"}),
        config=config,
    )

    assert attempts == 2
    assert final_state["install_succeeded"] is True
    assert final_state["config_succeeded"] is True
    assert final_state["verification_passed"] is True
    assert "Verification Checks" in final_state["final_report"]
