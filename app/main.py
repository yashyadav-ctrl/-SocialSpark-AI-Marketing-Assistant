"""FastAPI application entry point."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes.calendar import router as calendar_router
from app.api.routes.dashboard import router as dashboard_router
from app.config import get_settings
from app.core.logging_config import get_logger, setup_logging
from app.database.connection import check_db_connection, init_db

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup/shutdown lifecycle."""
    settings = get_settings()
    logger.info("Starting %s (env=%s)", settings.app_name, settings.app_env)
    try:
        init_db()
        logger.info("Database initialized successfully.")
    except Exception as exc:
        # Do not crash the app on startup; health endpoint and UI will surface the issue.
        logger.error("Database initialization failed: %s", exc)
        logger.error(
            "The app will start, but database-backed features will fail until MySQL is configured correctly."
        )
    yield
    logger.info("Shutting down application.")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        description="Day 1: AI-powered Content Calendar Generator using FastAPI, Gemini, and MySQL.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost", "http://127.0.0.1", "http://localhost:8000", "http://127.0.0.1:8000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Static files
    app.mount("/static", StaticFiles(directory="app/static"), name="static")

    # Routers
    app.include_router(dashboard_router)
    app.include_router(calendar_router)

    @app.get("/health", tags=["system"])
    def health_check():
        db_ok, db_status = check_db_connection()
        gemini_configured = bool(settings.gemini_api_key.strip())
        overall = "ok" if db_ok else "degraded"
        return {
            "status": overall,
            "app": settings.app_name,
            "environment": settings.app_env,
            "database": {"connected": db_ok, "status": db_status, "name": settings.db_name},
            "gemini": {
                "configured": gemini_configured,
                "model": settings.gemini_model,
            },
        }

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        """Preserve useful HTTP error details instead of replacing them with generic text."""
        detail = exc.detail
        if not isinstance(detail, str) or not detail.strip():
            detail = "Resource not found." if exc.status_code == 404 else "Request failed."
        if exc.status_code >= 500:
            logger.error("HTTP %s error: %s", exc.status_code, detail)
        return JSONResponse(status_code=exc.status_code, content={"detail": detail})

    @app.exception_handler(Exception)
    async def server_error_handler(request: Request, exc: Exception):
        """Return a safe generic message for truly unexpected failures."""
        logger.exception("Unhandled server error")
        return JSONResponse(status_code=500, content={"detail": "An internal server error occurred."})

    return app


app = create_app()
