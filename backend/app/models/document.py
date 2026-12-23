import enum
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum as SAEnum,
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


class DocumentStatus(str, enum.Enum):
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    EXTRACTING = "EXTRACTING"
    EXTRACTED = "EXTRACTED"
    STRUCTURING = "STRUCTURING"
    CHUNKING = "CHUNKING"
    ORGANIZING = "ORGANIZING"
    ANALYZING = "ANALYZING"
    COMPLETED = "COMPLETED"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED"
    FAILED = "FAILED"


class ProcessingStage(str, enum.Enum):
    UPLOAD = "UPLOAD"
    EXTRACTION = "EXTRACTION"
    STRUCTURING = "STRUCTURING"
    CHUNKING = "CHUNKING"
    ORGANIZATION = "ORGANIZATION"
    ANALYSIS = "ANALYSIS"


class ProcessingJobStatus(str, enum.Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ExtractionMethod(str, enum.Enum):
    PYMUPDF = "pymupdf"
    OCR = "ocr"


class Document(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "documents"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), default="application/pdf", nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(32), default="local", nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    status: Mapped[DocumentStatus] = mapped_column(
        SAEnum(DocumentStatus, native_enum=False, create_constraint=True, length=32),
        default=DocumentStatus.UPLOADED,
        index=True,
        nullable=False,
    )
    failed_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extracted_page_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    ocr_page_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    block_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    section_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    semantic_status: Mapped[str] = mapped_column(String(32), default="PENDING_AI", server_default="PENDING_AI", nullable=False)
    processing_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True, nullable=True)
    doc_metadata: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    owner: Mapped["User"] = relationship(back_populates="documents")
    jobs: Mapped[list["ProcessingJob"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="ProcessingJob.created_at.desc()",
    )
    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentPage.page_number",
    )
    blocks: Mapped[list["DocumentBlock"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentBlock.block_index",
    )
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentChunk.chunk_index",
    )
    subjects: Mapped[list["Subject"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_documents_user_created", "user_id", "created_at"),
        Index("ix_documents_user_status", "user_id", "status"),
        Index("ix_documents_user_hash", "user_id", "sha256_hash"),
    )


class ProcessingJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "processing_jobs"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    stage: Mapped[ProcessingStage] = mapped_column(
        SAEnum(ProcessingStage, native_enum=False, create_constraint=True, length=32),
        nullable=False,
    )
    status: Mapped[ProcessingJobStatus] = mapped_column(
        SAEnum(ProcessingJobStatus, native_enum=False, create_constraint=True, length=32),
        default=ProcessingJobStatus.PENDING,
        index=True,
        nullable=False,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stage_details: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    document: Mapped[Document] = relationship(back_populates="jobs")


class DocumentPage(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "document_pages"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extraction_method: Mapped[ExtractionMethod] = mapped_column(
        SAEnum(
            ExtractionMethod,
            native_enum=False,
            create_constraint=True,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
            length=16,
        ),
        nullable=False,
    )
    page_metadata: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)

    document: Mapped[Document] = relationship(back_populates="pages")
    blocks: Mapped[list["DocumentBlock"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_document_pages_doc_page"),
    )


class DocumentBlock(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "document_blocks"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    page_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("document_pages.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    block_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(String(32), nullable=False)  # heading | paragraph
    heading_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)

    document: Mapped[Document] = relationship(back_populates="blocks")
    page: Mapped[DocumentPage | None] = relationship(back_populates="blocks")

    __table_args__ = (
        UniqueConstraint("document_id", "block_index", name="uq_document_blocks_doc_index"),
        Index("ix_document_blocks_doc_page", "document_id", "page_number"),
    )


class DocumentChunk(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "document_chunks"

    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_pages: Mapped[list[int]] = mapped_column(JSONBType, default=list, nullable=False)
    sections: Mapped[list[str]] = mapped_column(JSONBType, default=list, nullable=False)
    sources: Mapped[list[str]] = mapped_column(JSONBType, default=list, nullable=False)

    document: Mapped[Document] = relationship(back_populates="chunks")
    source_references: Mapped[list["SourceReference"]] = relationship(
        back_populates="chunk",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_document_chunks_doc_index"),
    )
