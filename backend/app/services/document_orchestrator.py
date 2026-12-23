import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.db.base import utcnow
from app.db.session import get_session_factory
from app.models.document import (
    Document,
    DocumentBlock,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    ExtractionMethod,
    ProcessingJob,
    ProcessingJobStatus,
    ProcessingStage,
)
from app.repositories.knowledge_repo import KnowledgeRepository
from app.services.chunking_service import build_intelligent_chunks
from app.services.extraction_service import extract_pdf_pages
from app.services.knowledge_organization_service import organize_document_knowledge
from app.services.structure_service import analyze_document_structure
from app.storage.base import StorageBackend

logger = logging.getLogger(__name__)


def _start_job(db: Session, document: Document, stage: ProcessingStage) -> ProcessingJob:
    job = ProcessingJob(
        document_id=document.id,
        stage=stage,
        status=ProcessingJobStatus.RUNNING,
        attempt_number=document.processing_attempts,
        started_at=utcnow(),
    )
    db.add(job)
    db.flush()
    return job


def _finish_job(
    db: Session,
    job: ProcessingJob,
    *,
    status: ProcessingJobStatus,
    details: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> None:
    job.status = status
    job.completed_at = utcnow()
    if details is not None:
        job.stage_details = details
    if error_message is not None:
        job.error_message = error_message
    db.flush()


def process_document_pipeline(
    db: Session,
    document_id: UUID,
    *,
    storage: StorageBackend,
    settings: Settings,
) -> Document:
    """Run the full document intelligence pipeline idempotently inside safe transactions."""
    document = db.get(Document, document_id)
    if document is None:
        raise ValueError(f"Document {document_id} not found for processing.")

    now = utcnow()
    document.processing_attempts += 1
    document.processing_started_at = now
    document.processed_at = None
    document.failed_stage = None
    document.error_message = None
    document.status = DocumentStatus.EXTRACTING
    db.flush()

    # Clear previously derived data so retries never produce duplicate records.
    KnowledgeRepository(db).clear_derived_document_data(document.id)
    db.commit()

    current_stage = ProcessingStage.EXTRACTION
    active_job = _start_job(db, document, current_stage)
    active_job_id = active_job.id
    db.commit()

    try:
        # STAGE 1: Extraction + intelligent per-page OCR fallback
        pdf_path = Path(storage.resolve_path(document.storage_key))
        outcome = extract_pdf_pages(pdf_path, settings=settings)

        page_id_by_number: dict[int, UUID] = {}
        for p in outcome.pages:
            method_enum = ExtractionMethod.OCR if p.extraction_method == "ocr" else ExtractionMethod.PYMUPDF
            page_row = DocumentPage(
                document_id=document.id,
                page_number=p.page_number,
                raw_text=p.text,
                char_count=p.char_count,
                extraction_method=method_enum,
                page_metadata=p.metadata,
            )
            db.add(page_row)
            db.flush()
            page_id_by_number[p.page_number] = page_row.id

        document.page_count = outcome.page_count
        document.extracted_page_count = outcome.extracted_page_count
        document.ocr_page_count = outcome.ocr_page_count

        if outcome.extracted_page_count == 0:
            err = (
                "No readable text could be extracted from this PDF "
                f"({outcome.failed_page_count} failed, {outcome.empty_page_count} empty)."
            )
            _finish_job(
                db,
                active_job,
                status=ProcessingJobStatus.FAILED,
                error_message=err,
                details={
                    "page_count": outcome.page_count,
                    "extracted_page_count": 0,
                    "ocr_page_count": outcome.ocr_page_count,
                    "empty_page_count": outcome.empty_page_count,
                    "failed_page_count": outcome.failed_page_count,
                },
            )
            document.status = DocumentStatus.FAILED
            document.failed_stage = ProcessingStage.EXTRACTION.value
            document.error_message = err
            db.commit()
            return document

        _finish_job(
            db,
            active_job,
            status=ProcessingJobStatus.COMPLETED,
            details={
                "page_count": outcome.page_count,
                "extracted_page_count": outcome.extracted_page_count,
                "ocr_page_count": outcome.ocr_page_count,
                "empty_page_count": outcome.empty_page_count,
                "failed_page_count": outcome.failed_page_count,
            },
        )
        db.commit()

        # STAGE 2: Structure detection
        current_stage = ProcessingStage.STRUCTURING
        document.status = DocumentStatus.STRUCTURING
        active_job = _start_job(db, document, current_stage)
        active_job_id = active_job.id
        db.commit()

        processing_pages = [p.to_processing_dict() for p in outcome.pages if p.text]
        structure = analyze_document_structure(
            processing_pages,
            fallback_title=document.title,
            pdf_metadata=outcome.pdf_metadata,
        )

        for b in structure["blocks"]:
            db.add(
                DocumentBlock(
                    document_id=document.id,
                    page_id=page_id_by_number.get(b["page"]),
                    page_number=b["page"],
                    block_index=b["block_index"],
                    block_type=b["type"],
                    heading_level=b.get("level"),
                    text=b["text"],
                    source=b.get("source"),
                )
            )

        document.title = structure["title"]
        document.block_count = len(structure["blocks"])
        document.section_count = structure["section_count"]
        _finish_job(
            db,
            active_job,
            status=ProcessingJobStatus.COMPLETED,
            details={
                "block_count": len(structure["blocks"]),
                "section_count": structure["section_count"],
                "block_type_counts": structure["block_type_counts"],
            },
        )
        db.commit()

        # STAGE 3: Intelligent chunking
        current_stage = ProcessingStage.CHUNKING
        document.status = DocumentStatus.CHUNKING
        active_job = _start_job(db, document, current_stage)
        active_job_id = active_job.id
        db.commit()

        chunk_dicts = build_intelligent_chunks(
            structure["blocks"],
            max_chars=settings.chunk_max_chars,
            overlap_chars=settings.chunk_overlap_chars,
            min_chars=settings.chunk_min_chars,
        )

        chunk_rows: list[DocumentChunk] = []
        for ch in chunk_dicts:
            row = DocumentChunk(
                document_id=document.id,
                chunk_index=ch["chunk_index"],
                text=ch["text"],
                char_count=ch["char_count"],
                source_pages=ch["source_pages"],
                sections=ch["sections"],
                sources=ch["sources"],
            )
            db.add(row)
            db.flush()
            chunk_rows.append(row)

        document.chunk_count = len(chunk_rows)
        _finish_job(
            db,
            active_job,
            status=ProcessingJobStatus.COMPLETED,
            details={"chunk_count": len(chunk_rows)},
        )
        db.commit()

        # STAGE 4: Deterministic knowledge organization & provenance
        current_stage = ProcessingStage.ORGANIZATION
        document.status = DocumentStatus.ORGANIZING
        active_job = _start_job(db, document, current_stage)
        active_job_id = active_job.id
        db.commit()

        org_summary = organize_document_knowledge(
            db,
            document,
            blocks=structure["blocks"],
            chunks=chunk_rows,
            pdf_metadata=outcome.pdf_metadata,
            settings=settings,
        )

        document.semantic_status = org_summary["semantic_status"]
        document.doc_metadata = {
            **(document.doc_metadata or {}),
            "pdf_metadata": outcome.pdf_metadata,
            "block_type_counts": structure["block_type_counts"],
            "limitations": structure["limitations"],
            "semantic_provider": org_summary["semantic_provider"],
            "semantic_message": org_summary["semantic_message"],
            "empty_page_count": outcome.empty_page_count,
            "failed_page_count": outcome.failed_page_count,
        }

        _finish_job(
            db,
            active_job,
            status=ProcessingJobStatus.COMPLETED,
            details=org_summary,
        )

        document.processed_at = utcnow()
        document.status = (
            DocumentStatus.PARTIALLY_COMPLETED
            if outcome.failed_page_count > 0
            else DocumentStatus.COMPLETED
        )
        db.commit()
        db.refresh(document)
        logger.info(
            "Document %s processed status=%s pages=%s ocr=%s chunks=%s semantic=%s",
            document.id,
            document.status.value,
            document.page_count,
            document.ocr_page_count,
            document.chunk_count,
            document.semantic_status,
        )
        return document

    except AppError as exc:
        db.rollback()
        _mark_failed(db, document_id, current_stage, active_job_id, exc.message)
        return db.get(Document, document_id) or document
    except Exception as exc:
        db.rollback()
        logger.exception("Unexpected pipeline failure for document %s at %s: %s", document_id, current_stage, exc)
        _mark_failed(db, document_id, current_stage, active_job_id, "Document processing failed unexpectedly.")
        return db.get(Document, document_id) or document


def _mark_failed(
    db: Session,
    document_id: UUID,
    stage: ProcessingStage,
    job_id: UUID,
    safe_message: str,
) -> None:
    doc = db.get(Document, document_id)
    if doc is not None:
        doc.status = DocumentStatus.FAILED
        doc.failed_stage = stage.value
        doc.error_message = safe_message
        doc.processed_at = utcnow()

    job = db.get(ProcessingJob, job_id)
    if job is not None:
        job.status = ProcessingJobStatus.FAILED
        job.completed_at = utcnow()
        job.error_message = safe_message
    db.commit()


def run_pipeline_in_background(
    document_id: UUID,
    *,
    storage: StorageBackend,
    settings: Settings,
) -> None:
    """Entrypoint for FastAPI BackgroundTasks using a fresh independent DB session."""
    session = get_session_factory()()
    try:
        process_document_pipeline(session, document_id, storage=storage, settings=settings)
    finally:
        session.close()
