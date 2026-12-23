import asyncio
import json
import logging
import random
from typing import Any, Protocol

from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.exceptions import AIQuotaError
from app.services.knowledge_provider import SemanticExtractionResult

logger = logging.getLogger(__name__)


class _SemanticConcept(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    definition: str = Field(min_length=10, max_length=1200)
    source_chunk_ids: list[str] = Field(default_factory=list)
    source_page_numbers: list[int] = Field(default_factory=list)


class _SemanticResult(BaseModel):
    concepts: list[_SemanticConcept] = Field(default_factory=list)
    summaries: list[str] = Field(default_factory=list)


class AIContentProvider(Protocol):
    provider_name: str

    async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict[str, Any]:
        ...


class GeminiProvider:
    provider_name = "gemini"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model = settings.ai_model or "gemini-3.5-flash-lite"
        try:
            from google import genai
            self._client = genai.Client(api_key=settings.ai_api_key)
        except Exception as exc:
            logger.error("Gemini SDK client initialization failed (%s).", type(exc).__name__)
            raise RuntimeError("Official google-genai SDK is unavailable.") from None

    async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict[str, Any]:
        attempts = self.settings.ai_max_retries + 1
        for attempt in range(attempts):
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._client.models.generate_content,
                        model=self.model,
                        contents=prompt,
                        config={
                            "response_mime_type": "application/json",
                            "temperature": 0.2,
                            "max_output_tokens": max_output_tokens,
                        },
                    ),
                    timeout=self.settings.ai_timeout_seconds,
                )
            except Exception as exc:
                status_code = getattr(exc, "code", None)
                provider_status = str(getattr(exc, "status", "")).upper()
                if status_code == 429 or provider_status in {"RESOURCE_EXHAUSTED", "QUOTA_EXCEEDED"}:
                    logger.warning("Gemini provider quota is exhausted (%s).", type(exc).__name__)
                    raise AIQuotaError(
                        "The Gemini provider quota is exhausted. Try again after the quota resets."
                    ) from None
                logger.warning(
                    "Gemini provider request failed on attempt %d/%d (%s).",
                    attempt + 1,
                    attempts,
                    type(exc).__name__,
                )
                if attempt + 1 == attempts:
                    raise RuntimeError("Gemini provider request failed after retries.") from None
                await asyncio.sleep((2 ** attempt) + random.uniform(0, 0.25))
                continue

            try:
                response_text = getattr(result, "text", None)
            except Exception as exc:
                logger.warning(
                    "Gemini response text could not be read on attempt %d/%d (%s).",
                    attempt + 1,
                    attempts,
                    type(exc).__name__,
                )
                if attempt + 1 == attempts:
                    raise ValueError("Gemini response text could not be read after retries.") from None
                await asyncio.sleep((2 ** attempt) + random.uniform(0, 0.25))
                continue
            if not isinstance(response_text, str) or not response_text.strip():
                logger.warning("Gemini returned an empty response on attempt %d/%d.", attempt + 1, attempts)
                if attempt + 1 == attempts:
                    raise ValueError("Gemini returned an empty response after retries.")
                await asyncio.sleep((2 ** attempt) + random.uniform(0, 0.25))
                continue
            try:
                return json.loads(response_text)
            except (json.JSONDecodeError, TypeError):
                logger.warning("Gemini returned malformed JSON on attempt %d/%d.", attempt + 1, attempts)
                if attempt + 1 == attempts:
                    raise ValueError("Gemini returned malformed JSON after retries.") from None
                await asyncio.sleep((2 ** attempt) + random.uniform(0, 0.25))


class GeminiSemanticProvider:
    provider_name = "gemini"

    def __init__(self, settings: Settings) -> None:
        self.provider = GeminiProvider(settings)

    def extract_semantics(
        self,
        *,
        document_title: str,
        chunks: list[dict[str, Any]],
    ) -> SemanticExtractionResult:
        selected = chunks[:12]
        source_text = "\n\n".join(
            f"[chunk_id={c['id']} pages={c['source_pages']}]\n{c['text'][:1800]}"
            for c in selected
        )
        prompt = (
            "Extract meaningful concepts and grounded definitions from the selected source only. "
            "Do not invent facts or citations. Return JSON with a concepts array; each concept has "
            "name, definition, source_chunk_ids, source_page_numbers.\n\n"
            f"Document title: {document_title}\n\nSOURCE:\n{source_text}"
        )
        try:
            payload = asyncio.run(self.provider.generate_json(prompt, max_output_tokens=3000))
            parsed = _SemanticResult.model_validate(payload)
            concepts = [c.model_dump() for c in parsed.concepts]
            return SemanticExtractionResult(
                status="COMPLETED",
                provider="gemini",
                message=f"Gemini extracted {len(concepts)} source-grounded concepts.",
                concepts=concepts,
            )
        except Exception as exc:
            return SemanticExtractionResult(
                status="FAILED",
                provider="gemini",
                message=f"Gemini semantic extraction failed safely: {exc}",
                concepts=[],
            )
