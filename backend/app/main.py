import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.health import router as health_router
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import PayloadTooLargeError, register_exception_handlers
from app.core.logging import configure_logging
from app.db.session import dispose_engine
from app.services.guest_service import cleanup_guest_data_job
from app.services.extraction_service import extract_and_chunk_pdf
from app.storage.base import StorageBackend
from app.storage.factory import get_storage_backend

logger = logging.getLogger(__name__)


async def _guest_cleanup_loop(settings: Settings) -> None:
    while True:
        try:
            result = await asyncio.to_thread(cleanup_guest_data_job, settings)
        except SQLAlchemyError:
            logger.exception("Guest temporary-data cleanup failed.")
        else:
            if (
                result["deleted_users"]
                or result["deleted_documents"]
                or result["marked_missing_documents"]
            ):
                logger.info("Guest temporary-data cleanup completed: %s", result)
        await asyncio.sleep(settings.guest_cleanup_interval_minutes * 60)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings: Settings = app.state.settings
    settings.resolved_storage_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Starting %s (%s)", settings.app_name, settings.app_env)
    cleanup_task = None
    if settings.app_env != "test":
        cleanup_task = asyncio.create_task(_guest_cleanup_loop(settings))
    try:
        yield
    finally:
        if cleanup_task is not None:
            cleanup_task.cancel()
            try:
                await cleanup_task
            except asyncio.CancelledError:
                pass
        dispose_engine()
        logger.info("Shutdown complete for %s", settings.app_name)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        description="Backend API for the LearnShape adaptive learning platform",
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        logger.info(
            "%s %s -> %s (%.1f ms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            extra={"request_id": request_id},
        )
        return response

    register_exception_handlers(app)

    # Health & versioned API routes
    app.include_router(health_router)
    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)

    # Legacy root endpoint is retained for liveness/discovery.
    @app.get("/", tags=["root"])
    def home() -> dict[str, str]:
        return {
            "message": "Welcome to LearnShape!",
            "status": "Backend is running",
        }

    return app


app = create_app()
