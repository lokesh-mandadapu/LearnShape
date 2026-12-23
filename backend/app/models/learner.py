import enum
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONBType, TimestampMixin, UUIDPrimaryKeyMixin


class MasteryLevel(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    LEARNING = "LEARNING"
    DEVELOPING = "DEVELOPING"
    STRONG_UNDERSTANDING = "STRONG_UNDERSTANDING"
    NEEDS_REVISION = "NEEDS_REVISION"


class LearnerMastery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "learner_mastery"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    level: Mapped[MasteryLevel] = mapped_column(
        SAEnum(MasteryLevel, native_enum=False, create_constraint=True, length=32),
        default=MasteryLevel.NOT_STARTED,
        index=True,
        nullable=False,
    )
    mastery_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    correct_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recent_accuracy: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_time_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_time_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    distinct_difficulties_passed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    distinct_activity_types: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consecutive_incorrect: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    consecutive_correct: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_practiced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    representation_effectiveness: Mapped[dict[str, Any]] = mapped_column(
        JSONBType,
        default=dict,
        nullable=False,
    )
    common_errors: Mapped[dict[str, int]] = mapped_column(JSONBType, default=dict, nullable=False)

    user: Mapped["User"] = relationship(back_populates="mastery_records")
    history: Mapped[list["MasteryHistory"]] = relationship(
        back_populates="learner_mastery",
        cascade="all, delete-orphan",
        order_by="MasteryHistory.created_at.desc()",
    )

    __table_args__ = (
        UniqueConstraint("user_id", "concept_id", name="uq_learner_mastery_user_concept"),
        CheckConstraint("mastery_score >= 0.0 AND mastery_score <= 100.0", name="ck_mastery_score_range"),
        Index("ix_learner_mastery_user_level", "user_id", "level"),
    )


class MasteryHistory(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "mastery_history"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    learner_mastery_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("learner_mastery.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    previous_level: Mapped[MasteryLevel] = mapped_column(
        SAEnum(MasteryLevel, native_enum=False, create_constraint=True, length=32),
        nullable=False,
    )
    new_level: Mapped[MasteryLevel] = mapped_column(
        SAEnum(MasteryLevel, native_enum=False, create_constraint=True, length=32),
        nullable=False,
    )
    previous_score: Mapped[float] = mapped_column(Float, nullable=False)
    new_score: Mapped[float] = mapped_column(Float, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)  # LEARNING|QUIZ|GAME|REASSESSMENT
    source_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    delta_reason: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    learner_mastery: Mapped[LearnerMastery] = relationship(back_populates="history")

    __table_args__ = (
        Index("ix_mastery_history_user_concept_created", "user_id", "concept_id", "created_at"),
    )


class AdaptiveRecommendation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "adaptive_recommendations"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    recommended_representation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    is_resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="recommendations")

    __table_args__ = (
        Index("ix_adaptive_recs_user_active", "user_id", "is_resolved", "priority"),
    )
