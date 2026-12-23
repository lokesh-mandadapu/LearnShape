import logging

from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.user import User
from app.repositories.user_repo import UserRepository
from app.schemas.auth import UserResponse
from app.schemas.user import UserProfileUpdateRequest

logger = logging.getLogger(__name__)


class UserService:
    """Business logic for authenticated user profile retrieval and updates."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.user_repo = UserRepository(db)

    def get_current_profile(self, user: User) -> UserResponse:
        loaded = self.user_repo.get_with_profile(user.id)
        if loaded is None:
            raise NotFoundError("User account not found.")
        return UserResponse.model_validate(loaded)

    def update_current_profile(
        self,
        user: User,
        payload: UserProfileUpdateRequest,
    ) -> UserResponse:
        loaded = self.user_repo.get_with_profile(user.id)
        if loaded is None or loaded.profile is None:
            raise NotFoundError("User profile not found.")

        updates = payload.model_dump(exclude_unset=True)
        if updates:
            self.user_repo.update_profile(loaded.profile, updates)
            self.db.refresh(loaded)
            logger.info("Updated profile for user id=%s fields=%s", loaded.id, sorted(updates.keys()))

        return UserResponse.model_validate(loaded)
