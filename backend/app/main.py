"""FastAPI application entrypoint for DevSetup AI."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.api.routes.setup import get_orchestrator, router as setup_router
from app.core.catalog import get_catalog
from app.core.command_runner import configure_file_logging
from app.core.config import BACKEND_ROOT, get_settings
from app.database.db import init_db
from app.models.schemas import ErrorResponse, HealthResponse


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.ensure_runtime_directories()
    configure_file_logging(settings.logs_dir)
    init_db(settings.database_path)
    get_catalog()
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Autonomous, human-approved developer environment setup agent.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/", include_in_schema=False)
    def serve_dashboard():
        index_file = BACKEND_ROOT / "public" / "index.html"
        if index_file.exists():
            return FileResponse(index_file, media_type="text/html")
        return JSONResponse({"app": settings.app_name, "docs": "/docs", "health": "/health"})

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        err = ErrorResponse(
            error="Internal Server Error",
            detail=str(exc),
            code="INTERNAL_ERROR",
        )
        return JSONResponse(status_code=500, content=err.model_dump())

    @app.get("/health", response_model=HealthResponse, tags=["system"])
    def health_check() -> HealthResponse:
        current = get_settings()
        db_ok = get_orchestrator().repo.check_health()
        try:
            catalog_ok = len(get_catalog().list_packages()) > 0
        except Exception:
            catalog_ok = False

        return HealthResponse(
            status="ok" if (db_ok and catalog_ok) else "degraded",
            app_name=current.app_name,
            app_version=current.app_version,
            target_os=current.target_os,
            groq_model=current.groq_model,
            groq_api_key_configured=current.has_groq_api_key,
            database_connected=db_ok,
            catalog_loaded=catalog_ok,
        )

    app.include_router(setup_router)
    return app


app = create_app()
