import enum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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


class ConceptRelationType(str, enum.Enum):
    PREREQUISITE = "PREREQUISITE"
    RELATED = "RELATED"
    CONTRASTS = "CONTRASTS"
    PART_OF = "PART_OF"
    CONFLICTS = "CONFLICTS"


class Subject(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "subjects"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(200), index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    document: Mapped["Document"] = relationship(back_populates="subjects")
    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="subject",
        cascade="all, delete-orphan",
        order_by="Chapter.order_index",
    )


class Chapter(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "chapters"

    subject_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("subjects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    start_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_page: Mapped[int | None] = mapped_column(Integer, nullable=True)

    subject: Mapped[Subject] = relationship(back_populates="chapters")
    topics: Mapped[list["Topic"]] = relationship(
        back_populates="chapter",
        cascade="all, delete-orphan",
        order_by="Topic.order_index",
    )


class Topic(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "topics"

    chapter_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("chapters.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    chapter: Mapped[Chapter] = relationship(back_populates="topics")
    concepts: Mapped[list["Concept"]] = relationship(
        back_populates="topic",
        cascade="all, delete-orphan",
        order_by="Concept.order_index",
    )
    source_references: Mapped[list["SourceReference"]] = relationship(
        back_populates="topic",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_topics_difficulty_range"),
    )


class Concept(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "concepts"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    topic_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("topics.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    difficulty: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    has_conflict: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_duplicate_candidate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    learning_elements: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    conflict_notes: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)

    topic: Mapped[Topic] = relationship(back_populates="concepts")
    source_references: Mapped[list["SourceReference"]] = relationship(
        back_populates="concept",
        cascade="all, delete-orphan",
    )
    outgoing_relationships: Mapped[list["ConceptRelationship"]] = relationship(
        foreign_keys="ConceptRelationship.from_concept_id",
        back_populates="from_concept",
        cascade="all, delete-orphan",
    )
    incoming_relationships: Mapped[list["ConceptRelationship"]] = relationship(
        foreign_keys="ConceptRelationship.to_concept_id",
        back_populates="to_concept",
        cascade="all, delete-orphan",
    )
    learning_content: Mapped[list["LearningContent"]] = relationship(
        back_populates="concept",
        cascade="all, delete-orphan",
    )
    questions: Mapped[list["Question"]] = relationship(
        back_populates="concept",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("difficulty >= 1 AND difficulty <= 5", name="ck_concepts_difficulty_range"),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="ck_concepts_confidence_range"),
        Index("ix_concepts_doc_normalized_name", "document_id", "normalized_name"),
    )


class ConceptRelationship(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "concept_relationships"

    from_concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    to_concept_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    relation_type: Mapped[ConceptRelationType] = mapped_column(
        SAEnum(ConceptRelationType, native_enum=False, create_constraint=True, length=32),
        nullable=False,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    strength: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)

    from_concept: Mapped[Concept] = relationship(
        foreign_keys=[from_concept_id],
        back_populates="outgoing_relationships",
    )
    to_concept: Mapped[Concept] = relationship(
        foreign_keys=[to_concept_id],
        back_populates="incoming_relationships",
    )

    __table_args__ = (
        UniqueConstraint(
            "from_concept_id",
            "to_concept_id",
            "relation_type",
            name="uq_concept_relationships_edge",
        ),
        CheckConstraint("from_concept_id != to_concept_id", name="ck_concept_rel_no_self_loop"),
    )


class SourceReference(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "source_references"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    chunk_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_chunks.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    topic_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("topics.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    concept_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concepts.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[str | None] = mapped_column(String(32), nullable=True)

    chunk: Mapped["DocumentChunk"] = relationship(back_populates="source_references")
    topic: Mapped[Topic | None] = relationship(back_populates="source_references")
    concept: Mapped[Concept | None] = relationship(back_populates="source_references")
