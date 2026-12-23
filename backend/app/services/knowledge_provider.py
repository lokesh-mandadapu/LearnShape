from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.config import Settings


@dataclass
class SemanticExtractionResult:
    """Result from a provider-independent semantic knowledge extractor."""

    status: str  # "PENDING_AI" | "UNAVAILABLE" | "COMPLETED" | "FAILED"
    provider: str
    message: str
    concepts: list[dict[str, Any]] = field(default_factory=list)


class SemanticKnowledgeProvider(Protocol):
    """Interface for future AI-powered semantic concept extraction (Prompt 6+)."""

    provider_name: str

    def extract_semantics(
        self,
        *,
        document_title: str,
        chunks: list[dict[str, Any]],
    ) -> SemanticExtractionResult:
        ...


class DisabledSemanticProvider:
    """Explicit no-AI provider used when `AI_PROVIDER=none` or credentials are absent.

    Never fabricates concepts, summaries, or relationships.
    """

    def __init__(self, provider_name: str, status: str, message: str) -> None:
        self.provider_name = provider_name
        self._status = status
        self._message = message

    def extract_semantics(
        self,
        *,
        document_title: str,
        chunks: list[dict[str, Any]],
    ) -> SemanticExtractionResult:
        return SemanticExtractionResult(
            status=self._status,
            provider=self.provider_name,
            message=self._message,
            concepts=[],
        )


def get_semantic_knowledge_provider(settings: Settings) -> SemanticKnowledgeProvider:
    """Return the configured semantic knowledge provider."""
    if settings.ai_provider == "none":
        return DisabledSemanticProvider(
            provider_name="none",
            status="PENDING_AI",
            message=(
                "Semantic concept extraction is pending AI configuration (AI_PROVIDER=none). "
                "Structural hierarchy and source-grounded excerpts are available now."
            ),
        )

    if not settings.is_ai_configured:
        return DisabledSemanticProvider(
            provider_name=settings.ai_provider,
            status="UNAVAILABLE",
            message=(
                f"AI provider '{settings.ai_provider}' is selected but missing API credentials. "
                "Semantic extraction was skipped without fabricating concepts."
            ),
        )

    if settings.ai_provider == "gemini":
        try:
            from app.services.ai_service import GeminiSemanticProvider
            return GeminiSemanticProvider(settings)
        except Exception as exc:
            return DisabledSemanticProvider(
                provider_name="gemini",
                status="FAILED",
                message=f"Gemini semantic provider could not be initialized: {exc}",
            )

    return DisabledSemanticProvider(
        provider_name=settings.ai_provider,
        status="UNAVAILABLE",
        message=f"AI provider '{settings.ai_provider}' is not implemented.",
    )
