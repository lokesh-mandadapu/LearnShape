from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.document import (
    DocumentStatus,
    ExtractionMethod,
    ProcessingJobStatus,
    ProcessingStage,
)
from app.schemas.common import IdentifiedResponse, ORMModel


class DocumentResponse(IdentifiedResponse):
    user_id: UUID
    title: str
    original_filename: str
    content_type: str
    size_bytes: int
    sha256_hash: str
    storage_backend: str
    status: DocumentStatus
    failed_stage: str | None = None
    error_message: str | None = None
    page_count: int
    extracted_page_count: int = 0
    ocr_page_count: int = 0
    block_count: int
    section_count: int = 0
    chunk_count: int
    semantic_status: str = "PENDING_AI"
    processing_attempts: int
    processing_started_at: datetime | None = None
    processed_at: datetime | None = None
    expires_at: datetime | None = None
    doc_metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class ProcessingJobResponse(IdentifiedResponse):
    document_id: UUID
    stage: ProcessingStage
    status: ProcessingJobStatus
    attempt_number: int
    started_at: datetime | None = None
    completed_at: datetime | None = None
    error_message: str | None = None
    stage_details: dict[str, Any] = Field(default_factory=dict)


class DocumentStatusResponse(BaseModel):
    document_id: UUID
    status: DocumentStatus
    current_stage: str | None = None
    failed_stage: str | None = None
    error_message: str | None = None
    page_count: int
    extracted_page_count: int = 0
    ocr_page_count: int = 0
    block_count: int
    section_count: int = 0
    chunk_count: int
    semantic_status: str = "PENDING_AI"
    processing_attempts: int
    processing_started_at: datetime | None = None
    processed_at: datetime | None = None
    jobs: list[ProcessingJobResponse] = Field(default_factory=list)


class DocumentPageResponse(ORMModel):
    id: UUID
    page_number: int
    raw_text: str
    char_count: int
    extraction_method: ExtractionMethod
    page_metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentBlockResponse(ORMModel):
    id: UUID
    page_number: int
    block_index: int
    block_type: str
    heading_level: int | None = None
    text: str
    source: str | None = None


class DocumentChunkResponse(ORMModel):
    id: UUID
    chunk_index: int
    text: str
    char_count: int
    source_pages: list[int] = Field(default_factory=list)
    sections: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class StructureSectionNode(BaseModel):
    title: str
    level: int
    start_page: int
    end_page: int
    source: str | None = None
    block_index: int
    children: list["StructureSectionNode"] = Field(default_factory=list)


class DocumentStructureResponse(BaseModel):
    document_id: UUID
    title: str
    status: DocumentStatus
    page_count: int
    section_count: int
    block_count: int
    block_type_counts: dict[str, int] = Field(default_factory=dict)
    sections: list[StructureSectionNode] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class SourceReferenceResponse(ORMModel):
    id: UUID
    document_id: UUID
    chunk_id: UUID
    page_number: int
    excerpt: str | None = None
    extraction_method: str | None = None


class ConceptKnowledgeResponse(BaseModel):
    id: UUID
    name: str
    normalized_name: str
    origin: str
    definition: str | None = None
    explanation: str | None = None
    difficulty: int
    confidence: float
    order_index: int
    has_conflict: bool
    is_duplicate_candidate: bool
    learning_elements: dict[str, Any] = Field(default_factory=dict)
    source_references: list[SourceReferenceResponse] = Field(default_factory=list)


class TopicKnowledgeResponse(BaseModel):
    id: UUID
    title: str
    summary: str | None = None
    difficulty: int
    order_index: int
    concepts: list[ConceptKnowledgeResponse] = Field(default_factory=list)
    source_references: list[SourceReferenceResponse] = Field(default_factory=list)


class ChapterKnowledgeResponse(BaseModel):
    id: UUID
    title: str
    summary: str | None = None
    order_index: int
    start_page: int | None = None
    end_page: int | None = None
    topics: list[TopicKnowledgeResponse] = Field(default_factory=list)


class SubjectKnowledgeResponse(BaseModel):
    id: UUID
    name: str
    description: str | None = None
    order_index: int
    chapters: list[ChapterKnowledgeResponse] = Field(default_factory=list)


class SemanticExtractionInfo(BaseModel):
    status: str
    provider: str
    message: str


class DocumentKnowledgeResponse(BaseModel):
    document_id: UUID
    title: str
    document_status: DocumentStatus
    semantic_extraction: SemanticExtractionInfo
    subjects: list[SubjectKnowledgeResponse] = Field(default_factory=list)
    totals: dict[str, int] = Field(default_factory=dict)
