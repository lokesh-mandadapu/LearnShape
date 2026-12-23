import logging
import secrets
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
    ValidationAppError,
)
from app.core.security import (
    create_access_token,
    hash_password,
    needs_password_rehash,
    verify_dummy_password,
    verify_password,
)
from app.db.base import utcnow
from app.models.user import User, UserProfile
from app.repositories.user_repo import UserRepository
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

logger = logging.getLogger(__name__)


class AuthService:
    """Business logic for registration, login, logout, and password changes."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.user_repo = UserRepository(db)

    def _issue_token(self, user: User) -> TokenResponse:
        token_settings = self.settings
        extra_claims: dict[str, Any] = {"ver": user.token_version}
        if user.is_guest:
            if user.guest_session_id is None:
                raise UnauthorizedError("Guest session is unavailable.")
            token_settings = self.settings.model_copy(
                update={
                    "jwt_access_token_expire_minutes": min(
                        10080,
                        self.settings.guest_session_expiry_hours * 60,
                    )
                }
            )
            extra_claims["guest_session_id"] = str(user.guest_session_id)
        access_token, _, expires_at = create_access_token(
            user.id,
            settings=token_settings,
            extra_claims=extra_claims,
        )
        return TokenResponse(
            access_token=access_token,
            token_type="bearer",
            expires_at=expires_at,
            user=UserResponse.model_validate(user),
        )

    def register(self, payload: RegisterRequest) -> TokenResponse:
        existing = self.user_repo.get_by_email(str(payload.email))
        if existing is not None:
            raise ConflictError("An account with this email already exists.")

        password_hash = hash_password(payload.password)
        try:
            user = self.user_repo.create_with_profile(
                email=str(payload.email),
                password_hash=password_hash,
                display_name=payload.display_name,
            )
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError("An account with this email already exists.") from exc

        logger.info("Registered new user account id=%s", user.id)
        return self._issue_token(user)

    def create_guest(self, ip_hash: str) -> TokenResponse:
        from app.services.guest_service import consume_guest_session_creation

        consume_guest_session_creation(self.db, ip_hash, self.settings)
        now = datetime.now(timezone.utc)
        user = User(
            email=f"guest-{secrets.token_hex(24)}@example.com",
            password_hash=hash_password(secrets.token_urlsafe(48)),
            is_active=True,
            is_guest=True,
            guest_session_id=uuid4(),
            guest_last_activity_at=now,
        )
        self.db.add(user)
        self.db.flush()
        self.db.add(UserProfile(user_id=user.id, display_name="Guest Learner"))
        self.db.flush()
        user = self.user_repo.get_with_profile(user.id) or user
        logger.info("Created guest session id=%s", user.id)
        return self._issue_token(user)

    def refresh_guest(self, user: User, token_payload: dict) -> TokenResponse:
        if not user.is_guest:
            raise ForbiddenError("Only guest sessions can use guest token refresh.")
        refreshed = self._issue_token(user)
        jti = token_payload.get("jti")
        exp = token_payload.get("exp")
        if not jti or exp is None:
            raise UnauthorizedError("Invalid access token.")
        try:
            expires_at = datetime.fromtimestamp(float(exp), tz=timezone.utc)
        except (TypeError, ValueError) as exc:
            raise UnauthorizedError("Invalid token claims.") from exc
        self.user_repo.revoke_token(jti=str(jti), user_id=user.id, expires_at=expires_at)
        return refreshed

    def login(self, payload: LoginRequest) -> TokenResponse:
        user = self.user_repo.get_by_email(str(payload.email))
        if user is None or user.is_guest:
            verify_dummy_password(payload.password)
            raise UnauthorizedError("Invalid email or password.")

        if not verify_password(payload.password, user.password_hash):
            raise UnauthorizedError("Invalid email or password.")

        if not user.is_active:
            raise ForbiddenError("Account is inactive.")

        if needs_password_rehash(user.password_hash):
            self.user_repo.update_password_hash(
                user,
                hash_password(payload.password),
                revoke_sessions=False,
            )

        self.user_repo.update_last_login(user, utcnow())
        logger.info("User authenticated id=%s", user.id)
        return self._issue_token(user)

    def logout(self, token_payload: dict) -> None:
        jti = token_payload.get("jti")
        sub = token_payload.get("sub")
        exp = token_payload.get("exp")

        if not jti or not sub or exp is None:
            raise UnauthorizedError("Invalid access token.")

        try:
            user_id = UUID(str(sub))
            expires_at = datetime.fromtimestamp(float(exp), tz=timezone.utc)
        except (TypeError, ValueError) as exc:
            raise UnauthorizedError("Invalid token claims.") from exc

        user = self.user_repo.get_by_id(user_id)
        if user is None:
            raise UnauthorizedError("User account is unavailable.")

        self.user_repo.revoke_token(jti=str(jti), user_id=user.id, expires_at=expires_at)
        logger.info("User logged out id=%s", user.id)

    def change_password(
        self,
        user: User,
        payload: ChangePasswordRequest,
        token_payload: dict,
    ) -> None:
        if not verify_password(payload.current_password, user.password_hash):
            raise UnauthorizedError("Current password is incorrect.")

        if verify_password(payload.new_password, user.password_hash):
            raise ValidationAppError("New password must be different from your current password.")

        new_hash = hash_password(payload.new_password)
        self.user_repo.update_password_hash(user, new_hash, revoke_sessions=True)

        jti = token_payload.get("jti")
        exp = token_payload.get("exp")
        if jti and exp is not None:
            expires_at = datetime.fromtimestamp(float(exp), tz=timezone.utc)
            self.user_repo.revoke_token(jti=str(jti), user_id=user.id, expires_at=expires_at)

        logger.info("User changed password and revoked active sessions id=%s", user.id)
