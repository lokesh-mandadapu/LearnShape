from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.document import (
    Document,
    DocumentBlock,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    ProcessingJob,
)
from app.repositories.base import BaseRepository


class DocumentRepository(BaseRepository[Document]):
    def __init__(self, db: Session) -> None:
        super().__init__(db, Document)

    def get_for_user(self, document_id: UUID, user_id: UUID) -> Document | None:
        stmt = select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
            or_(Document.expires_at.is_(None), Document.expires_at > utcnow()),
        )
        return self.db.scalar(stmt)

    def find_by_hash_for_user(self, sha256_hash: str, user_id: UUID) -> Document | None:
        stmt = (
            select(Document)
            .where(
                Document.user_id == user_id,
                Document.sha256_hash == sha256_hash,
                or_(Document.expires_at.is_(None), Document.expires_at > utcnow()),
            )
            .order_by(Document.created_at.desc())
        )
        return self.db.scalar(stmt)

    def list_for_user(
        self,
        user_id: UUID,
        *,
        status: DocumentStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Document], int]:
        not_expired = or_(Document.expires_at.is_(None), Document.expires_at > utcnow())
        base = select(Document).where(Document.user_id == user_id, not_expired)
        count_stmt = select(func.count(Document.id)).where(
            Document.user_id == user_id,
            not_expired,
        )

        if status is not None:
            base = base.where(Document.status == status)
            count_stmt = count_stmt.where(Document.status == status)

        total = int(self.db.scalar(count_stmt) or 0)
        items = list(
            self.db.scalars(
                base.order_by(Document.created_at.desc()).limit(limit).offset(offset)
            ).all()
        )
        return items, total

    def get_pages(self, document_id: UUID) -> list[DocumentPage]:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return list(self.db.scalars(stmt).all())

    def get_blocks(self, document_id: UUID) -> list[DocumentBlock]:
        stmt = (
            select(DocumentBlock)
            .where(DocumentBlock.document_id == document_id)
            .order_by(DocumentBlock.block_index)
        )
        return list(self.db.scalars(stmt).all())

    def get_chunks(self, document_id: UUID) -> list[DocumentChunk]:
        stmt = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        )
        return list(self.db.scalars(stmt).all())

    def get_latest_jobs(self, document_id: UUID, limit: int = 10) -> list[ProcessingJob]:
        stmt = (
            select(ProcessingJob)
            .where(ProcessingJob.document_id == document_id)
            .order_by(ProcessingJob.created_at.desc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt).all())
