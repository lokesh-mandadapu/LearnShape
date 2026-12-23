from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.models.document import (
    DocumentBlock,
    DocumentChunk,
    DocumentPage,
)
from app.models.knowledge import Chapter, Concept, SourceReference, Subject, Topic


class KnowledgeRepository:
    """Queries and lifecycle helpers for document-derived knowledge records."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def clear_derived_document_data(self, document_id: UUID) -> None:
        """Delete derived extraction and knowledge rows for a document before retry.

        Preserves the `Document` row itself, its `ProcessingJob` audit history,
        and the original uploaded PDF file in storage.
        """
        self.db.execute(delete(SourceReference).where(SourceReference.document_id == document_id))
        self.db.execute(delete(Concept).where(Concept.document_id == document_id))
        self.db.execute(delete(Subject).where(Subject.document_id == document_id))
        self.db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        self.db.execute(delete(DocumentBlock).where(DocumentBlock.document_id == document_id))
        self.db.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
        self.db.flush()

    def get_document_knowledge_tree(self, document_id: UUID) -> list[Subject]:
        stmt = (
            select(Subject)
            .where(Subject.document_id == document_id)
            .options(
                selectinload(Subject.chapters)
                .selectinload(Chapter.topics)
                .selectinload(Topic.source_references),
                selectinload(Subject.chapters)
                .selectinload(Chapter.topics)
                .selectinload(Topic.concepts)
                .selectinload(Concept.source_references),
            )
            .order_by(Subject.order_index)
        )
        return list(self.db.scalars(stmt).unique().all())
