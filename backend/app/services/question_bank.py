import asyncio
import hashlib
import logging
import re
from collections import Counter
from collections.abc import Callable
from typing import Any, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.core.exceptions import AIQuotaError, RateLimitError
from app.models.content import Question, QuestionType

logger = logging.getLogger(__name__)


class JSONGenerator(Protocol):
    async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict[str, Any]:
        ...


class _Option(BaseModel):
    id: str = Field(min_length=1, max_length=16)
    text: str = Field(min_length=2, max_length=400)


class _GeneratedMCQ(BaseModel):
    prompt: str = Field(min_length=15, max_length=600)
    focus: str = Field(min_length=3, max_length=160)
    options: list[_Option] = Field(min_length=4, max_length=4)
    correct_option_id: str = Field(min_length=1, max_length=16)
    explanation: str = Field(min_length=15, max_length=1200)
    source_evidence_id: int = Field(ge=0)


class _GeneratedBatch(BaseModel):
    questions: list[Any] = Field(max_length=5)


class QuestionBatchError(RuntimeError):
    def __init__(self, message: str, partial_questions: list[Question] | None = None) -> None:
        super().__init__(message)
        self.partial_questions = partial_questions or []


class InsufficientSourceError(QuestionBatchError):
    pass


class QuestionQuotaError(QuestionBatchError):
    pass


_MAX_BATCH_ATTEMPTS = 2
QUESTION_BANK_GENERATION_VERSION = "source-grounded-mcq-v7"
_PROMPT_VERSION = QUESTION_BANK_GENERATION_VERSION
_PRODUCTION_INSTRUCTION = re.compile(
    r"\b(?:remov(?:e|ed|ing)|delet(?:e|ed|ing|ion)|hid(?:e|den|ing)|"
    r"export(?:ed|ing)?|format(?:ted|ting)?|clean(?:ing)?\s*up|cleanup)\b.{0,80}"
    r"\b(?:speaker\s+notes?|pdfs?|slides?|presentations?|headers?|footers?)\b"
    r"|\b(?:speaker\s+notes?|pdfs?|slides?|presentations?|headers?|footers?)\b.{0,80}"
    r"\b(?:remov(?:e|ed|ing)|delet(?:e|ed|ing|ion)|hid(?:e|den|ing)|"
    r"export(?:ed|ing)?|format(?:ted|ting)?|clean(?:ing)?\s*up|cleanup)\b",
    re.IGNORECASE,
)
_STOP_WORDS = {
    "about", "after", "also", "and", "are", "because", "been", "being", "between",
    "both", "can", "does", "during", "each", "from", "have", "into", "its", "more",
    "most", "only", "other", "over", "same", "some", "than", "that", "their", "them",
    "then", "there", "these", "they", "this", "through", "under", "using", "very",
    "what", "when", "where", "which", "while", "with", "would",
}
_FACT_RECALL_PROMPT = re.compile(
    r"^\s*(?:who\b|when\b|where\b|how many\b|what company\b|"
    r"what is one type\b|what are .{0,80} made up of\b|"
    r"which .{0,80} imported\b|which .{0,80} listed\b|"
    r"what does the source say\b|which statement matches\b)",
    re.IGNORECASE,
)
_DOCUMENT_CLEANUP_OPTION = re.compile(
    r"\b(?:remov(?:e|ed|ing)|delet(?:e|ed|ing)|exclud(?:e|ed|ing)|discard(?:ed|ing)?|"
    r"hid(?:e|es|den|ing)|trim(?:med|ming)?)\b.{0,60}"
    r"\b(?:unnecessary|irrelevant|blank|empty)\s+pages?\b",
    re.IGNORECASE,
)
_REJECTION_LABELS = {
    "answer_not_grounded_in_cited_evidence": "answer or explanation not grounded in its citation",
    "citation_or_educational_quality": "citation, concept relevance, option relevance, or explanation quality",
    "duplicate_prompt_or_focus": "duplicate question or learning objective",
    "invalid_question_schema": "invalid question structure",
    "invalid_source_evidence_id": "invalid source evidence citation",
    "reused_source_evidence": "more than one question used the same evidence",
}


