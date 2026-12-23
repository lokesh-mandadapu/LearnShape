from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.models.user import RevokedToken, User, UserProfile
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, User)

    def get_by_email(self, email: str) -> User | None:
        normalized = email.strip().lower()
        stmt = (
            select(User)
            .options(joinedload(User.profile))
            .where(User.email == normalized)
        )
        return self.db.scalar(stmt)

    def get_with_profile(self, user_id: UUID) -> User | None:
        stmt = (
            select(User)
            .options(joinedload(User.profile))
            .where(User.id == user_id)
        )
        return self.db.scalar(stmt)

    def create_with_profile(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
    ) -> User:
        user = User(
            email=email.strip().lower(),
            password_hash=password_hash,
            is_active=True,
        )
        self.db.add(user)
        self.db.flush()

        profile = UserProfile(
            user_id=user.id,
            display_name=display_name.strip(),
        )
        self.db.add(profile)
        self.db.flush()
        loaded = self.get_with_profile(user.id)
        return loaded or user

    def update_last_login(self, user: User, login_time: datetime) -> User:
        user.last_login_at = login_time
        self.db.flush()
        return user

    def update_password_hash(self, user: User, new_password_hash: str, *, revoke_sessions: bool = False) -> User:
        user.password_hash = new_password_hash
        if revoke_sessions:
            user.token_version += 1
        self.db.flush()
        return user

    def update_profile(self, profile: UserProfile, updates: dict) -> UserProfile:
        allowed_fields = {
            "display_name",
            "bio",
            "education_level",
            "learning_goals",
            "preferred_difficulty",
            "timezone",
            "preferences",
        }
        for field, value in updates.items():
            if field in allowed_fields:
                setattr(profile, field, value)
        self.db.flush()
        return profile

    def is_token_revoked(self, jti: str) -> bool:
        stmt = select(RevokedToken.id).where(RevokedToken.jti == jti)
        return self.db.scalar(stmt) is not None

    def revoke_token(self, *, jti: str, user_id: UUID, expires_at: datetime) -> None:
        if self.is_token_revoked(jti):
            return
        self.db.add(RevokedToken(jti=jti, user_id=user_id, expires_at=expires_at))
        self.db.flush()

    def purge_expired_revoked_tokens(self) -> int:
        now = datetime.now(timezone.utc)
        result = self.db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now))
        return int(result.rowcount or 0)
