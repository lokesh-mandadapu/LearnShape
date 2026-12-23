from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.content import RepresentationType
from app.models.user import User
from app.schemas.learning import (
    LearningContentResponse,
    LearningSessionCreate,
    LearningSessionResponse,
    MasteryResponse,
    PracticeAnswerRequest,
    PracticeAnswerResponse,
    PracticeQuestionResponse,
    PracticeRequest,
    QuestionBankStatusResponse,
    RecommendationResponse,
    UnderstandingRequest,
    LearningHistoryResponse,
    DashboardResponse,
)
from app.services.learning_service import LearningService
from app.services.ai_service import GeminiProvider
from app.services.question_bank import QuestionBankGenerator

router = APIRouter(prefix="/learning", tags=["learning"])


@router.post("/sessions", response_model=LearningSessionResponse)
def create_learning_session(
    payload: LearningSessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LearningSessionResponse:
    session = LearningService(db).create_session(
        current_user.id,
        payload.concept_id,
        payload.document_id,
        payload.intention,
    )
    return LearningSessionResponse(
        id=session.id,
        concept_id=session.concept_id,
        document_id=session.document_id,
        intention=session.intention.value,
        status=session.status.value,
        session_data=session.session_data,
        created_at=session.created_at,
    )


@router.get("/concepts/{concept_id}/content", response_model=list[LearningContentResponse])
def get_learning_content(
    concept_id: UUID,
    intention: str = Query(default="LEARN_IT"),
    difficulty: int = Query(default=2, ge=1, le=5),
    representation: RepresentationType | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LearningContentResponse]:
    rows = LearningService(db).get_content(
        current_user.id,
        concept_id,
        representation,
        difficulty,
        intention,
    )
    return [
        LearningContentResponse(
            id=row.id,
            concept_id=row.concept_id,
            representation_type=row.representation_type.value,
            title=row.title,
            difficulty=row.difficulty,
            body=row.body,
            source_refs=row.source_refs,
            prompt_version=row.prompt_version,
            ai_provider=row.ai_provider,
            ai_model=row.ai_model,
        )
        for row in rows
    ]


@router.post("/concepts/{concept_id}/practice", response_model=list[PracticeQuestionResponse])
def generate_practice(
    concept_id: UUID,
    payload: PracticeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[PracticeQuestionResponse]:
    question_bank = None
    if settings.ai_provider == "gemini" and settings.is_ai_configured:
        try:
            question_bank = QuestionBankGenerator(
                GeminiProvider(settings.model_copy(update={"ai_max_retries": 0})),
                settings.ai_model or "gemini-3.5-flash-lite",
            )
        except RuntimeError as exc:
            raise HTTPException(
                status_code=503,
                detail="Gemini question generation is unavailable. Please try again later.",
            ) from exc
    rows = LearningService(db, question_bank, settings).generate_practice(
        current_user.id,
        concept_id,
        payload.count,
        payload.difficulty,
        payload.question_types,
    )
    return [
        PracticeQuestionResponse(
            id=row.id,
            question_type=row.question_type.value,
            prompt=row.prompt,
            options=row.options,
            difficulty=row.difficulty,
            explanation=row.explanation,
            hints=row.hints,
            source_refs=row.source_refs,
        )
        for row in rows
    ]


@router.get("/concepts/{concept_id}/question-bank", response_model=QuestionBankStatusResponse)
def get_question_bank_status(
    concept_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuestionBankStatusResponse:
    return QuestionBankStatusResponse(
        **LearningService(db).question_bank_status(current_user.id, concept_id)
    )


@router.post("/practice/attempt", response_model=PracticeAnswerResponse)
def submit_practice_answer(
    payload: PracticeAnswerRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PracticeAnswerResponse:
    result = LearningService(db).submit_answer(
        current_user.id,
        payload.question_id,
        payload.session_id,
        payload.answer,
        payload.time_spent_ms,
    )
    return PracticeAnswerResponse(**result)


@router.get("/mastery", response_model=list[MasteryResponse])
def get_mastery(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[MasteryResponse]:
    return [MasteryResponse(**row) for row in LearningService(db).mastery_for_user(current_user.id)]


@router.get("/recommendations", response_model=list[RecommendationResponse])
def get_recommendations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RecommendationResponse]:
    rows = LearningService(db).recommendations_for_user(current_user.id)
    return [
        RecommendationResponse(
            id=row.id,
            concept_id=row.concept_id,
            action_type=row.action_type,
            recommended_representation=row.recommended_representation,
            priority=row.priority,
            reason=row.reason,
            evidence=row.evidence,
        )
        for row in rows
    ]


@router.post("/understanding")
def record_understanding(
    payload: UnderstandingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return LearningService(db).record_understanding(
        current_user.id,
        payload.session_id,
        payload.understood,
        payload.representation,
    )


@router.get("/history", response_model=list[LearningHistoryResponse])
def get_learning_history(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[LearningHistoryResponse]:
    return [
        LearningHistoryResponse(**row)
        for row in LearningService(db).learning_history(current_user.id, limit)
    ]


@router.get("/dashboard", response_model=DashboardResponse)
def get_learning_dashboard(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    return DashboardResponse(**LearningService(db).dashboard(current_user.id))
