import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import utcnow
from app.models.document import Document, DocumentChunk, DocumentPage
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
from app.models.knowledge import Concept, SourceReference
from app.models.learner import (
    AdaptiveRecommendation,
    LearnerMastery,
    MasteryHistory,
    MasteryLevel,
)
from app.models.game import (
    GameAttempt,
    GameSession,
    GameSessionStatus,
    GameType,
)
from app.services.question_bank import (
    InsufficientSourceError,
    QuestionBankGenerator,
    QuestionBatchError,
    QuestionQuotaError,
    QUESTION_BANK_GENERATION_VERSION,
    clean_question_source_text,
    concept_terms,
    is_educationally_useful,
    source_question_capacity,
)
from app.services.guest_service import consume_guest_ai_request


class LearningService:
    def __init__(
        self,
        db: Session,
        question_bank: QuestionBankGenerator | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.db = db
        self.question_bank = question_bank
        self.settings = settings

    def _owned_concept(self, user_id: UUID, concept_id: UUID) -> Concept:
        stmt = (
            select(Concept)
            .join(Document, Document.id == Concept.document_id)
            .where(Concept.id == concept_id, Document.user_id == user_id)
        )
        concept = self.db.scalar(stmt)
        if concept is None:
            raise HTTPException(status_code=404, detail="Concept not found.")
        return concept

    def _source_context(self, concept: Concept) -> tuple[list[dict[str, Any]], str, list[str]]:
        refs = list(concept.source_references)
        source_refs = [
            {
                "chunk_id": str(ref.chunk_id),
                "page_number": ref.page_number,
                "excerpt": ref.excerpt,
            }
            for ref in refs
        ]
        text_parts = []
        pages = []
        for ref in refs:
            if ref.excerpt:
                text_parts.append(ref.excerpt)
            if ref.page_number not in pages:
                pages.append(ref.page_number)
        context = " ".join(text_parts).strip()
        if not context:
            context = concept.definition or concept.explanation or concept.name
        return source_refs, context, pages

    def _question_source_refs(self, concept: Concept) -> list[dict[str, Any]]:
        references = list(concept.source_references)
        if not references:
            return []

        linked_chunks = {
            reference.chunk_id: reference.chunk
            for reference in references
            if reference.chunk is not None
        }
        anchor_pages = {reference.page_number for reference in references}
        candidate_pages = set(anchor_pages)
        for chunk in linked_chunks.values():
            candidate_pages.update(chunk.source_pages or [])

        document_pages = list(
            self.db.scalars(
                select(DocumentPage)
                .where(
                    DocumentPage.document_id == concept.document_id,
                    DocumentPage.page_number.in_(candidate_pages),
                )
                .order_by(DocumentPage.page_number)
            ).all()
        )
        all_document_pages = list(
            self.db.scalars(
                select(DocumentPage)
                .where(DocumentPage.document_id == concept.document_id)
                .order_by(DocumentPage.page_number)
            ).all()
        )
        edge_lines: Counter[str] = Counter()
        for page in all_document_pages:
            lines = [line.strip() for line in (page.raw_text or "").splitlines() if line.strip()]
            for line in lines[:2] + lines[-2:]:
                normalized = re.sub(r"\s+", " ", line).strip().casefold()
                if 2 <= len(normalized) <= 80:
                    edge_lines[normalized] += 1
        repeated_headers = {
            line for line, count in edge_lines.items()
            if count >= 3
            and not re.search(r"\b(?:note|revision|example|formula|definition)\b", line)
            and not re.search(
                r"(?:\b[A-Za-z_]\w*\s*=\s*|[(){};]|\b(?:import|def|class)\b|"
                r"\.split\w*\s*\()",
                line,
            )
        }

        primary_terms = concept_terms(concept.name)
        context_terms = concept_terms(concept.name, concept.definition)
        results: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        selected_page_terms: list[set[str]] = []
        for page in document_pages:
            matching_chunks = [
                (chunk_id, chunk)
                for chunk_id, chunk in linked_chunks.items()
                if page.page_number in (chunk.source_pages or [])
            ]
            if not matching_chunks:
                continue
            cleaned = clean_question_source_text(page.raw_text, repeated_headers)
            if not cleaned:
                continue
            page_terms = concept_terms("", cleaned)
            direct_match = bool(primary_terms.intersection(page_terms))
            context_matches = len(context_terms.intersection(page_terms))
            if page.page_number not in anchor_pages and not direct_match and context_matches < 2:
                continue
            if len(page_terms) >= 4 and any(
                len(page_terms & previous_terms) / max(1, min(len(page_terms), len(previous_terms))) >= 0.9
                for previous_terms in selected_page_terms
            ):
                continue

            chunk_id, _chunk = matching_chunks[0]
            key = (str(chunk_id), page.page_number)
            if key in seen:
                continue
            seen.add(key)
            selected_page_terms.append(page_terms)
            results.append(
                {
                    "chunk_id": str(chunk_id),
                    "page_number": page.page_number,
                    "excerpt": cleaned,
                }
            )

        if results:
            return results

        # Older records may lack extracted page rows; keep only the concept's own cited page.
        return [
            {
                "chunk_id": str(reference.chunk_id),
                "page_number": reference.page_number,
                "excerpt": clean_question_source_text(
                    reference.excerpt or (reference.chunk.text if reference.chunk else "")
                ),
            }
            for reference in references
            if clean_question_source_text(
                reference.excerpt or (reference.chunk.text if reference.chunk else "")
            )
        ]

    @staticmethod
    def _usable_question(
        question: Question,
        concept: Concept,
        allowed_refs: list[dict[str, Any]],
    ) -> bool:
        return is_educationally_useful(
            prompt=question.prompt,
            focus=str((question.q_metadata or {}).get("focus", "")),
            options=question.options or [],
            correct_option_id=str((question.correct_answer or {}).get("selected_option_id", "")),
            explanation=question.explanation or "",
            concept_name=concept.name,
            concept_definition=concept.definition,
            source_refs=question.source_refs or [],
            allowed_refs=allowed_refs,
        )

    @staticmethod
    def _question_source_fingerprint(source_refs: list[dict[str, Any]]) -> str:
        canonical = json.dumps(source_refs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _question_generation_state(concept: Concept, source_fingerprint: str) -> dict[str, Any]:
        state = (concept.learning_elements or {}).get("question_bank_generation")
        if (
            isinstance(state, dict)
            and state.get("source_fingerprint") == source_fingerprint
            and state.get("generator_version") == QUESTION_BANK_GENERATION_VERSION
        ):
            return state
        return {}

    def _save_question_generation_state(
        self,
        concept: Concept,
        source_fingerprint: str,
        status: str,
        message: str | None,
    ) -> None:
        learning_elements = dict(concept.learning_elements or {})
        learning_elements["question_bank_generation"] = {
            "source_fingerprint": source_fingerprint,
            "generator_version": QUESTION_BANK_GENERATION_VERSION,
            "status": status,
            "message": message,
        }
        concept.learning_elements = learning_elements
        self.db.add(concept)
        self.db.commit()

    def create_session(
        self,
        user_id: UUID,
        concept_id: UUID | None,
        document_id: UUID | None,
        intention: str,
    ) -> LearningSession:
        try:
            parsed_intention = LearningIntention(intention)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid learning intention.") from exc
        if concept_id:
            concept = self._owned_concept(user_id, concept_id)
            if document_id and concept.document_id != document_id:
                raise HTTPException(status_code=404, detail="Concept not found in this document.")
            document_id = concept.document_id
        if document_id:
            document = self.db.scalar(select(Document).where(Document.id == document_id, Document.user_id == user_id))
            if document is None:
                raise HTTPException(status_code=404, detail="Document not found.")
        session = LearningSession(
            user_id=user_id,
            concept_id=concept_id,
            document_id=document_id,
            intention=parsed_intention,
            status=SessionStatus.ACTIVE,
            session_data={"intention": intention, "started_at": utcnow().isoformat()},
        )
        self.db.add(session)
        self.db.flush()
        self.db.commit()
        self.db.refresh(session)
        return session

    def get_content(
        self,
        user_id: UUID,
        concept_id: UUID,
        representation: RepresentationType | None = None,
        difficulty: int = 2,
        intention: str = "LEARN_IT",
    ) -> list[LearningContent]:
        concept = self._owned_concept(user_id, concept_id)
        mastery = self.db.scalar(
            select(LearnerMastery).where(
                LearnerMastery.user_id == user_id,
                LearnerMastery.concept_id == concept_id,
            )
        )
        existing = list(
            self.db.scalars(
                select(LearningContent)
                .where(LearningContent.user_id == user_id, LearningContent.concept_id == concept_id)
                .order_by(LearningContent.created_at.desc())
            ).all()
        )
        if representation:
            existing = [item for item in existing if item.representation_type == representation]
        if representation and existing:
            return existing

        source_refs, context, _pages = self._source_context(concept)
        difficulty = max(1, min(5, difficulty))
        struggled = bool(
            mastery
            and (
                mastery.consecutive_incorrect >= 1
                or mastery.recent_accuracy < 60
                or mastery.level == MasteryLevel.NEEDS_REVISION
            )
        )
        if intention == "IM_STUCK" or struggled:
            representations = [
                RepresentationType.SIMPLE_EXPLANATION,
                RepresentationType.ANALOGY,
                RepresentationType.REAL_WORLD_EXAMPLE,
                RepresentationType.STEP_BY_STEP,
                RepresentationType.REVISION_NOTES,
            ]
        elif intention == "MASTER_IT":
            representations = [
                RepresentationType.DETAILED_EXPLANATION,
                RepresentationType.STEP_BY_STEP,
                RepresentationType.REVISION_NOTES,
            ]
        else:
            representations = [
                RepresentationType.SIMPLE_EXPLANATION,
                RepresentationType.REAL_WORLD_EXAMPLE,
                RepresentationType.DETAILED_EXPLANATION,
                RepresentationType.ANALOGY,
                RepresentationType.STORY,
                RepresentationType.STEP_BY_STEP,
                RepresentationType.SUMMARY,
                RepresentationType.REVISION_NOTES,
            ]

        existing_by_type = {item.representation_type: item for item in existing}

        created: list[LearningContent] = []
        for rep in representations:
            if rep in existing_by_type:
                created.append(existing_by_type[rep])
                continue
            title = rep.value.replace("_", " ").title()
            if rep == RepresentationType.ANALOGY:
                body = {"text": f"A useful comparison for understanding {concept.name}: relate it to a familiar process, while preserving that {context[:500]}"}
            elif rep == RepresentationType.REAL_WORLD_EXAMPLE:
                body = {"text": f"In practice, {concept.name} can be used to interpret or solve situations described by the source: {context[:700]}"}
            elif rep == RepresentationType.DETAILED_EXPLANATION:
                body = {"text": f"{concept.name}: {context[:1500]} This explanation stays grounded in the selected source material."}
            elif rep == RepresentationType.STORY:
                body = {"text": f"Follow the idea of {concept.name} through a short learning scenario: the source explains that {context[:700]}"}
            elif rep == RepresentationType.STEP_BY_STEP:
                body = {"text": f"Step 1: Identify {concept.name}.\\nStep 2: Recall the source meaning: {context[:500]}\\nStep 3: Apply that meaning to the practice question."}
            elif rep == RepresentationType.SUMMARY:
                body = {"text": f"Summary of {concept.name}: {context[:700]}"}
            elif rep == RepresentationType.REVISION_NOTES:
                body = {"text": f"Revision notes — {concept.name}\\n• Key idea: {concept.definition or context[:400]}\\n• Check: explain the key idea in your own words."}
            else:
                body = {"text": f"{concept.name}: {concept.definition or context[:700]}"}
            row = LearningContent(
                user_id=user_id,
                concept_id=concept_id,
                representation_type=rep,
                title=f"{concept.name} - {title}",
                difficulty=difficulty,
                mastery_band="developing",
                body=body,
                source_refs=source_refs,
                prompt_version="deterministic-v1",
                ai_provider=None,
                ai_model=None,
            )
            self.db.add(row)
            created.append(row)
        self.db.flush()
        self.db.commit()
        return created

    def generate_practice(
        self,
        user_id: UUID,
        concept_id: UUID,
        count: int,
        difficulty: int | None,
        question_types: list[str] | None = None,
        bank_target: int | None = None,
    ) -> list[Question]:
        concept = self._owned_concept(user_id, concept_id)
        source_refs, context, _pages = self._source_context(concept)
        mastery = self.db.scalar(
            select(LearnerMastery).where(
                LearnerMastery.user_id == user_id,
                LearnerMastery.concept_id == concept_id,
            )
        )
        target_difficulty = difficulty or concept.difficulty
        if mastery:
            if mastery.consecutive_incorrect >= 1 or mastery.recent_accuracy < 60:
                target_difficulty = max(1, target_difficulty - 1)
            elif mastery.recent_accuracy >= 85 and mastery.correct_attempts >= 3:
                target_difficulty = min(5, target_difficulty + 1)
        try:
            requested_types = {
                QuestionType(item)
                for item in (question_types or [QuestionType.MCQ.value])
            }
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid practice question type.") from exc
        existing_questions = list(
            self.db.scalars(
                select(Question)
                .where(Question.user_id == user_id, Question.concept_id == concept_id)
                .order_by(Question.created_at.asc())
            ).all()
        )
        question_source_refs = self._question_source_refs(concept) if QuestionType.MCQ in requested_types else []
        requested_target = min(20, max(1, bank_target)) if bank_target is not None else 20
        evidence_capacity = source_question_capacity(question_source_refs)
        target_count = min(requested_target, evidence_capacity) if evidence_capacity else requested_target
        bank = [
            row for row in existing_questions
            if row.question_type == QuestionType.MCQ
            and row.source_refs
            and (row.q_metadata or {}).get("prompt_version") != "deterministic-v1"
            and self._usable_question(row, concept, question_source_refs)
        ]
        generation_state: dict[str, Any] = {}
        source_fingerprint = ""
        if QuestionType.MCQ in requested_types and len(bank) < target_count and self.question_bank:
            if not source_refs:
                raise HTTPException(
                    status_code=422,
                    detail="This concept has no source-linked excerpts for grounded questions.",
                )
            question_source_refs = self._question_source_refs(concept)
            if not question_source_refs:
                raise HTTPException(
                    status_code=422,
                    detail="This concept has no readable source text for grounded questions.",
                )
            source_fingerprint = self._question_source_fingerprint(question_source_refs)
            evidence_capacity = source_question_capacity(question_source_refs)
            generation_state = self._question_generation_state(concept, source_fingerprint)
            if evidence_capacity == 0:
                message = (
                    "The selected source has no complete, question-supporting evidence suitable "
                    "for source-grounded questions."
                )
                generation_state = {
                    "source_fingerprint": source_fingerprint,
                    "status": "insufficient_source",
                    "message": message,
                }
                self._save_question_generation_state(
                    concept,
                    source_fingerprint,
                    "insufficient_source",
                    message,
                )
            elif generation_state.get("status") != "insufficient_source":
                target_count = min(target_count, evidence_capacity)
                target_counts = {1: 6, 2: 6, 3: 4, 4: 2, 5: 2}
                for _batch_number in range(4):
                    difficulty_counts = {
                        level: sum(1 for row in bank if row.difficulty == level)
                        for level in range(1, 6)
                    }
                    missing_levels = [
                        level
                        for level, target in target_counts.items()
                        for _ in range(max(0, target - difficulty_counts[level]))
                    ][:max(0, target_count - len(bank))]
                    if not missing_levels:
                        break
                    requested_difficulties = missing_levels[:5]
                    failure: QuestionBatchError | None = None
                    before_provider_request = None
                    if self.settings and self.settings.is_ai_configured:
                        before_provider_request = lambda: consume_guest_ai_request(
                            self.db,
                            user_id,
                            self.settings,
                        )
                    try:
                        generated = self.question_bank.generate_batch(
                            concept.name,
                            "\n\n".join(ref["excerpt"] for ref in question_source_refs),
                            question_source_refs,
                            requested_difficulties,
                            {row.prompt for row in existing_questions},
                            {
                                str((row.q_metadata or {}).get("focus"))
                                for row in existing_questions
                                if (row.q_metadata or {}).get("focus")
                            },
                            concept.definition,
                            before_request=before_provider_request,
                        )
                    except QuestionBatchError as exc:
                        generated = exc.partial_questions
                        failure = exc

                    accepted = []
                    fingerprints = {item.fingerprint for item in bank}
                    for row in generated:
                        row.user_id = user_id
                        row.concept_id = concept_id
                        row.fingerprint = row.q_metadata.get("fingerprint")
                        if row.fingerprint not in fingerprints and len(bank) < target_count:
                            bank.append(row)
                            accepted.append(row)
                            fingerprints.add(row.fingerprint)
                    if accepted:
                        self.db.add_all(accepted)
                        self.db.flush()

                    if isinstance(failure, InsufficientSourceError):
                        generation_state = {
                            "source_fingerprint": source_fingerprint,
                            "status": "insufficient_source",
                            "message": str(failure),
                        }
                        self._save_question_generation_state(
                            concept,
                            source_fingerprint,
                            "insufficient_source",
                            str(failure),
                        )
                        break
                    if failure:
                        status = "partial" if bank else "generation_failed"
                        message = (
                            f"{len(bank)} eligible question(s) are available from "
                            f"{evidence_capacity} source evidence unit(s). "
                            f"Additional questions were not saved: {failure}"
                        )
                        generation_state = {
                            "source_fingerprint": source_fingerprint,
                            "status": status,
                            "message": message,
                        }
                        self._save_question_generation_state(
                            concept,
                            source_fingerprint,
                            status,
                            message,
                        )
                        if isinstance(failure, QuestionQuotaError) and not bank:
                            raise HTTPException(
                                status_code=429,
                                detail=str(failure),
                            ) from failure
                        break
                    if not accepted:
                        break
                    generation_status = "ready" if len(bank) >= target_count else "partial"
                    self._save_question_generation_state(
                        concept,
                        source_fingerprint,
                        generation_status,
                        None,
                    )

                if len(bank) >= target_count:
                    self._save_question_generation_state(
                        concept,
                        source_fingerprint,
                        "ready",
                        None,
                    )

        legacy_non_mcq = [
            row for row in existing_questions
            if row.question_type in requested_types
            and row.question_type != QuestionType.MCQ
            and row.source_refs
        ]
        if not bank and QuestionType.MCQ in requested_types and not legacy_non_mcq:
            if not source_refs:
                raise HTTPException(
                    status_code=422,
                    detail="This concept has no source-linked excerpts for grounded questions.",
                )
            if generation_state.get("status") in {"insufficient_source", "generation_failed"}:
                return []
            raise HTTPException(
                status_code=503,
                detail="No source-grounded question bank is available. Configure Gemini or try again later.",
            )

        attempted_ids = set(
            self.db.scalars(
                select(QuestionAttempt.question_id).where(
                    QuestionAttempt.user_id == user_id,
                    QuestionAttempt.concept_id == concept_id,
                )
            ).all()
        )
        eligible = [
            row for row in bank + legacy_non_mcq
            if row.question_type in requested_types
            and (difficulty is None or row.difficulty == target_difficulty)
        ]
        unseen = [row for row in eligible if row.id not in attempted_ids]
        return unseen[:count]

    def question_bank_status(self, user_id: UUID, concept_id: UUID) -> dict[str, Any]:
        concept = self._owned_concept(user_id, concept_id)
        questions = list(
            self.db.scalars(
                select(Question)
                .where(
                    Question.user_id == user_id,
                    Question.concept_id == concept_id,
                    Question.question_type == QuestionType.MCQ,
                )
                .order_by(Question.created_at.asc())
            ).all()
        )
        bank = [
            row for row in questions
            if row.source_refs
            and (row.q_metadata or {}).get("prompt_version") != "deterministic-v1"
            and self._usable_question(row, concept, self._question_source_refs(concept))
        ]
        attempted_ids = set(
            self.db.scalars(
                select(QuestionAttempt.question_id).where(
                    QuestionAttempt.user_id == user_id,
                    QuestionAttempt.concept_id == concept_id,
                )
            ).all()
        )
        by_difficulty = {
            str(level): sum(1 for row in bank if row.difficulty == level)
            for level in range(1, 6)
        }
        total = len(bank)
        question_source_refs = self._question_source_refs(concept)
        evidence_capacity = source_question_capacity(question_source_refs)
        source_fingerprint = self._question_source_fingerprint(question_source_refs)
        generation_state = self._question_generation_state(concept, source_fingerprint)
        source_insufficient = (
            generation_state.get("status") == "insufficient_source"
            or evidence_capacity == 0
        )
        generation_failed = generation_state.get("status") == "generation_failed"
        message = generation_state.get("message")
        if not message and source_insufficient:
            message = (
                "The selected source has no complete, question-supporting evidence suitable "
                "for source-grounded questions."
            )
        elif not message and total < evidence_capacity:
            message = (
                f"The selected excerpts contain {evidence_capacity} distinct question-supporting "
                "evidence unit(s); only questions that pass validation are available."
            )
        target_count = evidence_capacity
        return {
            "concept_id": concept_id,
            "total_questions": total,
            "unseen_questions": sum(1 for row in bank if row.id not in attempted_ids),
            "target_count": target_count,
            "status": (
                "ready" if target_count > 0 and total >= target_count
                else "insufficient" if source_insufficient
                else "failed" if generation_failed
                else "partial" if total
                else "empty"
            ),
            "source_insufficient": source_insufficient,
            "message": message,
            "by_difficulty": by_difficulty,
        }

    def _mastery(self, user_id: UUID, concept_id: UUID) -> LearnerMastery:
        mastery = self.db.scalar(
            select(LearnerMastery).where(
                LearnerMastery.user_id == user_id,
                LearnerMastery.concept_id == concept_id,
            )
        )
        if mastery is None:
            mastery = LearnerMastery(
                user_id=user_id,
                concept_id=concept_id,
                level=MasteryLevel.NOT_STARTED,
                mastery_score=0.0,
            )
            self.db.add(mastery)
            self.db.flush()
        return mastery

    def submit_answer(
        self,
        user_id: UUID,
        question_id: UUID,
        session_id: UUID | None,
        answer: Any,
        time_spent_ms: int,
        commit: bool = True,
    ) -> dict[str, Any]:
        question = self.db.scalar(
            select(Question).where(Question.id == question_id, Question.user_id == user_id)
        )
        if question is None:
            raise HTTPException(status_code=404, detail="Question not found.")
        if session_id:
            session = self.db.scalar(
                select(LearningSession).where(LearningSession.id == session_id, LearningSession.user_id == user_id)
            )
            if session is None:
                raise HTTPException(status_code=404, detail="Learning session not found.")

        if question.question_type == QuestionType.MCQ:
            selected = answer if isinstance(answer, str) else str(answer.get("selected_option_id", "") if isinstance(answer, dict) else "")
            correct_answer = question.correct_answer.get("selected_option_id", "")
            is_correct = selected.lower() == correct_answer.lower()
            score = 100.0 if is_correct else 0.0
        else:
            text = str(answer).lower()
            expected = question.correct_answer.get("expected_concepts", [])
            matched = sum(1 for term in expected if term.lower() in text)
            score = 100.0 if matched and len(text.strip()) >= 20 else (50.0 if matched else 0.0)
            is_correct = score >= 70.0
        explanation = question.explanation or "Review the source-linked concept explanation."
        if question.question_type == QuestionType.MCQ:
            selected_id = answer if isinstance(answer, str) else str(
                answer.get("selected_option_id", "") if isinstance(answer, dict) else ""
            )
            correct_id = question.correct_answer.get("selected_option_id", "")
            correct_text = next(
                (option.get("text", "") for option in question.options if option.get("id") == correct_id),
                "",
            )
            if is_correct:
                explanation = f"Your choice is correct because it matches the source definition: {correct_text}. {explanation}"
            else:
                selected_text = next(
                    (option.get("text", "") for option in question.options if option.get("id") == selected_id),
                    "your selected answer",
                )
                explanation = (
                    f"The correct answer is: {correct_text}. Your choice, {selected_text}, does not match "
                    f"the source definition. {explanation}"
                )
        elif question.correct_answer.get("answer"):
            explanation = f"A strong answer explains: {question.correct_answer['answer']}. {explanation}"

        mastery = self._mastery(user_id, question.concept_id)
        previous_level = mastery.level
        previous_score = mastery.mastery_score
        mastery.total_attempts += 1
        if is_correct:
            mastery.correct_attempts += 1
            mastery.consecutive_correct += 1
            mastery.consecutive_incorrect = 0
        else:
            mastery.consecutive_incorrect += 1
            mastery.consecutive_correct = 0
        mastery.recent_accuracy = (
            (mastery.recent_accuracy * (mastery.total_attempts - 1) + (100.0 if is_correct else 0.0))
            / mastery.total_attempts
        )
        mastery.total_time_ms += time_spent_ms
        mastery.avg_time_ms = mastery.total_time_ms // mastery.total_attempts
        mastery.last_practiced_at = utcnow()
        mastery.mastery_score = max(0.0, min(100.0, mastery.mastery_score * 0.55 + mastery.recent_accuracy * 0.45))
        if mastery.mastery_score >= 85 and mastery.correct_attempts >= 3:
            mastery.level = MasteryLevel.STRONG_UNDERSTANDING
        elif mastery.mastery_score >= 55:
            mastery.level = MasteryLevel.DEVELOPING
        elif mastery.mastery_score > 0:
            mastery.level = MasteryLevel.LEARNING
        if not is_correct:
            existing_recommendation = self.db.scalar(
                select(AdaptiveRecommendation).where(
                    AdaptiveRecommendation.user_id == user_id,
                    AdaptiveRecommendation.concept_id == question.concept_id,
                    AdaptiveRecommendation.is_resolved.is_(False),
                )
            )
            if existing_recommendation is None:
                self.db.add(
                    AdaptiveRecommendation(
                        user_id=user_id,
                        concept_id=question.concept_id,
                        action_type="RELEARN",
                        recommended_representation="simple_explanation",
                        priority=1 if mastery.consecutive_incorrect >= 2 else 2,
                        reason="This attempt showed a gap in understanding, so try a simpler or different explanation.",
                        evidence={
                            "consecutive_incorrect": mastery.consecutive_incorrect,
                            "recent_accuracy": round(mastery.recent_accuracy, 2),
                            "difficulty": question.difficulty,
                        },
                    )
                )
        if mastery.consecutive_incorrect >= 3:
            mastery.level = MasteryLevel.NEEDS_REVISION

        attempt = QuestionAttempt(
            user_id=user_id,
            session_id=session_id,
            question_id=question.id,
            concept_id=question.concept_id,
            user_answer=answer,
            is_correct=is_correct,
            score=score / 100.0,
            time_spent_ms=time_spent_ms,
            difficulty=question.difficulty,
            feedback={
                "summary": "Correct." if is_correct else "Review the source-grounded explanation.",
                "explanation": explanation,
            },
            error_tags=[] if is_correct else ["needs_review"],
        )
        self.db.add(attempt)
        self.db.flush()
        if previous_level != mastery.level or abs(previous_score - mastery.mastery_score) >= 0.1:
            self.db.add(
                MasteryHistory(
                    user_id=user_id,
                    learner_mastery_id=mastery.id,
                    concept_id=question.concept_id,
                    previous_level=previous_level,
                    new_level=mastery.level,
                    previous_score=previous_score,
                    new_score=mastery.mastery_score,
                    source_type="QUIZ",
                    source_id=attempt.id,
                    delta_reason="Question attempt updated mastery.",
                    snapshot={"is_correct": is_correct, "score": score},
                )
            )
        if commit:
            self.db.commit()
            self.db.refresh(attempt)
        else:
            self.db.flush()
        return {
            "attempt_id": attempt.id,
            "is_correct": is_correct,
            "score": score,
            "feedback": attempt.feedback,
            "mastery": {
                "level": mastery.level.value,
                "mastery_score": round(mastery.mastery_score, 2),
                "recent_accuracy": round(mastery.recent_accuracy, 2),
            },
        }

    def mastery_for_user(self, user_id: UUID) -> list[dict[str, Any]]:
        rows = list(
            self.db.scalars(
                select(LearnerMastery)
                .where(LearnerMastery.user_id == user_id)
                .order_by(LearnerMastery.updated_at.desc())
            ).all()
        )
        result = []
        for row in rows:
            concept = self.db.get(Concept, row.concept_id)
            if concept:
                result.append({
                    "concept_id": row.concept_id,
                    "concept_name": concept.name,
                    "level": row.level.value,
                    "mastery_score": row.mastery_score,
                    "total_attempts": row.total_attempts,
                    "correct_attempts": row.correct_attempts,
                    "recent_accuracy": row.recent_accuracy,
                    "consecutive_incorrect": row.consecutive_incorrect,
                    "consecutive_correct": row.consecutive_correct,
                    "last_practiced_at": row.last_practiced_at,
                })
        return result

    def create_quiz_session(
        self,
        user_id: UUID,
        document_id: UUID | None,
        concept_id: UUID | None,
        difficulty: int,
        game_type: GameType = GameType.QUIZ_CHALLENGE,
        require_source_refs: bool = False,
        timer_seconds: int = 0,
    ) -> GameSession:
        game_level = max(1, min(5, difficulty))
        if require_source_refs and not concept_id:
            raise HTTPException(
                status_code=422,
                detail="Games require a source-linked concept with playable questions.",
            )
        if concept_id:
            concept = self._owned_concept(user_id, concept_id)
            if document_id and concept.document_id != document_id:
                raise HTTPException(status_code=404, detail="Concept not found in this document.")
            if require_source_refs and not self.db.scalar(
                select(SourceReference.id).where(
                    SourceReference.concept_id == concept.id,
                    SourceReference.document_id == concept.document_id,
                )
            ):
                raise HTTPException(
                    status_code=422,
                    detail="Games require source-linked concepts from a processed document.",
                )
            if require_source_refs:
                question_source_refs = self._question_source_refs(concept)
                eligible_questions = self.db.scalars(
                    select(Question).where(
                        Question.user_id == user_id,
                        Question.concept_id == concept.id,
                        Question.question_type == QuestionType.MCQ,
                    )
                ).all()
                eligible_questions = [
                    question for question in eligible_questions
                    if question.source_refs
                    and (question.q_metadata or {}).get("prompt_version") != "deterministic-v1"
                    and self._usable_question(question, concept, question_source_refs)
                ]
                if not eligible_questions:
                    raise HTTPException(
                        status_code=422,
                        detail="No eligible source-grounded questions are available for this concept.",
                    )
                attempted_ids = set(
                    self.db.scalars(
                        select(QuestionAttempt.question_id).where(
                            QuestionAttempt.user_id == user_id,
                            QuestionAttempt.concept_id == concept.id,
                        )
                    ).all()
                )
                unseen_questions = [
                    question for question in eligible_questions
                    if question.id not in attempted_ids
                ]
                if not unseen_questions:
                    raise HTTPException(
                        status_code=422,
                        detail="No unseen eligible source-grounded questions are available for this concept.",
                    )
                question_count = min(5, len(unseen_questions))
            document_id = concept.document_id
            if require_source_refs:
                progression = self.game_progression_for_user(
                    user_id,
                    document_id,
                    concept_id,
                    game_type,
                )
                if game_level > progression["unlocked_level"]:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Level {game_level} is locked. Complete level {progression['unlocked_level']} with at least 80% accuracy to unlock it.",
                    )
        elif document_id:
            document = self.db.scalar(
                select(Document).where(Document.id == document_id, Document.user_id == user_id)
            )
            if document is None:
                raise HTTPException(status_code=404, detail="Document not found.")
        else:
            raise HTTPException(status_code=422, detail="A concept or document is required.")
        session = GameSession(
            user_id=user_id,
            document_id=document_id,
            game_type=game_type,
            difficulty=max(1, min(5, difficulty)),
            status=GameSessionStatus.IN_PROGRESS,
            level_reached=game_level,
            score=0,
            max_score=0,
            correct_count=0,
            incorrect_count=0,
            config={
                "mode": game_type.value,
                "source_grounded": require_source_refs,
                "game_level": game_level,
                "timer_seconds": max(0, min(300, timer_seconds)),
            },
            state={
                "concept_id": str(concept_id) if concept_id else None,
                "game_level": game_level,
                "next_round": 1,
            },
            summary={},
        )
        if require_source_refs:
            session.config["question_count"] = question_count
        self.db.add(session)
        self.db.commit()
        self.db.refresh(session)
        return session

    def game_progression_for_user(
        self,
        user_id: UUID,
        document_id: UUID,
        concept_id: UUID,
        game_type: GameType,
    ) -> dict[str, Any]:
        concept = self._owned_concept(user_id, concept_id)
        if concept.document_id != document_id:
            raise HTTPException(status_code=404, detail="Concept not found in this document.")
        sessions = list(
            self.db.scalars(
                select(GameSession).where(
                    GameSession.user_id == user_id,
                    GameSession.document_id == document_id,
                    GameSession.game_type == game_type,
                    GameSession.status == GameSessionStatus.COMPLETED,
                )
            ).all()
        )
        results = []
        unlocked_level = 1
        for session in sessions:
            if str((session.state or {}).get("concept_id")) != str(concept_id):
                continue
            level = int((session.config or {}).get("game_level", 1))
            summary = session.summary or {}
            attempt_count = int(summary.get("correct_count", 0)) + int(summary.get("incorrect_count", 0))
            did_unlock = bool(summary.get(
                "unlocks_next_level",
                attempt_count >= 5
                and int(summary.get("score", 0)) >= 400
                and float(summary.get("accuracy", 0)) >= 80,
            ))
            if did_unlock:
                unlocked_level = max(unlocked_level, min(5, level + 1))
            results.append({
                "level": level,
                "accuracy": float(summary.get("accuracy", 0)),
                "score": int(summary.get("score", 0)),
                "stars": int(summary.get("stars", 0)),
                "reward_points": int(summary.get("reward_points", 0)),
                "unlocked_next_level": did_unlock,
            })
        completed_levels = sorted({row["level"] for row in results})
        best_scores = {
            str(level): max(row["score"] for row in results if row["level"] == level)
            for level in completed_levels
        }
        return {
            "unlocked_level": unlocked_level,
            "highest_completed_level": max(completed_levels, default=0),
            "completed_levels": completed_levels,
            "level_results": results,
            "best_scores": best_scores,
        }

    def submit_quiz_attempt(
        self,
        user_id: UUID,
        game_session_id: UUID,
        question_id: UUID,
        answer: Any,
        round_number: int,
        time_spent_ms: int,
        game_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        session = self.db.scalar(
            select(GameSession).where(
                GameSession.id == game_session_id,
                GameSession.user_id == user_id,
            )
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Game session not found.")
        question = self.db.scalar(
            select(Question).where(Question.id == question_id, Question.user_id == user_id)
        )
        if question is None:
            raise HTTPException(status_code=404, detail="Question not found.")
        expected_concept_id = (session.state or {}).get("concept_id")
        if expected_concept_id and str(question.concept_id) != expected_concept_id:
            raise HTTPException(status_code=404, detail="Question is not part of this game.")
        if session.config.get("source_grounded"):
            concept = self._owned_concept(user_id, question.concept_id)
            if (
                question.question_type != QuestionType.MCQ
                or not question.source_refs
                or (question.q_metadata or {}).get("prompt_version") == "deterministic-v1"
                or not self._usable_question(
                    question,
                    concept,
                    self._question_source_refs(concept),
                )
            ):
                raise HTTPException(
                    status_code=422,
                    detail="This question is not an eligible source-grounded MCQ for the selected concept.",
                )
            chunk_ids = [
                UUID(source_ref["chunk_id"])
                for source_ref in question.source_refs
                if source_ref.get("chunk_id")
            ]
            source_match = self.db.scalar(
                select(SourceReference.id)
                .join(DocumentChunk, DocumentChunk.id == SourceReference.chunk_id)
                .where(
                    SourceReference.concept_id == question.concept_id,
                    SourceReference.document_id == session.document_id,
                    SourceReference.chunk_id.in_(chunk_ids),
                    DocumentChunk.document_id == session.document_id,
                )
            ) if chunk_ids else None
            if not source_match:
                raise HTTPException(
                    status_code=422,
                    detail="This question is missing a source excerpt for the selected document.",
                )
        if session.status != GameSessionStatus.IN_PROGRESS:
            raise HTTPException(status_code=409, detail="This game session is already complete.")
        if session.config.get("source_grounded") and abs(question.difficulty - session.difficulty) > 1:
            raise HTTPException(
                status_code=409,
                detail="Question difficulty is outside the current adaptive progression.",
            )
        attempts_count = self.db.scalar(
            select(func.count(GameAttempt.id)).where(
                GameAttempt.user_id == user_id,
                GameAttempt.game_session_id == game_session_id,
            )
        ) or 0
        if round_number != attempts_count + 1:
            raise HTTPException(
                status_code=409,
                detail=f"Expected answer for round {attempts_count + 1}.",
            )
        question_count = min(5, max(1, int((session.config or {}).get("question_count", 5))))
        if round_number > question_count:
            raise HTTPException(status_code=409, detail="This game session has no more questions.")
        repeated_question = self.db.scalar(
            select(GameAttempt.id).where(
                GameAttempt.user_id == user_id,
                GameAttempt.game_session_id == game_session_id,
                GameAttempt.question_id == question_id,
            )
        )
        if repeated_question is not None:
            raise HTTPException(status_code=409, detail="This question was already answered in this game.")

        result = self.submit_answer(
            user_id,
            question_id,
            None,
            answer,
            time_spent_ms,
            commit=False,
        )
        points = 100 if result["is_correct"] else 0
        session.score += points
        session.max_score += 100
        session.correct_count += 1 if result["is_correct"] else 0
        session.incorrect_count += 0 if result["is_correct"] else 1
        session.duration_ms += time_spent_ms
        session.difficulty = question.difficulty
        session.level_reached = int((session.config or {}).get("game_level", session.level_reached))
        stored_run_state = self._safe_game_state((session.state or {}).get("run_state", {}))
        submitted_run_state = self._safe_game_state(game_state)
        run_state = {
            **stored_run_state,
            **{
                key: value
                for key, value in submitted_run_state.items()
                if key in {"checkpoint_count", "player_x", "player_y", "distance", "checkpoint_ready"}
            },
        }
        if "lives" in submitted_run_state:
            run_state["lives"] = min(
                int(stored_run_state.get("lives", 3)),
                int(submitted_run_state["lives"]),
            )
        run_state = self._advance_game_state(
            session.game_type,
            run_state,
            result["is_correct"],
            question_count,
        )
        session.state = {
            **(session.state or {}),
            "next_round": round_number + 1,
            "last_question_id": str(question.id),
            "run_state": run_state,
        }
        game_attempt = GameAttempt(
            user_id=user_id,
            game_session_id=session.id,
            concept_id=question.concept_id,
            question_id=question.id,
            round_number=round_number,
            difficulty=question.difficulty,
            is_correct=result["is_correct"],
            points_earned=points,
            time_spent_ms=time_spent_ms,
            action_payload={"answer": answer, "game_state": run_state},
            outcome_feedback=result["feedback"],
        )
        self.db.add(game_attempt)
        self.db.commit()
        self.db.refresh(session)
        return {
            "game_session_id": session.id,
            "is_correct": result["is_correct"],
            "score": result["score"],
            "points_earned": points,
            "level_reached": session.level_reached,
            "session_score": session.score,
            "feedback": result["feedback"],
            "mastery": result["mastery"],
        }

    @staticmethod
    def _advance_game_state(
        game_type: GameType,
        run_state: dict[str, Any],
        is_correct: bool,
        question_count: int = 5,
    ) -> dict[str, Any]:
        state = dict(run_state)
        lives = int(state.get("lives", 3))
        if game_type == GameType.CAR_RACER:
            distance = float(state.get("distance", 0))
            state["distance"] = min(1000000, max(0, distance + (260 if is_correct else -180)))
            if not is_correct:
                state["lives"] = max(0, lives - 1)
        elif game_type == GameType.ESCAPE_ROOM:
            if is_correct:
                state["room_index"] = min(100, int(state.get("room_index", 0)) + 1)
            else:
                state["lives"] = max(0, lives - 1)
        elif game_type == GameType.BOSS_BATTLE:
            if is_correct:
                damage = (100 + max(1, question_count) - 1) // max(1, question_count)
                state["boss_health"] = max(0, int(state.get("boss_health", 100)) - damage)
                state["combo"] = min(100, int(state.get("combo", 0)) + 1)
            else:
                state["combo"] = 0
                state["lives"] = max(0, lives - 1)
        elif game_type == GameType.QUIZ_CHALLENGE:
            state["combo"] = min(100, int(state.get("combo", 0)) + 1) if is_correct else 0
            if not is_correct:
                state["lives"] = max(0, lives - 1)
        state["checkpoint_ready"] = True
        return state

    @staticmethod
    def _safe_game_state(game_state: dict[str, Any] | None) -> dict[str, Any]:
        if not game_state:
            return {}
        numeric_limits = {
            "checkpoint_count": (0, 100),
            "player_x": (0, 5000),
            "player_y": (0, 5000),
            "distance": (0, 1000000),
            "room_index": (0, 100),
            "lives": (0, 10),
            "boss_health": (0, 100),
            "combo": (0, 100),
        }
        safe_state: dict[str, Any] = {}
        for key, (minimum, maximum) in numeric_limits.items():
            value = game_state.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                safe_state[key] = max(minimum, min(maximum, value))
        checkpoint_ready = game_state.get("checkpoint_ready")
        if isinstance(checkpoint_ready, bool):
            safe_state["checkpoint_ready"] = checkpoint_ready
        return safe_state

    def game_sessions_for_user(self, user_id: UUID) -> list[GameSession]:
        return list(
            self.db.scalars(
                select(GameSession)
                .where(
                    GameSession.user_id == user_id,
                    GameSession.status == GameSessionStatus.IN_PROGRESS,
                    GameSession.config["source_grounded"].as_boolean().is_(True),
                )
                .order_by(GameSession.created_at.desc())
            ).all()
        )

    def game_session_state(self, user_id: UUID, game_session_id: UUID) -> tuple[GameSession, list[GameAttempt]]:
        session = self.db.scalar(
            select(GameSession).where(
                GameSession.id == game_session_id,
                GameSession.user_id == user_id,
                GameSession.config["source_grounded"].as_boolean().is_(True),
            )
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Game session not found.")
        attempts = list(
            self.db.scalars(
                select(GameAttempt)
                .where(
                    GameAttempt.game_session_id == game_session_id,
                    GameAttempt.user_id == user_id,
                )
                .order_by(GameAttempt.round_number)
            ).all()
        )
        return session, attempts

    def complete_game_session(
        self,
        user_id: UUID,
        game_session_id: UUID,
        won: bool | None = None,
    ) -> GameSession:
        session = self.db.scalar(
            select(GameSession).where(
                GameSession.id == game_session_id,
                GameSession.user_id == user_id,
            )
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Game session not found.")
        if session.status == GameSessionStatus.IN_PROGRESS:
            session.status = GameSessionStatus.COMPLETED
            session.completed_at = utcnow()
            attempt_count = session.correct_count + session.incorrect_count
            question_count = min(5, max(1, int((session.config or {}).get("question_count", 5))))
            completed_question_count = attempt_count >= question_count
            accuracy = round(100 * session.correct_count / attempt_count, 1) if attempt_count else 0
            earned_stars = (
                3 if completed_question_count and accuracy >= 100
                else 2 if completed_question_count and accuracy >= 80
                else 1 if completed_question_count and accuracy >= 60
                else 0
            )
            run_state = (session.state or {}).get("run_state", {})
            actual_win = bool(won) and completed_question_count and accuracy >= 60
            if session.game_type == GameType.ESCAPE_ROOM:
                required_rooms = min(4, question_count)
                actual_win = (
                    actual_win
                    and int(run_state.get("room_index", 0)) >= required_rooms
                    and int(run_state.get("lives", 3)) > 0
                )
            elif session.game_type == GameType.BOSS_BATTLE:
                actual_win = (
                    actual_win
                    and int(run_state.get("boss_health", 100)) <= 0
                    and int(run_state.get("lives", 3)) > 0
                )
            game_level = int((session.config or {}).get("game_level", 1))
            unlocks_next_level = (
                actual_win
                and attempt_count >= 5
                and session.score >= 400
                and accuracy >= 80
                and game_level < 5
            )
            session.summary = {
                "score": session.score,
                "max_score": session.max_score,
                "correct_count": session.correct_count,
                "incorrect_count": session.incorrect_count,
                "accuracy": accuracy,
                "won": actual_win,
                "stars": earned_stars,
                "reward_points": session.score + earned_stars * 25,
                "rewards": [f"level-{game_level}-completed"] if actual_win else [],
                "unlocks_next_level": unlocks_next_level,
            }
            if unlocks_next_level:
                session.summary["rewards"].append(f"level-{game_level + 1}-unlocked")
            self.db.commit()
            self.db.refresh(session)
        return session

    def learning_history(self, user_id: UUID, limit: int = 20) -> list[dict[str, Any]]:
        attempts = list(
            self.db.scalars(
                select(QuestionAttempt)
                .where(QuestionAttempt.user_id == user_id)
                .order_by(QuestionAttempt.created_at.desc())
                .limit(limit)
            ).all()
        )
        history = []
        for attempt in attempts:
            concept = self.db.get(Concept, attempt.concept_id)
            question = self.db.get(Question, attempt.question_id)
            history.append({
                "attempt_id": attempt.id,
                "concept_id": attempt.concept_id,
                "concept_name": concept.name if concept else "Concept",
                "question_prompt": question.prompt if question else "",
                "is_correct": attempt.is_correct,
                "score": round(attempt.score * 100.0, 1),
                "difficulty": attempt.difficulty,
                "attempted_at": attempt.created_at,
            })
        return history

    def record_understanding(
        self,
        user_id: UUID,
        session_id: UUID,
        understood: bool,
        representation: str | None,
    ) -> dict[str, Any]:
        session = self.db.scalar(
            select(LearningSession).where(
                LearningSession.id == session_id,
                LearningSession.user_id == user_id,
            )
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Learning session not found.")
        data = dict(session.session_data or {})
        data["understood"] = understood
        data["understood_at"] = utcnow().isoformat()
        if representation:
            data["understanding_representation"] = representation
        session.session_data = data
        self.db.commit()
        return data

    def dashboard(self, user_id: UUID) -> dict[str, Any]:
        mastery = self.mastery_for_user(user_id)
        history = self.learning_history(user_id, limit=10)
        recommendations = self.recommendations_for_user(user_id)
        documents = list(
            self.db.scalars(
                select(Document)
                .where(Document.user_id == user_id)
                .order_by(Document.updated_at.desc())
                .limit(5)
            ).all()
        )
        weak = sorted(
            [row for row in mastery if row["mastery_score"] < 60 or row["consecutive_incorrect"] > 0],
            key=lambda row: row["mastery_score"],
        )
        average = (
            round(sum(row["mastery_score"] for row in mastery) / len(mastery), 1)
            if mastery else 0.0
        )
        return {
            "progress": {
                "concepts_practiced": len(mastery),
                "average_mastery": average,
                "attempts": sum(row["total_attempts"] for row in mastery),
                "strong_concepts": sum(row["level"] == "STRONG_UNDERSTANDING" for row in mastery),
            },
            "mastery": mastery,
            "weak_topics": weak,
            "recent_activity": history,
            "recent_documents": [
                {
                    "id": doc.id,
                    "title": doc.title,
                    "status": doc.status.value,
                    "updated_at": doc.updated_at,
                }
                for doc in documents
            ],
            "recommendations": [
                {
                    "concept_id": rec.concept_id,
                    "action_type": rec.action_type,
                    "recommended_representation": rec.recommended_representation,
                    "priority": rec.priority,
                    "reason": rec.reason,
                    "evidence": rec.evidence,
                }
                for rec in recommendations
            ],
        }

    def recommendations_for_user(self, user_id: UUID) -> list[AdaptiveRecommendation]:
        rows = list(
            self.db.scalars(
                select(AdaptiveRecommendation)
                .where(
                    AdaptiveRecommendation.user_id == user_id,
                    AdaptiveRecommendation.is_resolved.is_(False),
                )
                .order_by(AdaptiveRecommendation.priority, AdaptiveRecommendation.created_at.desc())
            ).all()
        )
        if rows:
            return rows
        weak = [
            row for row in self.mastery_for_user(user_id)
            if row["mastery_score"] < 60 or row["consecutive_incorrect"] > 0
        ]
        if weak:
            row = weak[0]
            recommendation = AdaptiveRecommendation(
                user_id=user_id,
                concept_id=row["concept_id"],
                action_type="RELEARN",
                recommended_representation="simple_explanation",
                priority=1,
                reason="Your recent attempts indicate this concept needs another explanation and practice.",
                evidence={
                    "mastery_score": round(row["mastery_score"], 1),
                    "recent_accuracy": round(row["recent_accuracy"], 1),
                    "consecutive_incorrect": row["consecutive_incorrect"],
                },
            )
            self.db.add(recommendation)
            self.db.commit()
            return [recommendation]
        return []
