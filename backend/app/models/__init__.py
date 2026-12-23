"""SQLAlchemy ORM model registry (imported by Alembic and app startup)."""

from app.models.content import (
    LearningContent,
    LearningIntention,
    LearningSession,
    Question,
    QuestionAttempt,
    QuestionType,
    RepresentationType,
    SessionStatus,
)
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
from app.models.game import GameAttempt, GameSession, GameSessionStatus, GameType
from app.models.knowledge import (
    Chapter,
    Concept,
    ConceptRelationship,
    ConceptRelationType,
    SourceReference,
    Subject,
    Topic,
)
from app.models.learner import (
    AdaptiveRecommendation,
    LearnerMastery,
    MasteryHistory,
    MasteryLevel,
)
from app.models.user import GuestSessionQuota, RevokedToken, User, UserProfile

__all__ = [
    "AdaptiveRecommendation",
    "Chapter",
    "Concept",
    "ConceptRelationType",
    "ConceptRelationship",
    "Document",
    "DocumentBlock",
    "DocumentChunk",
    "DocumentPage",
    "DocumentStatus",
    "ExtractionMethod",
    "GameAttempt",
    "GameSession",
    "GameSessionStatus",
    "GameType",
    "GuestSessionQuota",
    "LearnerMastery",
    "LearningContent",
    "LearningIntention",
    "LearningSession",
    "MasteryHistory",
    "MasteryLevel",
    "ProcessingJob",
    "ProcessingJobStatus",
    "ProcessingStage",
    "Question",
    "QuestionAttempt",
    "QuestionType",
    "RepresentationType",
    "RevokedToken",
    "SessionStatus",
    "SourceReference",
    "Subject",
    "Topic",
    "User",
    "UserProfile",
]
