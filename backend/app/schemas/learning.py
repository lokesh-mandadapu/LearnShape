from datetime import datetime
from typing import Any
from uuid import UUID
from app.models.game import GameType

from pydantic import BaseModel, Field


class LearningSessionCreate(BaseModel):
    concept_id: UUID | None = None
    document_id: UUID | None = None
    intention: str = "LEARN_IT"


class LearningSessionResponse(BaseModel):
    id: UUID
    concept_id: UUID | None
    document_id: UUID | None
    intention: str
    status: str
    session_data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class LearningContentResponse(BaseModel):
    id: UUID | None = None
    concept_id: UUID
    representation_type: str
    title: str
    difficulty: int
    body: dict[str, Any]
    source_refs: list[dict[str, Any]]
    prompt_version: str = "deterministic-v1"
    ai_provider: str | None = None
    ai_model: str | None = None


class PracticeRequest(BaseModel):
    count: int = Field(default=5, ge=1, le=20)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    question_types: list[str] = Field(
        default_factory=lambda: ["mcq", "short_answer"],
        min_length=1,
        max_length=7,
    )


class PracticeQuestionResponse(BaseModel):
    id: UUID
    question_type: str
    prompt: str
    options: list[dict[str, Any]] = Field(default_factory=list)
    difficulty: int
    explanation: str | None = None
    hints: list[str] = Field(default_factory=list)
    source_refs: list[dict[str, Any]] = Field(default_factory=list)


class QuestionBankStatusResponse(BaseModel):
    concept_id: UUID
    total_questions: int
    unseen_questions: int
    target_count: int
    status: str
    source_insufficient: bool = False
    message: str | None = None
    by_difficulty: dict[str, int] = Field(default_factory=dict)


class PracticeAnswerRequest(BaseModel):
    question_id: UUID
    answer: Any
    session_id: UUID | None = None
    time_spent_ms: int = Field(default=0, ge=0)


class PracticeAnswerResponse(BaseModel):
    attempt_id: UUID
    is_correct: bool
    score: float
    feedback: dict[str, Any]
    mastery: dict[str, Any]


class MasteryResponse(BaseModel):
    concept_id: UUID
    concept_name: str
    level: str
    mastery_score: float
    total_attempts: int
    correct_attempts: int
    recent_accuracy: float
    consecutive_incorrect: int
    consecutive_correct: int
    last_practiced_at: datetime | None = None


class RecommendationResponse(BaseModel):
    id: UUID
    concept_id: UUID
    action_type: str
    recommended_representation: str | None = None
    priority: int
    reason: str
    evidence: dict[str, Any]


class QuizSessionCreate(BaseModel):
    document_id: UUID | None = None
    concept_id: UUID | None = None
    difficulty: int = Field(default=1, ge=1, le=5)
    game_type: GameType = GameType.QUIZ_CHALLENGE
    timer_seconds: int = Field(default=0, ge=0, le=300)


class QuizSessionResponse(BaseModel):
    id: UUID
    game_type: str
    difficulty: int
    status: str
    level_reached: int
    score: int
    timer_seconds: int = 0
    question_count: int = 0
    document_id: UUID | None = None
    concept_id: UUID | None = None
    summary: dict[str, Any] = Field(default_factory=dict)


class GameAttemptSummary(BaseModel):
    question_id: UUID | None
    round_number: int
    is_correct: bool


class GameSessionStateResponse(QuizSessionResponse):
    correct_count: int
    incorrect_count: int
    summary: dict[str, Any]
    attempts: list[GameAttemptSummary] = Field(default_factory=list)
    game_state: dict[str, Any] = Field(default_factory=dict)


class GameProgressionResponse(BaseModel):
    unlocked_level: int
    highest_completed_level: int
    completed_levels: list[int] = Field(default_factory=list)
    level_results: list[dict[str, Any]] = Field(default_factory=list)
    best_scores: dict[str, int] = Field(default_factory=dict)


class GameCompletionRequest(BaseModel):
    won: bool


class QuizAttemptRequest(BaseModel):
    game_session_id: UUID
    question_id: UUID
    answer: Any
    round_number: int = Field(default=1, ge=1, le=5)
    time_spent_ms: int = Field(default=0, ge=0)
    game_state: dict[str, Any] = Field(default_factory=dict)


class QuizAttemptResponse(BaseModel):
    game_session_id: UUID
    is_correct: bool
    score: float
    points_earned: int
    level_reached: int
    session_score: int
    feedback: dict[str, Any]
    mastery: dict[str, Any]


class UnderstandingRequest(BaseModel):
    session_id: UUID
    understood: bool
    representation: str | None = None


class LearningHistoryResponse(BaseModel):
    attempt_id: UUID
    concept_id: UUID
    concept_name: str
    question_prompt: str
    is_correct: bool
    score: float
    difficulty: int
    attempted_at: datetime


class DashboardResponse(BaseModel):
    progress: dict[str, Any]
    mastery: list[dict[str, Any]]
    weak_topics: list[dict[str, Any]]
    recent_activity: list[dict[str, Any]]
    recent_documents: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
