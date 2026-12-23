import logging

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.db.session import check_database_connection
from app.schemas.common import HealthResponse, ReadinessResponse

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health_check(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
    )


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness_check(
    response: Response,
    settings: Settings = Depends(get_settings),
) -> ReadinessResponse:
    db_status = "ok"
    try:
        check_database_connection()
    except SQLAlchemyError as exc:
        logger.warning("Readiness DB check failed: %s", exc)
        db_status = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    except Exception as exc:
        logger.warning("Unexpected readiness DB error: %s", exc)
        db_status = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    storage_status = "ok"
    try:
        if settings.storage_backend == "local":
            settings.resolved_storage_dir.mkdir(parents=True, exist_ok=True)
        elif not settings.azure_storage_connection_string:
            storage_status = "misconfigured"
    except Exception as exc:
        logger.warning("Readiness storage check failed: %s", exc)
        storage_status = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    overall = "ready" if db_status == "ok" and storage_status == "ok" else "degraded"
    return ReadinessResponse(
        status=overall,
        database=db_status,
        storage=storage_status,
        ai_provider=settings.ai_provider,
        ai_configured=settings.is_ai_configured,
    )
