from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.learning import (
    GameCompletionRequest,
    GameProgressionResponse,
    GameSessionStateResponse,
    QuizAttemptRequest,
    QuizAttemptResponse,
    QuizSessionCreate,
    QuizSessionResponse,
)
from app.models.game import GameType
from app.services.learning_service import LearningService

router = APIRouter(prefix="/games", tags=["games"])


@router.get("/progression", response_model=GameProgressionResponse)
def get_game_progression(
    document_id: UUID,
    concept_id: UUID,
    game_type: GameType,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GameProgressionResponse:
    progression = LearningService(db).game_progression_for_user(
        current_user.id,
        document_id,
        concept_id,
        game_type,
    )
    return GameProgressionResponse(**progression)


def _session_state(session, attempts=()) -> GameSessionStateResponse:
    return GameSessionStateResponse(
        id=session.id,
        game_type=session.game_type.value,
        difficulty=session.difficulty,
        status=session.status.value,
        level_reached=session.level_reached,
        score=session.score,
        timer_seconds=int((session.config or {}).get("timer_seconds", 0)),
        question_count=int((session.config or {}).get("question_count", 0)),
        document_id=session.document_id,
        concept_id=(session.state or {}).get("concept_id"),
        correct_count=session.correct_count,
        incorrect_count=session.incorrect_count,
        summary=session.summary or {},
        game_state=(session.state or {}).get("run_state", {}),
        attempts=[
            {
                "question_id": attempt.question_id,
                "round_number": attempt.round_number,
                "is_correct": attempt.is_correct,
            }
            for attempt in attempts
        ],
    )


@router.get("/sessions", response_model=list[GameSessionStateResponse])
def list_game_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[GameSessionStateResponse]:
    sessions = LearningService(db).game_sessions_for_user(current_user.id)
    return [_session_state(session) for session in sessions]


@router.get("/sessions/{game_session_id}", response_model=GameSessionStateResponse)
def get_game_session(
    game_session_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GameSessionStateResponse:
    session, attempts = LearningService(db).game_session_state(current_user.id, game_session_id)
    return _session_state(session, attempts)


@router.post("/quiz/session", response_model=QuizSessionResponse)
def create_quiz_session(
    payload: QuizSessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuizSessionResponse:
    session = LearningService(db).create_quiz_session(
        current_user.id,
        payload.document_id,
        payload.concept_id,
        payload.difficulty,
        payload.game_type,
        require_source_refs=True,
        timer_seconds=payload.timer_seconds,
    )
    return QuizSessionResponse(
        id=session.id,
        game_type=session.game_type.value,
        difficulty=session.difficulty,
        status=session.status.value,
        level_reached=session.level_reached,
        score=session.score,
        timer_seconds=int((session.config or {}).get("timer_seconds", 0)),
        question_count=int((session.config or {}).get("question_count", 0)),
        document_id=session.document_id,
        concept_id=(session.state or {}).get("concept_id"),
        summary=session.summary or {},
    )


@router.post("/quiz/attempt", response_model=QuizAttemptResponse)
def submit_quiz_attempt(
    payload: QuizAttemptRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuizAttemptResponse:
    result = LearningService(db).submit_quiz_attempt(
        current_user.id,
        payload.game_session_id,
        payload.question_id,
        payload.answer,
        payload.round_number,
        payload.time_spent_ms,
        payload.game_state,
    )
    return QuizAttemptResponse(**result)


@router.post("/sessions", response_model=QuizSessionResponse)
def create_game_session(
    payload: QuizSessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuizSessionResponse:
    session = LearningService(db).create_quiz_session(
        current_user.id,
        payload.document_id,
        payload.concept_id,
        payload.difficulty,
        payload.game_type,
        require_source_refs=True,
        timer_seconds=payload.timer_seconds,
    )
    return QuizSessionResponse(
        id=session.id,
        game_type=session.game_type.value,
        difficulty=session.difficulty,
        status=session.status.value,
        level_reached=session.level_reached,
        score=session.score,
        timer_seconds=int((session.config or {}).get("timer_seconds", 0)),
        question_count=int((session.config or {}).get("question_count", 0)),
        document_id=session.document_id,
        concept_id=(session.state or {}).get("concept_id"),
        summary=session.summary or {},
    )


@router.post("/{game_session_id}/complete", response_model=QuizSessionResponse)
def complete_game_session(
    game_session_id: UUID,
    payload: GameCompletionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> QuizSessionResponse:
    session = LearningService(db).complete_game_session(
        current_user.id,
        game_session_id,
        payload.won if payload else None,
    )
    return QuizSessionResponse(
        id=session.id,
        game_type=session.game_type.value,
        difficulty=session.difficulty,
        status=session.status.value,
        level_reached=session.level_reached,
        score=session.score,
        timer_seconds=int((session.config or {}).get("timer_seconds", 0)),
        summary=session.summary or {},
    )
