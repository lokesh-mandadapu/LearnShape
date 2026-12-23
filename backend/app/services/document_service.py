import logging
from pathlib import Path
from datetime import timedelta
from uuid import UUID

from fastapi import BackgroundTasks, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, NotFoundError, RateLimitError
from app.db.base import utcnow
from app.models.document import (
    Document,
    DocumentStatus,
    ProcessingJobStatus,
    ProcessingStage,
)
from app.models.user import User
from app.repositories.document_repo import DocumentRepository
from app.repositories.knowledge_repo import KnowledgeRepository
from app.services.guest_service import consume_guest_ai_request
from app.schemas.document import (
    ChapterKnowledgeResponse,
    ConceptKnowledgeResponse,
    DocumentBlockResponse,
    DocumentChunkResponse,
    DocumentKnowledgeResponse,
    DocumentListResponse,
    DocumentPageResponse,
    DocumentResponse,
    DocumentStatusResponse,
    DocumentStructureResponse,
    ProcessingJobResponse,
    SemanticExtractionInfo,
    SourceReferenceResponse,
    StructureSectionNode,
    SubjectKnowledgeResponse,
    TopicKnowledgeResponse,
)
from app.services.document_orchestrator import (
    process_document_pipeline,
    run_pipeline_in_background,
)
from app.services.pdf_validation import (
    derive_document_title,
    inspect_pdf_file,
    sanitize_filename,
    store_and_hash_pdf_stream,
    validate_pdf_header_and_extension,
)
from app.services.structure_service import LAYOUT_LIMITATIONS, build_section_tree
from app.storage.base import StorageBackend

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = {
    DocumentStatus.UPLOADED,
    DocumentStatus.QUEUED,
    DocumentStatus.PROCESSING,
    DocumentStatus.EXTRACTING,
    DocumentStatus.STRUCTURING,
    DocumentStatus.CHUNKING,
    DocumentStatus.ORGANIZING,
    DocumentStatus.ANALYZING,
}


