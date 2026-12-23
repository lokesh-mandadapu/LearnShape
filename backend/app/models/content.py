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


class RepresentationType(str, enum.Enum):
    SIMPLE_EXPLANATION = "simple_explanation"
    DETAILED_EXPLANATION = "detailed_explanation"
    REAL_WORLD_EXAMPLE = "real_world_example"
    ANALOGY = "analogy"
    STORY = "story"
    STEP_BY_STEP = "step_by_step"
    VISUAL = "visual"
    INTERACTIVE_ACTIVITY = "interactive_activity"
    CODE_EXAMPLE = "code_example"
    SUMMARY = "summary"
    REVISION_NOTES = "revision_notes"


class LearningIntention(str, enum.Enum):
    LEARN_IT = "LEARN_IT"
    CHECK_UNDERSTANDING = "CHECK_UNDERSTANDING"
    MASTER_IT = "MASTER_IT"
    IM_STUCK = "IM_STUCK"


class QuestionType(str, enum.Enum):
    MCQ = "mcq"
    MULTI_SELECT = "multi_select"
    TRUE_FALSE = "true_false"
    FILL_BLANK = "fill_blank"
    SHORT_ANSWER = "short_answer"
    CONCEPTUAL = "conceptual"
    APPLICATION = "application"


class SessionStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"


class LearningContent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "learning_content"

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
    representation_type: Mapped[RepresentationType] = mapped_column(
        SAEnum(
            RepresentationType,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
            length=40,
        ),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    mastery_band: Mapped[str | None] = mapped_column(String(40), nullable=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    source_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    ai_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ai_model: Mapped[str | None] = mapped_column(String(120), nullable=True)

    concept: Mapped["Concept"] = relationship(back_populates="learning_content")

    __table_args__ = (
        CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_learning_content_difficulty"),
        Index("ix_learning_content_concept_type", "concept_id", "representation_type"),
    )


class Question(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "questions"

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
    question_type: Mapped[QuestionType] = mapped_column(
        SAEnum(
            QuestionType,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
            length=32,
        ),
        nullable=False,
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    correct_answer: Mapped[Any] = mapped_column(JSONBType, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    hints: Mapped[list[str]] = mapped_column(JSONBType, default=list, nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    source_refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    q_metadata: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    concept: Mapped["Concept"] = relationship(back_populates="questions")
    attempts: Mapped[list["QuestionAttempt"]] = relationship(
        back_populates="question",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_questions_difficulty"),
        Index("ix_questions_concept_diff_type", "concept_id", "difficulty", "question_type"),
        UniqueConstraint("user_id", "concept_id", "fingerprint", name="uq_questions_user_concept_fingerprint"),
    )


class LearningSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "learning_sessions"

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
    concept_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    intention: Mapped[LearningIntention] = mapped_column(
        SAEnum(LearningIntention, native_enum=False, create_constraint=True, length=32),
        nullable=False,
    )
    mode: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[SessionStatus] = mapped_column(
        SAEnum(SessionStatus, native_enum=False, create_constraint=True, length=24),
        default=SessionStatus.ACTIVE,
        nullable=False,
    )
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    session_data: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    user: Mapped["User"] = relationship(back_populates="learning_sessions")
    attempts: Mapped[list["QuestionAttempt"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_learning_sessions_user_created", "user_id", "created_at"),
    )


class QuestionAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "question_attempts"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    session_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("learning_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    question_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_answer: Mapped[Any] = mapped_column(JSONBType, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)
    time_spent_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    representation_used: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_tags: Mapped[list[str]] = mapped_column(JSONBType, default=list, nullable=False)
    feedback: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    session: Mapped[LearningSession | None] = relationship(back_populates="attempts")
    question: Mapped[Question] = relationship(back_populates="attempts")

    __table_args__ = (
        CheckConstraint("score >= 0.0 AND score <= 1.0", name="ck_question_attempts_score"),
        Index("ix_question_attempts_user_concept_created", "user_id", "concept_id", "created_at"),
    )
