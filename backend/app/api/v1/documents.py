from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.document import DocumentStatus
from app.models.user import User
from app.schemas.document import (
    DocumentChunkResponse,
    DocumentKnowledgeResponse,
    DocumentListResponse,
    DocumentPageResponse,
    DocumentResponse,
    DocumentStatusResponse,
    DocumentStructureResponse,
)
from app.services.document_service import DocumentService
from app.storage.base import StorageBackend
from app.storage.factory import get_storage_backend

router = APIRouter(prefix="/documents", tags=["documents"])


def _get_service(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: StorageBackend = Depends(get_storage_backend),
) -> DocumentService:
    return DocumentService(db, settings, storage)


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    return await service.upload_document(
        user_id=current_user.id,
        file=file,
        title=title,
        background_tasks=background_tasks,
    )


@router.get("", response_model=DocumentListResponse)
def list_documents(
    status_filter: DocumentStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentListResponse:
    return service.list_documents(
        current_user.id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    return service.get_document(document_id, current_user.id)


@router.get("/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentStatusResponse:
    return service.get_status(document_id, current_user.id)


@router.get("/{document_id}/pages", response_model=list[DocumentPageResponse])
def get_document_pages(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> list[DocumentPageResponse]:
    return service.get_pages(document_id, current_user.id)


@router.get("/{document_id}/chunks", response_model=list[DocumentChunkResponse])
def get_document_chunks(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> list[DocumentChunkResponse]:
    return service.get_chunks(document_id, current_user.id)


@router.get("/{document_id}/structure", response_model=DocumentStructureResponse)
def get_document_structure(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentStructureResponse:
    return service.get_structure(document_id, current_user.id)


@router.get("/{document_id}/knowledge", response_model=DocumentKnowledgeResponse)
def get_document_knowledge(
    document_id: UUID,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentKnowledgeResponse:
    return service.get_knowledge(document_id, current_user.id)


@router.post("/{document_id}/retry", response_model=DocumentResponse)
def retry_document_processing(
    document_id: UUID,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    service: DocumentService = Depends(_get_service),
) -> DocumentResponse:
    return service.retry_processing(
        document_id,
        current_user.id,
        background_tasks=background_tasks,
    )
