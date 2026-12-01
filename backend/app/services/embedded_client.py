"""In-process backend adapter for standalone / Streamlit Community Cloud deployments.

Mirrors the FastAPI REST endpoints directly via SetupOrchestrator so the
Streamlit UI works seamlessly even when no separate Uvicorn server is running.
"""

from __future__ import annotations

from typing import Any

from app.core.catalog import get_catalog
from app.core.config import get_settings
from app.models.schemas import (
    AnalyzeRequest,
    ApprovalRequest,
    HealthResponse,
    PlanRequest,
    RejectionRequest,
)
from app.services.orchestrator import (
    PlanConflictError,
    PlanExpiredError,
    PlanIntegrityError,
    SetupOrchestrator,
)


class EmbeddedBackendClient:
    """Dispatches API-style `(method, path, json_body)` calls to `SetupOrchestrator`."""

    def __init__(self, orchestrator: SetupOrchestrator | None = None) -> None:
        self.orchestrator = orchestrator or SetupOrchestrator()

    def request(
        self,
        method: str,
        path: str,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[bool, Any]:
        verb = method.upper()
        clean_path = path.split("?", 1)[0]
        body = json_body or {}

        try:
            if verb == "GET" and clean_path == "/health":
                settings = get_settings()
                db_ok = self.orchestrator.repo.check_health()
                catalog_ok = len(get_catalog().list_packages()) > 0
                res = HealthResponse(
                    status="ok" if (db_ok and catalog_ok) else "degraded",
                    app_name=settings.app_name,
                    app_version=settings.app_version,
                    target_os=settings.target_os,
                    groq_model=settings.groq_model,
                    groq_api_key_configured=settings.has_groq_api_key,
                    database_connected=db_ok,
                    catalog_loaded=catalog_ok,
                )
                return True, res.model_dump(mode="json")

            if verb == "GET" and clean_path == "/setup/catalog":
                return True, [p.model_dump(mode="json") for p in get_catalog().list_packages()]

            if verb == "GET" and clean_path == "/setup/scan":
                return True, self.orchestrator.run_scan().model_dump(mode="json")

            if verb == "POST" and clean_path == "/setup/analyze":
                req = AnalyzeRequest(**body)
                return True, self.orchestrator.analyze_request(req.user_request).model_dump(mode="json")

            if verb == "POST" and clean_path == "/setup/plan":
                req = PlanRequest(**body)
                if not req.environments and not (req.user_request and req.user_request.strip()):
                    return False, "Provide either a natural-language request or at least one target environment."
                return True, self.orchestrator.create_plan(req).model_dump(mode="json")

            if verb == "GET" and clean_path.startswith("/setup/plan/"):
                plan_id = clean_path.removeprefix("/setup/plan/")
                plan = self.orchestrator.get_plan(plan_id)
                if not plan:
                    return False, f"HTTP 404: Plan '{plan_id}' was not found."
                return True, plan.model_dump(mode="json")

            if verb == "POST" and clean_path.startswith("/setup/approve/"):
                plan_id = clean_path.removeprefix("/setup/approve/")
                approval = ApprovalRequest(**body)
                return True, self.orchestrator.approve_plan(plan_id, approval).model_dump(mode="json")

            if verb == "POST" and clean_path.startswith("/setup/reject/"):
                plan_id = clean_path.removeprefix("/setup/reject/")
                rejection = RejectionRequest(**body)
                return True, self.orchestrator.reject_plan(plan_id, rejection).model_dump(mode="json")

            if verb == "GET" and clean_path.startswith("/setup/status/"):
                job_id = clean_path.removeprefix("/setup/status/")
                job = self.orchestrator.get_job_status(job_id)
                if not job:
                    return False, f"HTTP 404: Job '{job_id}' was not found."
                return True, job.model_dump(mode="json")

            if verb == "GET" and clean_path == "/setup/history":
                limit = 30
                if "limit=" in path:
                    try:
                        limit = int(path.split("limit=", 1)[1].split("&", 1)[0])
                    except ValueError:
                        limit = 30
                return True, self.orchestrator.get_history(limit=limit).model_dump(mode="json")

            if verb == "POST" and clean_path.startswith("/setup/verify/"):
                plan_id = clean_path.removeprefix("/setup/verify/")
                results = self.orchestrator.reverify_plan_workspace(plan_id)
                return True, [r.model_dump(mode="json") for r in results]

            return False, f"Unsupported embedded route: {verb} {clean_path}"

        except KeyError as exc:
            return False, f"HTTP 404: {exc}"
        except PlanExpiredError as exc:
            return False, f"HTTP 410: {exc}"
        except (PlanConflictError, PlanIntegrityError) as exc:
            return False, f"HTTP 409: {exc}"
        except Exception as exc:
            return False, str(exc)