class DocumentService:
    """Orchestrates authenticated document ingestion, retrieval, structure, and knowledge APIs."""

    def __init__(
        self,
        db: Session,
        settings: Settings,
        storage: StorageBackend,
    ) -> None:
        self.db = db
        self.settings = settings
        self.storage = storage
        self.doc_repo = DocumentRepository(db)
        self.knowledge_repo = KnowledgeRepository(db)

    def _get_owned_document(self, document_id: UUID, user_id: UUID) -> Document:
        doc = self.doc_repo.get_for_user(document_id, user_id)
        if doc is None:
            raise NotFoundError("Document not found.")
        return doc

    async def upload_document(
        self,
        *,
        user_id: UUID,
        file: UploadFile,
        title: str | None = None,
        background_tasks: BackgroundTasks | None = None,
        process_sync: bool = False,
    ) -> DocumentResponse:
        try:
            owner = self.db.scalar(select(User).where(User.id == user_id).with_for_update())
            if owner is None:
                raise NotFoundError("User session not found.")
            if owner.is_guest:
                active_uploads = self.db.scalar(
                    select(func.count(Document.id)).where(
                        Document.user_id == user_id,
                        Document.status.in_(_ACTIVE_STATUSES),
                        or_(Document.expires_at.is_(None), Document.expires_at > utcnow()),
                    )
                ) or 0
                if active_uploads >= self.settings.max_active_uploads_per_guest:
                    raise RateLimitError(
                        "Guest sessions can have at most "
                        f"{self.settings.max_active_uploads_per_guest} active uploads."
                    )
        except (AppError, SQLAlchemyError):
            await file.close()
            raise

        try:
            header = await file.read(5)
            validate_pdf_header_and_extension(file.filename, header)
            await file.seek(0)

            upload_settings = self.settings
            if owner.is_guest and upload_settings.max_upload_size_mb > 15:
                upload_settings = upload_settings.model_copy(update={"max_upload_size_mb": 15})
            storage_key, size_bytes, sha256_hash = store_and_hash_pdf_stream(
                file.file,
                storage=self.storage,
                settings=upload_settings,
            )
        finally:
            await file.close()

        # Deep PDF integrity validation before accepting the document for processing.
        try:
            pdf_info = inspect_pdf_file(Path(self.storage.resolve_path(storage_key)))
        except Exception:
            self.storage.delete(storage_key)
            raise

        sanitized_name = sanitize_filename(file.filename)
        resolved_title = derive_document_title(sanitized_name, title)

        duplicate = self.doc_repo.find_by_hash_for_user(sha256_hash, user_id)
        if duplicate is not None:
            self.storage.delete(storage_key)
            raise ConflictError(
                f"This PDF has already been uploaded as document {duplicate.id}.",
            )

        if owner.is_guest and self.settings.is_ai_configured:
            try:
                consume_guest_ai_request(self.db, user_id, self.settings)
            except (AppError, SQLAlchemyError):
                self.storage.delete(storage_key)
                raise

        doc = Document(
            user_id=user_id,
            title=resolved_title,
            original_filename=sanitized_name,
            content_type="application/pdf",
            size_bytes=size_bytes,
            sha256_hash=sha256_hash,
            storage_backend=self.storage.name,
            storage_key=storage_key,
            status=DocumentStatus.QUEUED,
            page_count=pdf_info["page_count"],
            expires_at=(
                utcnow() + timedelta(hours=self.settings.guest_document_expiry_hours)
                if owner.is_guest
                else None
            ),
            semantic_status="PENDING_AI" if self.settings.ai_provider == "none" else "UNAVAILABLE",
            doc_metadata={"pdf_metadata": pdf_info["pdf_metadata"]},
        )
        self.doc_repo.add(doc)
        self.db.commit()
        self.db.refresh(doc)

        logger.info("Uploaded document id=%s user=%s pages=%s", doc.id, user_id, doc.page_count)

        if process_sync:
            doc = process_document_pipeline(
                self.db,
                doc.id,
                storage=self.storage,
                settings=self.settings,
            )
        elif background_tasks is not None:
            background_tasks.add_task(
                run_pipeline_in_background,
                doc.id,
                storage=self.storage,
                settings=self.settings,
            )

        return DocumentResponse.model_validate(doc)

    def list_documents(
        self,
        user_id: UUID,
        *,
        status: DocumentStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> DocumentListResponse:
        items, total = self.doc_repo.list_for_user(
            user_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return DocumentListResponse(
            items=[DocumentResponse.model_validate(doc) for doc in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_document(self, document_id: UUID, user_id: UUID) -> DocumentResponse:
        doc = self._get_owned_document(document_id, user_id)
        return DocumentResponse.model_validate(doc)

    def get_status(self, document_id: UUID, user_id: UUID) -> DocumentStatusResponse:
        doc = self._get_owned_document(document_id, user_id)
        jobs = self.doc_repo.get_latest_jobs(doc.id, limit=20)
        current_stage = jobs[0].stage.value if jobs else ProcessingStage.UPLOAD.value

        return DocumentStatusResponse(
            document_id=doc.id,
            status=doc.status,
            current_stage=current_stage,
            failed_stage=doc.failed_stage,
            error_message=doc.error_message,
            page_count=doc.page_count,
            extracted_page_count=doc.extracted_page_count,
            ocr_page_count=doc.ocr_page_count,
            block_count=doc.block_count,
            section_count=doc.section_count,
            chunk_count=doc.chunk_count,
            semantic_status=doc.semantic_status,
            processing_attempts=doc.processing_attempts,
            processing_started_at=doc.processing_started_at,
            processed_at=doc.processed_at,
            jobs=[ProcessingJobResponse.model_validate(job) for job in jobs],
        )

    def get_pages(self, document_id: UUID, user_id: UUID) -> list[DocumentPageResponse]:
        doc = self._get_owned_document(document_id, user_id)
        return [DocumentPageResponse.model_validate(p) for p in self.doc_repo.get_pages(doc.id)]

    def get_chunks(self, document_id: UUID, user_id: UUID) -> list[DocumentChunkResponse]:
        doc = self._get_owned_document(document_id, user_id)
        return [DocumentChunkResponse.model_validate(c) for c in self.doc_repo.get_chunks(doc.id)]

    def get_structure(self, document_id: UUID, user_id: UUID) -> DocumentStructureResponse:
        doc = self._get_owned_document(document_id, user_id)
        blocks = self.doc_repo.get_blocks(doc.id)
        tree = build_section_tree(blocks, doc.page_count)
        meta = doc.doc_metadata or {}
        type_counts = meta.get("block_type_counts")
        if not type_counts:
            type_counts = {}
            for b in blocks:
                type_counts[b.block_type] = type_counts.get(b.block_type, 0) + 1

        limitations = meta.get("limitations") or list(LAYOUT_LIMITATIONS)
        return DocumentStructureResponse(
            document_id=doc.id,
            title=doc.title,
            status=doc.status,
            page_count=doc.page_count,
            section_count=doc.section_count,
            block_count=doc.block_count,
            block_type_counts=type_counts,
            sections=[StructureSectionNode(**node) for node in tree],
            limitations=limitations,
        )

    def get_knowledge(self, document_id: UUID, user_id: UUID) -> DocumentKnowledgeResponse:
        doc = self._get_owned_document(document_id, user_id)
        subjects = self.knowledge_repo.get_document_knowledge_tree(doc.id)
        meta = doc.doc_metadata or {}

        provider = str(meta.get("semantic_provider") or self.settings.ai_provider)
        message = str(
            meta.get("semantic_message")
            or (
                "Semantic concept extraction is pending AI configuration. "
                "Only structurally derived hierarchy and source-grounded excerpts are returned."
            )
        )

        chapter_total = 0
        topic_total = 0
        concept_total = 0
        ref_total = 0

        subject_responses: list[SubjectKnowledgeResponse] = []
        for subject in subjects:
            ch_responses: list[ChapterKnowledgeResponse] = []
            for chapter in subject.chapters:
                chapter_total += 1
                t_responses: list[TopicKnowledgeResponse] = []
                for topic in chapter.topics:
                    topic_total += 1
                    c_responses: list[ConceptKnowledgeResponse] = []
                    for concept in topic.concepts:
                        concept_total += 1
                        c_refs = [
                            SourceReferenceResponse.model_validate(ref)
                            for ref in concept.source_references
                        ]
                        ref_total += len(c_refs)
                        origin = str((concept.learning_elements or {}).get("origin", "structural_heading"))
                        c_responses.append(
                            ConceptKnowledgeResponse(
                                id=concept.id,
                                name=concept.name,
                                normalized_name=concept.normalized_name,
                                origin=origin,
                                definition=concept.definition,
                                explanation=concept.explanation,
                                difficulty=concept.difficulty,
                                confidence=concept.confidence,
                                order_index=concept.order_index,
                                has_conflict=concept.has_conflict,
                                is_duplicate_candidate=concept.is_duplicate_candidate,
                                learning_elements=concept.learning_elements or {},
                                source_references=c_refs,
                            )
                        )
                    t_refs = [
                        SourceReferenceResponse.model_validate(ref)
                        for ref in topic.source_references
                        if ref.concept_id is None
                    ]
                    ref_total += len(t_refs)
                    t_responses.append(
                        TopicKnowledgeResponse(
                            id=topic.id,
                            title=topic.title,
                            summary=topic.summary,
                            difficulty=topic.difficulty,
                            order_index=topic.order_index,
                            concepts=c_responses,
                            source_references=t_refs,
                        )
                    )
                ch_responses.append(
                    ChapterKnowledgeResponse(
                        id=chapter.id,
                        title=chapter.title,
                        summary=chapter.summary,
                        order_index=chapter.order_index,
                        start_page=chapter.start_page,
                        end_page=chapter.end_page,
                        topics=t_responses,
                    )
                )
            subject_responses.append(
                SubjectKnowledgeResponse(
                    id=subject.id,
                    name=subject.name,
                    description=subject.description,
                    order_index=subject.order_index,
                    chapters=ch_responses,
                )
            )

        return DocumentKnowledgeResponse(
            document_id=doc.id,
            title=doc.title,
            document_status=doc.status,
            semantic_extraction=SemanticExtractionInfo(
                status=doc.semantic_status,
                provider=provider,
                message=message,
            ),
            subjects=subject_responses,
            totals={
                "subjects": len(subject_responses),
                "chapters": chapter_total,
                "topics": topic_total,
                "concepts": concept_total,
                "source_references": ref_total,
            },
        )

    def retry_processing(
        self,
        document_id: UUID,
        user_id: UUID,
        *,
        background_tasks: BackgroundTasks | None = None,
        process_sync: bool = False,
    ) -> DocumentResponse:
        doc = self._get_owned_document(document_id, user_id)

        if doc.status in _ACTIVE_STATUSES:
            raise ConflictError("Document is already being processed.")

        if not self.storage.exists(doc.storage_key):
            raise NotFoundError("Original PDF file is missing from storage and cannot be retried.")

        owner = self.db.get(User, user_id)
        if owner is not None and owner.is_guest and self.settings.is_ai_configured:
            consume_guest_ai_request(self.db, user_id, self.settings)

        doc.status = DocumentStatus.QUEUED
        doc.failed_stage = None
        doc.error_message = None
        self.db.commit()
        self.db.refresh(doc)

        if process_sync:
            doc = process_document_pipeline(
                self.db,
                doc.id,
                storage=self.storage,
                settings=self.settings,
            )
        elif background_tasks is not None:
            background_tasks.add_task(
                run_pipeline_in_background,
                doc.id,
                storage=self.storage,
                settings=self.settings,
            )

        return DocumentResponse.model_validate(doc)
