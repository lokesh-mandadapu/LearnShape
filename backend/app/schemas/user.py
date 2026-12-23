from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import IdentifiedResponse

PreferredDifficulty = Literal["adaptive", "beginner", "intermediate", "advanced"]


class UserProfileResponse(IdentifiedResponse):
    user_id: UUID
    display_name: str
    bio: str | None = None
    education_level: str | None = None
    learning_goals: str | None = None
    preferred_difficulty: str
    timezone: str
    preferences: dict[str, Any] = Field(default_factory=dict)


class UserProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=2, max_length=120)
    bio: str | None = Field(default=None, max_length=1000)
    education_level: str | None = Field(default=None, max_length=80)
    learning_goals: str | None = Field(default=None, max_length=2000)
    preferred_difficulty: PreferredDifficulty | None = None
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    preferences: dict[str, Any] | None = None

    @field_validator("display_name")
    @classmethod
    def clean_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Display name must be at least 2 characters long.")
        return cleaned

    @field_validator("bio", "education_level", "learning_goals", "timezone")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()
