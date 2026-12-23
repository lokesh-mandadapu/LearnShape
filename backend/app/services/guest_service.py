import logging
from datetime import timedelta
from uuid import UUID

from sqlalchemy import and_, case, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError, NotFoundError, RateLimitError
from app.db.base import utcnow
from app.models.content import LearningSession
from app.models.document import (
    Document,
    DocumentStatus,
    ProcessingJob,
    ProcessingJobStatus,
)
from app.models.game import GameSession
from app.models.user import GuestSessionQuota, User
from app.storage.base import StorageBackend

logger = logging.getLogger(__name__)


def consume_guest_session_creation(
    db: Session,
    ip_hash: str,
    settings: Settings,
) -> None:
    now = utcnow()
    cutoff = now - timedelta(hours=1)
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        insert = postgresql_insert
    elif dialect == "sqlite":
        insert = sqlite_insert
    else:
        raise RuntimeError(f"Guest creation quotas are not supported for database dialect '{dialect}'.")

    expired_window = GuestSessionQuota.window_started_at <= cutoff
    statement = insert(GuestSessionQuota).values(
        ip_hash=ip_hash,
        window_started_at=now,
        session_count=1,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[GuestSessionQuota.ip_hash],
        set_={
            "window_started_at": case(
                (expired_window, now),
                else_=GuestSessionQuota.window_started_at,
            ),
            "session_count": case(
                (expired_window, 1),
                else_=GuestSessionQuota.session_count + 1,
            ),
        },
    ).returning(GuestSessionQuota.session_count)
    session_count = db.scalar(statement)
    if session_count is None:
        raise RuntimeError("The guest session creation quota could not be updated.")
    if session_count > settings.guest_sessions_per_ip_per_hour:
        raise RateLimitError("Too many guest sessions were started from this network. Please try again later.")


def consume_guest_ai_request(db: Session, user_id: UUID, settings: Settings) -> None:
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise NotFoundError("User session not found.")
    if not user.is_guest:
        return

    now = utcnow()
    window_started_at = user.guest_ai_window_started_at
    if window_started_at is not None and window_started_at.tzinfo is None:
        window_started_at = window_started_at.replace(tzinfo=now.tzinfo)
    if window_started_at is None or now - window_started_at >= timedelta(hours=1):
        user.guest_ai_window_started_at = now
        user.guest_ai_request_count = 0

    if user.guest_ai_request_count >= settings.guest_ai_requests_per_hour:
        raise RateLimitError("The guest Gemini request limit has been reached. Please try again later.")

    user.guest_ai_request_count += 1
    db.flush()


def cleanup_expired_guest_data(
    db: Session,
    storage: StorageBackend,
    settings: Settings,
) -> dict[str, int]:
    now = utcnow()
    stale_cutoff = now - timedelta(minutes=settings.guest_cleanup_interval_minutes)
    active_statuses = (
        DocumentStatus.UPLOADED,
        DocumentStatus.QUEUED,
        DocumentStatus.PROCESSING,
        DocumentStatus.EXTRACTING,
        DocumentStatus.STRUCTURING,
        DocumentStatus.CHUNKING,
        DocumentStatus.ORGANIZING,
        DocumentStatus.ANALYZING,
    )
    stale_documents = list(
        db.scalars(
            select(Document)
            .where(
                Document.status.in_(active_statuses),
                Document.updated_at <= stale_cutoff,
            )
            .with_for_update()
        ).all()
    )
    marked_missing_documents = 0
    for document in stale_documents:
        try:
            has_source_file = storage.exists(document.storage_key)
        except AppError as exc:
            logger.warning("Could not check source file for document %s: %s", document.id, exc)
            has_source_file = False
        if has_source_file:
            continue

        message = "The temporary source PDF is missing; this document's processing cannot be resumed."
        document.status = DocumentStatus.FAILED
        document.failed_stage = "UPLOAD"
        document.error_message = message
        document.processed_at = now
        running_jobs = db.scalars(
            select(ProcessingJob).where(
                ProcessingJob.document_id == document.id,
                ProcessingJob.status.in_(
                    (ProcessingJobStatus.PENDING, ProcessingJobStatus.RUNNING)
                ),
            )
        ).all()
        for job in running_jobs:
            job.status = ProcessingJobStatus.FAILED
            job.completed_at = now
            job.error_message = message
        marked_missing_documents += 1

    session_cutoff = now - timedelta(hours=settings.guest_session_expiry_hours)
    expired_users = list(
        db.scalars(
            select(User).where(
                User.is_guest.is_(True),
                or_(
                    User.guest_last_activity_at <= session_cutoff,
                    and_(
                        User.guest_last_activity_at.is_(None),
                        User.created_at <= session_cutoff,
                    ),
                ),
            )
        ).all()
    )
    expired_user_ids = {user.id for user in expired_users}

    document_conditions = [Document.expires_at <= now]
    if expired_user_ids:
        document_conditions.append(User.id.in_(expired_user_ids))
    guest_documents = list(
        db.scalars(
            select(Document)
            .join(User, User.id == Document.user_id)
            .where(User.is_guest.is_(True), or_(*document_conditions))
        ).all()
    )

    failed_user_deletions: set[UUID] = set()
    deleted_documents = 0
    for document in guest_documents:
        try:
            storage.delete(document.storage_key)
        except (AppError, OSError) as exc:
            logger.warning(
                "Could not remove expired guest document %s from storage: %s",
                document.id,
                exc,
            )
            failed_user_deletions.add(document.user_id)
            continue

        db.execute(
            delete(GameSession).where(
                GameSession.user_id == document.user_id,
                GameSession.document_id == document.id,
            )
        )
        db.execute(
            delete(LearningSession).where(
                LearningSession.user_id == document.user_id,
                LearningSession.document_id == document.id,
            )
        )
        db.delete(document)
        deleted_documents += 1

    deleted_users = 0
    for user in expired_users:
        if user.id in failed_user_deletions:
            continue
        db.delete(user)
        deleted_users += 1

    quota_result = db.execute(
        delete(GuestSessionQuota).where(
            GuestSessionQuota.window_started_at <= now - timedelta(days=1)
        )
    )
    db.commit()
    return {
        "deleted_users": deleted_users,
        "deleted_documents": deleted_documents,
        "deleted_ip_quotas": int(quota_result.rowcount or 0),
        "marked_missing_documents": marked_missing_documents,
    }


def cleanup_guest_data_job(settings: Settings) -> dict[str, int]:
    from app.db.session import get_session_factory
    from app.storage.factory import build_storage_backend

    db = get_session_factory()()
    try:
        return cleanup_expired_guest_data(db, build_storage_backend(settings), settings)
    finally:
        db.close()