def _rejection_feedback(reasons: Counter[str]) -> str:
    feedback: list[str] = []
    if reasons["invalid_question_schema"]:
        feedback.append(
            "Return each question with the exact required fields, four distinct options, "
            "one correct_option_id, and a numeric source_evidence_id."
        )
    if reasons["invalid_source_evidence_id"] or reasons["reused_source_evidence"]:
        feedback.append(
            "Use a valid, distinct source_evidence_id shown in the evidence block for each question."
        )
    if reasons["answer_not_grounded_in_cited_evidence"]:
        feedback.append(
            "Make the correct option and explanation directly follow from the cited evidence; "
            "reuse its relevant terms and do not add unstated facts."
        )
    if reasons["citation_or_educational_quality"]:
        feedback.append(
            "Ask a concept-specific why, how, effect, or supported application question rather "
            "than recall. Keep every distractor distinct, plausible, and related to the concept "
            "and source vocabulary; avoid unrelated topics or document-production material. "
            "Explain why the correct answer follows from the citation."
        )
    if reasons["duplicate_prompt_or_focus"]:
        feedback.append(
            "Choose a different learning objective and wording from the previously used questions."
        )
    return (
        "Validation feedback from the previous response:\n"
        + "\n".join(f"- {item}" for item in feedback)
        + "\n"
    )


def _rejection_summary(reasons: Counter[str]) -> str:
    return "; ".join(
        f"{_REJECTION_LABELS.get(reason, reason)} ({count})"
        for reason, count in sorted(reasons.items())
        if count
    )


def _tokens(value: str) -> set[str]:
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    return {
        part.casefold()
        for part in re.findall(r"[A-Za-z0-9]+", expanded)
        if part
    }


def _stem(token: str) -> str:
    if token.endswith("ies") and len(token) > 5:
        return token[:-3] + "y"
    if token.endswith("ing") and len(token) > 6:
        stem = token[:-3]
        return stem[:-1] if len(stem) > 2 and stem[-1] == stem[-2] else stem
    if token.endswith("ed") and len(token) > 5:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss") and len(token) > 4:
        return token[:-1]
    return token


def concept_terms(name: str, definition: str | None = None) -> set[str]:
    raw_terms = _tokens(f"{name} {definition or ''}")
    terms = {_stem(term) for term in raw_terms if term not in _STOP_WORDS and len(term) > 2}
    if "chunk" in terms or "chunk" in raw_terms:
        terms.update({"chunk", "split", "splitter"})
    return terms


