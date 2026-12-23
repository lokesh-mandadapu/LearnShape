import enum
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONBType, TimestampMixin, UUIDPrimaryKeyMixin


class GameType(str, enum.Enum):
    QUIZ_CHALLENGE = "quiz_challenge"
    CAR_RACER = "car_racer"
    CONCEPT_DEFENSE = "concept_defense"
    MYSTERY_DETECTIVE = "mystery_detective"
    ESCAPE_ROOM = "escape_room"
    BOSS_BATTLE = "boss_battle"
    BUILD_IT = "build_it"
    CONCEPT_QUEST = "concept_quest"


class GameSessionStatus(str, enum.Enum):
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"


class GameSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "game_sessions"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    document_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    game_type: Mapped[GameType] = mapped_column(
        SAEnum(
            GameType,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
            length=32,
        ),
        index=True,
        nullable=False,
    )
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    status: Mapped[GameSessionStatus] = mapped_column(
        SAEnum(GameSessionStatus, native_enum=False, create_constraint=True, length=24),
        default=GameSessionStatus.IN_PROGRESS,
        nullable=False,
    )
    level_reached: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    correct_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    incorrect_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    state: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    user: Mapped["User"] = relationship(back_populates="game_sessions")
    attempts: Mapped[list["GameAttempt"]] = relationship(
        back_populates="game_session",
        cascade="all, delete-orphan",
        order_by="GameAttempt.round_number",
    )

    __table_args__ = (
        Index("ix_game_sessions_user_created", "user_id", "created_at"),
        Index("ix_game_sessions_user_type", "user_id", "game_type"),
    )


class GameAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "game_attempts"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    game_session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("game_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    question_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("questions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    round_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    points_earned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    time_spent_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    action_payload: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    outcome_feedback: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    game_session: Mapped[GameSession] = relationship(back_populates="attempts")

    __table_args__ = (
        Index("ix_game_attempts_user_concept_created", "user_id", "concept_id", "created_at"),
    )
