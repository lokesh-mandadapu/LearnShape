from datetime import timedelta
from uuid import UUID

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import UnauthorizedError
from app.core.security import decode_access_token
from app.db.base import utcnow
from app.db.session import get_db
from app.models.user import User
from app.repositories.user_repo import UserRepository
from app.storage.base import StorageBackend
from app.storage.factory import get_storage_backend

bearer_scheme = HTTPBearer(auto_error=False)


def get_app_settings() -> Settings:
    return get_settings()


def get_storage() -> StorageBackend:
    return get_storage_backend()


def get_current_token_payload(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_settings),
) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing or invalid Authorization header.")
    return decode_access_token(credentials.credentials, settings=settings)


def get_current_user(
    payload: dict = Depends(get_current_token_payload),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    repo = UserRepository(db)
    jti = payload.get("jti")
    if not jti or repo.is_token_revoked(str(jti)):
        raise UnauthorizedError("Access token has been revoked.")

    try:
        user_id = UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Invalid token subject.") from exc

    user = repo.get_with_profile(user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("User account is unavailable or inactive.")

    token_version = payload.get("ver")
    try:
        if token_version is None or int(token_version) != user.token_version:
            raise UnauthorizedError("Access token is no longer valid.")
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("Invalid token version.") from exc
    if user.is_guest:
        if not user.guest_session_id or payload.get("guest_session_id") != str(user.guest_session_id):
            raise UnauthorizedError("Guest session is no longer valid.")
        last_activity = user.guest_last_activity_at
        now = utcnow()
        if last_activity is None:
            raise UnauthorizedError("Guest session has expired.")
        if last_activity.tzinfo is None:
            last_activity = last_activity.replace(tzinfo=now.tzinfo)
        if now - last_activity >= timedelta(hours=settings.guest_session_expiry_hours):
            raise UnauthorizedError("Guest session has expired.")
        user.guest_last_activity_at = now
    elif payload.get("guest_session_id") is not None:
        raise UnauthorizedError("Guest session is no longer valid.")
    return user