def clean_question_source_text(
    text: str,
    repeated_lines: set[str] | None = None,
) -> str:
    cleaned = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"(?m)^\s*page_content\s*=\s*['\"]?", "", cleaned)
    cleaned = re.sub(
        r"""metadata\s*=\s*\{\s*['"]source['"]\s*:\s*['"][^'"]*['"]\s*,\s*['"]page['"]\s*:\s*\d+\s*\}""",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    repeated = repeated_lines or set()
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line or _PRODUCTION_INSTRUCTION.search(line):
            continue
        if _normalized(line) in repeated and len(line) <= 80:
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _source_evidence_records(source_refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_code_terms: list[set[str]] = []
    for reference in source_refs[:30]:
        if not reference.get("chunk_id") or not reference.get("page_number"):
            continue
        excerpt = clean_question_source_text(str(reference.get("excerpt", "")))
        if not excerpt:
            continue

        paragraphs = [part.strip() for part in re.split(r"\n{2,}", excerpt) if part.strip()]
        for paragraph in paragraphs:
            terms = _content_terms(paragraph)
            is_code = (
                "(" in paragraph
                and ")" in paragraph
                and re.search(
                    r"\b(?:import|def|class)\b|[A-Za-z_]\w*\s*=\s*|"
                    r"[A-Za-z_]\w*\.[A-Za-z_]\w*\s*\(",
                    paragraph,
                    re.IGNORECASE,
                )
            )
            if is_code:
                if len(terms) < 5 or any(
                    len(terms & old_terms) / max(1, min(len(terms), len(old_terms))) >= 0.9
                    for old_terms in seen_code_terms
                ):
                    continue
                seen_code_terms.append(terms)
                key = _normalized(paragraph)
                if key not in seen:
                    seen.add(key)
                    records.append({"reference": reference, "evidence": paragraph})
                continue

            bullet_items = [
                re.sub(r"^\s*[●•▪◦]\s*", "", line).strip()
                for line in paragraph.splitlines()
                if re.match(r"^\s*[●•▪◦]\s*\S", line)
            ]
            if len(bullet_items) >= 3 and re.search(r"\b(?:methods|types|options)\b", paragraph, re.IGNORECASE):
                header_lines = []
                for line in paragraph.splitlines():
                    if re.match(r"^\s*[●•▪◦]\s*\S", line):
                        break
                    if not re.search(r"\?", line):
                        header_lines.append(line.strip())
                evidence = " ".join(header_lines + ["; ".join(bullet_items)]).strip()
                key = _normalized(evidence)
                if key not in seen:
                    seen.add(key)
                    records.append({"reference": reference, "evidence": evidence})
                continue

            units = [
                match.group().strip()
                for match in re.finditer(r"""[^.!?]+[.!?]+(?:["'”’)\]]*)?(?=\s|$)""", paragraph)
            ]
            if units:
                for unit in units:
                    if (
                        not unit.rstrip().endswith("?")
                        and _has_complete_source_quote(unit, paragraph)
                    ):
                        key = _normalized(unit)
                        if key not in seen:
                            seen.add(key)
                            records.append({"reference": reference, "evidence": unit})
                if all(unit.rstrip().endswith("?") for unit in units):
                    residual = re.sub(
                        r"""[^.!?]+[.!?]+(?:["'”’)\]]*)?(?=\s|$)""",
                        " ",
                        paragraph,
                    ).strip()
                    if not residual:
                        continue
                    paragraph = residual

            labeled_definition = re.search(
                r"(?m)^\s*([A-Za-z][\w -]{1,50}):[ \t]*(?=\n|$)",
                paragraph,
            )
            if labeled_definition:
                body = re.sub(r"\s+", " ", paragraph[labeled_definition.end():]).strip()
                evidence = f"{labeled_definition.group(1).strip()}: {body}"
                if len(_content_terms(evidence)) >= 4 and body:
                    key = _normalized(evidence)
                    if key not in seen:
                        seen.add(key)
                        records.append({"reference": reference, "evidence": evidence})
                    continue

            is_definition = re.match(r"^[A-Za-z][\w -]{1,50}:\s+\S", paragraph) is not None
            is_complete_list = False
            if len(terms) < 5 or not (is_definition or is_complete_list):
                continue
            if re.search(r"(?:\b(?:and|or|of|to|for|with|in|the|a|an)|[-–—])\s*$", paragraph, re.IGNORECASE):
                continue
            key = _normalized(paragraph)
            if key not in seen:
                seen.add(key)
                records.append({"reference": reference, "evidence": paragraph})
    return records[:100]


def _educational_evidence_records(source_refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    eligible: list[dict[str, Any]] = []
    for record in _source_evidence_records(source_refs):
        evidence = str(record["evidence"])
        terms = _content_terms(evidence)
        if len(terms) < 4:
            continue
        is_code = re.search(
            r"\b(?:import|def|class)\b|[A-Za-z_]\w*\s*=\s*|"
            r"[A-Za-z_]\w*\.[A-Za-z_]\w*\s*\(",
            evidence,
            re.IGNORECASE,
        ) is not None
        is_procedural_example = is_code and len(terms) >= 8 and re.search(
            r"[A-Za-z_]\w*\s*=\s*|[A-Za-z_]\w*\.[A-Za-z_]\w*\s*\(",
            evidence,
        ) is not None
        if is_code and not is_procedural_example:
            continue
        if evidence.count(";") >= 2 and re.search(
            r"\b(?:methods|types|options|examples|categories)\b",
            evidence,
            re.IGNORECASE,
        ):
            continue
        is_definition = re.match(r"^[A-Za-z][\w -]{1,50}:\s+\S", evidence) is not None
        if (
            not is_definition
            and not is_procedural_example
            and not _has_complete_source_quote(evidence, evidence)
        ):
            continue
        if _PRODUCTION_INSTRUCTION.search(evidence):
            continue
        eligible.append(record)
    return eligible


def source_question_capacity(source_refs: list[dict[str, Any]]) -> int:
    return min(20, len(_educational_evidence_records(source_refs)))


def is_educationally_useful(
    *,
    prompt: str,
    focus: str,
    options: list[dict[str, Any]],
    correct_option_id: str,
    explanation: str,
    concept_name: str,
    concept_definition: str | None,
    source_refs: list[dict[str, Any]],
    allowed_refs: list[dict[str, Any]],
) -> bool:
    if not prompt.strip().endswith("?") or _FACT_RECALL_PROMPT.search(prompt):
        return False
    if _PRODUCTION_INSTRUCTION.search(prompt):
        return False
    if len(options) != 4:
        return False

    option_ids = [str(option.get("id", "")).casefold() for option in options]
    option_texts = [_normalized(str(option.get("text", ""))) for option in options]
    if len(set(option_ids)) != 4 or len(set(option_texts)) != 4:
        return False
    correct_options = [
        option for option in options
        if str(option.get("id", "")).casefold() == correct_option_id.casefold()
    ]
    if len(correct_options) != 1:
        return False
    if any(len(_content_terms(str(option.get("text", "")))) < 2 for option in options):
        return False

    allowed = {
        (str(reference.get("chunk_id")), int(reference.get("page_number", 0)))
        for reference in allowed_refs
        if reference.get("chunk_id") and reference.get("page_number")
    }
    allowed_excerpts = {
        (
            str(reference.get("chunk_id")),
            int(reference.get("page_number", 0)),
        ): _normalized(str(reference.get("excerpt", "")))
        for reference in allowed_refs
        if reference.get("chunk_id") and reference.get("page_number")
    }
    if not source_refs:
        return False
    for reference in source_refs:
        key = (str(reference.get("chunk_id")), int(reference.get("page_number", 0)))
        citation_excerpt = _normalized(str(reference.get("excerpt", "")))
        if (
            key not in allowed
            or not citation_excerpt
            or citation_excerpt not in allowed_excerpts.get(key, "")
        ):
            return False

    context = concept_terms(concept_name, concept_definition)
    source_terms = _content_terms(" ".join(str(ref.get("excerpt", "")) for ref in source_refs))
    prompt_terms = _content_terms(prompt)
    focus_terms = _content_terms(focus)
    all_source_terms = _content_terms(" ".join(allowed_excerpts.values()))
    question_topic_terms = context | prompt_terms | focus_terms
    option_terms = [_content_terms(str(option.get("text", ""))) for option in options]
    if any(
        not terms.intersection(question_topic_terms)
        or not terms.intersection(all_source_terms)
        or _PRODUCTION_INSTRUCTION.search(str(option.get("text", "")))
        or _DOCUMENT_CLEANUP_OPTION.search(str(option.get("text", "")))
        for terms, option in zip(option_terms, options)
    ):
        return False
    correct_terms = option_terms[option_ids.index(correct_option_id.casefold())]
    if not context.intersection(source_terms):
        return False
    if not context.intersection(prompt_terms | focus_terms):
        return False
    if len(source_terms.intersection(correct_terms)) < 1:
        return False

    explanation_terms = _content_terms(explanation)
    if len(explanation_terms) < 5 or len(explanation_terms.intersection(source_terms)) < 2:
        return False
    if _PRODUCTION_INSTRUCTION.search(explanation):
        return False
    return True


def _is_similar_prompt(prompt: str, existing_prompts: set[str]) -> bool:
    candidate = _content_terms(prompt)
    if not candidate:
        return False
    for existing in existing_prompts:
        if _normalized(prompt) == _normalized(existing):
            return True
        other = _content_terms(existing)
        if len(candidate) >= 5 and len(other) >= 5:
            similarity = len(candidate & other) / len(candidate | other)
            if similarity >= 0.82:
                return True
    return False


def _normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _normalized_with_offsets(value: str) -> tuple[str, list[int]]:
    chars: list[str] = []
    offsets: list[int] = []
    in_whitespace = False
    for index, character in enumerate(value):
        if character.isspace():
            if chars and not in_whitespace:
                chars.append(" ")
                offsets.append(index)
            in_whitespace = True
            continue
        for normalized_character in character.casefold():
            chars.append(normalized_character)
            offsets.append(index)
        in_whitespace = False
    while chars and chars[-1] == " ":
        chars.pop()
        offsets.pop()
    return "".join(chars), offsets


def _content_terms(value: str) -> set[str]:
    return {
        _stem(word)
        for word in _tokens(value)
        if word.casefold() not in _STOP_WORDS and len(word) >= 3
    }


def _has_complete_source_quote(quote: str, source: str) -> bool:
    normalized_quote = _normalized(quote)
    normalized_source, offsets = _normalized_with_offsets(source)
    if not normalized_quote or not normalized_source:
        return False

    terminal_text = quote.strip().rstrip("\"'”’»)]}")
    if not terminal_text or terminal_text[-1] not in ".!?":
        return False

    start = normalized_source.find(normalized_quote)
    while start >= 0:
        end = start + len(normalized_quote)
        if end <= len(offsets):
            raw_start = offsets[start]
            raw_end = offsets[end - 1] + 1
            before = source[:raw_start]
            prefix = before.rstrip()
            last_line = before.rsplit("\n", 1)[-1]
            starts_sentence = (
                not prefix
                or prefix[-1] in ".!?;:"
                or not last_line.strip()
                or re.fullmatch(r"\s*[-*•–—]+\s*", last_line) is not None
            )
            after = source[raw_end:].lstrip()
            continues_sentence = bool(after and after[0].isalpha() and after[0].islower())
            if starts_sentence and not continues_sentence:
                return True
        start = normalized_source.find(normalized_quote, start + 1)
    return False


def _answer_is_grounded(item: _GeneratedMCQ, source_quote: str) -> bool:
    option_ids = [option.id.casefold() for option in item.options]
    option_texts = [_normalized(option.text) for option in item.options]
    correct = next((option for option in item.options if option.id.casefold() == item.correct_option_id.casefold()), None)
    if correct is None or len(set(option_ids)) != 4 or len(set(option_texts)) != 4:
        return False
    if not item.prompt.rstrip().endswith("?"):
        return False
    if not re.search(r'[.!?]["\')\]]*$', item.explanation.strip()):
        return False

    quote_terms = _content_terms(source_quote)
    if len(quote_terms) < 2:
        return False
    return bool(
        quote_terms & _content_terms(item.prompt)
        and quote_terms & _content_terms(correct.text)
        and quote_terms & _content_terms(item.explanation)
    )


class QuestionBankGenerator:
    def __init__(self, provider: JSONGenerator, model_name: str) -> None:
        self.provider = provider
        self.model_name = model_name

    def generate_batch(
        self,
        concept_name: str,
        source_text: str,
        source_refs: list[dict[str, Any]],
        difficulties: list[int],
        existing_prompts: set[str],
        existing_foci: set[str] | None = None,
        concept_definition: str | None = None,
        before_request: Callable[[], None] | None = None,
    ) -> list[Question]:
        if not difficulties:
            return []

        evidence_records = _educational_evidence_records(source_refs)
        if not evidence_records:
            logger.info("Question generation skipped because the concept has no question-supporting evidence.")
            raise InsufficientSourceError(
                "The selected concept has no complete, question-supporting source evidence for grounded MCQs."
            )
        refs_text = "\n\n".join(
            f"[source_evidence_id={index} chunk_id={record['reference']['chunk_id']} "
            f"page={record['reference']['page_number']}]\n{record['evidence']}"
            for index, record in enumerate(evidence_records)
        )

        known_prompts = set(existing_prompts)
        known_foci = {_normalized(focus) for focus in existing_foci or set()}
        questions: list[Question] = []
        pending_difficulties = list(difficulties[:min(5, len(evidence_records))])
        used_evidence_ids: set[int] = set()
        rejected_quality = False
        rejected_duplicate = False
        received_empty_batch = False
        last_error: Exception | None = None
        retry_feedback = ""
        rejection_reasons: Counter[str] = Counter()

        for attempt in range(_MAX_BATCH_ATTEMPTS):
            if not pending_difficulties:
                break
            attempt_rejection_start = rejection_reasons.copy()
            requested = len(pending_difficulties)
            prompt = (
                "Create up to the requested number of distinct, educationally useful four-option "
                "multiple-choice questions from the actual study material. Prioritize understanding "
                "why or how the concept works, its effects, choices, or a supported application. "
                "Do not ask trivia about people, companies, document metadata, presentation production, "
                "PDF cleanup, or a label copied directly from the source. Do not merely restate a sentence. "
                "If the source does not support a useful question, return fewer rather than speculate. "
                "Use at most one question per source_evidence_id and test a different explicit learning "
                "objective in each question. Prose, definitions, and worked examples may support questions. "
                "A code example may support questions about operations or values explicitly shown, but not "
                "unstated behavior; a bare list does not support claims about differences or benefits. "
                "Match the question to its evidence: definitions may test purpose or effect, while code "
                "may test only an operation or value explicitly shown. Distractors must be plausible "
                "alternatives within the same concept and use relevant source vocabulary, not unrelated facts. "
                "Use only the provided evidence. Return JSON with a questions array. Each "
                "item must have prompt, focus, options (exactly four objects with id and text), "
                "correct_option_id, explanation, and source_evidence_id. Prompts must be complete "
                "questions ending in '?'. Explanations must explain why the correct answer follows "
                "from the evidence. Select exactly one correct option and use plausible subject-related "
                "distractors. source_evidence_id must identify the complete source evidence that directly "
                "supports the answer. Do not use outside knowledge. Use the requested difficulty in order.\n\n"
                f"Concept: {concept_name}\n"
                f"Concept definition/context: {concept_definition or 'Use only the concept name and evidence.'}\n"
                f"Requested difficulties: {pending_difficulties}\n"
                f"Previously used prompts: {sorted(known_prompts)[:30]}\n"
                f"Previously used focuses: {sorted(known_foci)[:30]}\n"
                f"{retry_feedback}"
                f"SOURCE EVIDENCE:\n{refs_text}"
            )
            if before_request:
                try:
                    before_request()
                except RateLimitError as exc:
                    logger.warning("Question generation stopped by the provider request quota.")
                    raise QuestionQuotaError(
                        f"Question generation is paused because the Gemini request quota is exhausted. {exc}",
                        questions,
                    ) from None
            try:
                payload = asyncio.run(self.provider.generate_json(prompt, max_output_tokens=3500))
                batch = _GeneratedBatch.model_validate(payload)
            except AIQuotaError as exc:
                logger.warning("Gemini provider quota stopped question generation.")
                raise QuestionQuotaError(
                    f"Question generation is paused because the Gemini request quota is exhausted. {exc}",
                    questions,
                ) from None
            except (RuntimeError, ValueError, ValidationError) as exc:
                last_error = exc
                logger.warning(
                    "Question generation attempt %d/%d failed (%s).",
                    attempt + 1,
                    _MAX_BATCH_ATTEMPTS,
                    type(exc).__name__,
                )
                if isinstance(exc, RuntimeError):
                    retry_feedback = (
                        "The previous Gemini provider request failed. Retry the request using the same "
                        "supported source evidence, and return the requested JSON object.\n"
                    )
                else:
                    retry_feedback = (
                        "Your previous response was empty, malformed, or did not match the requested JSON "
                        "schema. Return only the requested JSON object.\n"
                    )
                continue

            last_error = None
            if not batch.questions:
                received_empty_batch = True
                logger.warning("Gemini returned an empty question batch.")
                retry_feedback = (
                    "The previous response contained no questions. Return only useful questions "
                    "directly supported by distinct source evidence; do not guess to fill the batch.\n"
                )
                continue

            for raw_item in batch.questions[:requested]:
                try:
                    item = _GeneratedMCQ.model_validate(raw_item)
                except (TypeError, ValueError, ValidationError):
                    rejected_quality = True
                    rejection_reasons["invalid_question_schema"] += 1
                    continue
                if item.source_evidence_id >= len(evidence_records):
                    rejected_quality = True
                    rejection_reasons["invalid_source_evidence_id"] += 1
                    continue
                source_record = evidence_records[item.source_evidence_id]
                if item.source_evidence_id in used_evidence_ids:
                    rejected_duplicate = True
                    rejection_reasons["reused_source_evidence"] += 1
                    continue
                source_evidence = source_record["evidence"]
                citation = {**source_record["reference"], "excerpt": source_evidence}
                if not _answer_is_grounded(item, source_evidence):
                    rejected_quality = True
                    rejection_reasons["answer_not_grounded_in_cited_evidence"] += 1
                    continue
                if not is_educationally_useful(
                    prompt=item.prompt,
                    focus=item.focus,
                    options=[option.model_dump() for option in item.options],
                    correct_option_id=item.correct_option_id,
                    explanation=item.explanation,
                    concept_name=concept_name,
                    concept_definition=concept_definition,
                    source_refs=[citation],
                    allowed_refs=source_refs,
                ):
                    rejected_quality = True
                    rejection_reasons["citation_or_educational_quality"] += 1
                    continue

                normalized_prompt = _normalized(item.prompt)
                normalized_focus = _normalized(item.focus)
                if _is_similar_prompt(item.prompt, known_prompts) or normalized_focus in known_foci:
                    rejected_duplicate = True
                    rejection_reasons["duplicate_prompt_or_focus"] += 1
                    continue

                fingerprint = hashlib.sha256(normalized_prompt.encode("utf-8")).hexdigest()
                difficulty = pending_difficulties.pop(0)
                questions.append(
                    Question(
                        question_type=QuestionType.MCQ,
                        prompt=item.prompt.strip(),
                        options=[option.model_dump() for option in item.options],
                        correct_answer={"selected_option_id": item.correct_option_id},
                        explanation=f"{item.explanation.strip()} Source: \"{source_evidence}\"",
                        hints=[],
                        difficulty=difficulty,
                        source_refs=[citation],
                        fingerprint=fingerprint,
                        q_metadata={
                            "ai_model": self.model_name,
                            "ai_provider": getattr(self.provider, "provider_name", "unknown"),
                            "prompt_version": _PROMPT_VERSION,
                            "focus": item.focus.strip(),
                            "fingerprint": fingerprint,
                        },
                    )
                )
                known_prompts.add(normalized_prompt)
                known_foci.add(normalized_focus)
                used_evidence_ids.add(item.source_evidence_id)
            if not pending_difficulties:
                logger.info(
                    "Accepted %d grounded question(s) from %d source evidence unit(s).",
                    len(questions),
                    len(evidence_records),
                )
                return questions
            if rejected_quality:
                retry_feedback = _rejection_feedback(
                    rejection_reasons - attempt_rejection_start
                )

        if rejected_quality:
            rejection_summary = _rejection_summary(rejection_reasons)
            diagnostic = (
                f" Rejection details: {rejection_summary}."
                if rejection_summary
                else ""
            )
            logger.warning(
                "Question batch rejected after bounded retries "
                "(quality=%s duplicate=%s empty=%s reasons=%s).",
                rejected_quality,
                rejected_duplicate,
                received_empty_batch,
                dict(sorted(rejection_reasons.items())),
            )
            raise QuestionBatchError(
                "Gemini did not return enough concept-relevant, educationally useful questions supported "
                f"by the selected source after {_MAX_BATCH_ATTEMPTS} bounded attempts.{diagnostic}",
                questions,
            ) from last_error
        if last_error is not None:
            if isinstance(last_error, RuntimeError):
                raise QuestionBatchError(
                    "Gemini provider request failed after bounded retries.",
                    questions,
                ) from None
            raise QuestionBatchError(
                "Gemini returned an empty, malformed, or invalid question payload after bounded retries.",
                questions,
            ) from None
        if received_empty_batch:
            raise QuestionBatchError(
                "Gemini returned no supported educational questions after bounded attempts.",
                questions,
            )
        if rejected_duplicate:
            logger.warning(
                "Question batch rejected as duplicate (reasons=%s).",
                dict(sorted(rejection_reasons.items())),
            )
            raise QuestionBatchError(
                "Gemini returned repeated questions; no more unique questions were available after bounded retries.",
                questions,
            )
        raise QuestionBatchError(
            "Gemini returned too few valid questions after bounded retries.",
            questions,
        )
