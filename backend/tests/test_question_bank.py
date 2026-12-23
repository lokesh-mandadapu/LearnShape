import asyncio
import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select

from app.core.exceptions import AIQuotaError, RateLimitError
from app.models.content import Question, QuestionType
from app.models.document import (
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    ExtractionMethod,
)
from app.models.game import GameType
from app.models.knowledge import Chapter, Concept, SourceReference, Subject, Topic
from app.models.user import User
from app.services.learning_service import LearningService
from app.services.ai_service import GeminiProvider
from app.services.question_bank import (
    _educational_evidence_records,
    clean_question_source_text,
    is_educationally_useful,
    QuestionBankGenerator,
    QuestionBatchError,
    source_question_capacity,
)


SOURCE_QUOTE = "Photosynthesis converts light energy into chemical energy in plants."


def test_gemini_provider_failure_does_not_log_or_return_sensitive_error_details(caplog):
    class FailingModels:
        def generate_content(self, **_kwargs):
            raise RuntimeError("api_key=private-test-value")

    provider = GeminiProvider.__new__(GeminiProvider)
    provider.settings = SimpleNamespace(ai_timeout_seconds=1, ai_max_retries=0)
    provider.model = "offline-test-model"
    provider._client = SimpleNamespace(models=FailingModels())

    with caplog.at_level(logging.WARNING):
        with pytest.raises(RuntimeError, match="Gemini provider request failed") as error:
            asyncio.run(provider.generate_json("offline test prompt"))

    assert "private-test-value" not in str(error.value)
    assert "private-test-value" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_gemini_quota_error_is_not_retried_or_exposed(caplog):
    class QuotaModels:
        calls = 0

        def generate_content(self, **_kwargs):
            self.calls += 1
            error = RuntimeError("private provider response")
            error.code = 429
            error.status = "RESOURCE_EXHAUSTED"
            raise error

    models = QuotaModels()
    provider = GeminiProvider.__new__(GeminiProvider)
    provider.settings = SimpleNamespace(ai_timeout_seconds=1, ai_max_retries=3)
    provider.model = "offline-test-model"
    provider._client = SimpleNamespace(models=models)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(AIQuotaError, match="quota is exhausted") as error:
            asyncio.run(provider.generate_json("offline test prompt"))

    assert models.calls == 1
    assert "private provider response" not in str(error.value)
    assert "private provider response" not in caplog.text


class FixtureGenerator:
    def __init__(self, source_sentence_id: int = 0) -> None:
        self.source_sentence_id = source_sentence_id
        self.prompts: list[str] = []

    async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
        self.prompts.append(prompt)
        return {
            "questions": [
                {
                    "prompt": f"How does photosynthesis change light energy, item {index}?",
                    "focus": f"photosynthesis energy conversion {index}",
                    "options": [
                        {"id": "a", "text": "It converts light energy into chemical energy."},
                        {"id": "b", "text": "It converts chemical energy into light energy."},
                        {"id": "c", "text": "It converts plant material into animal energy."},
                        {"id": "d", "text": "It converts water directly into light energy."},
                    ],
                    "correct_option_id": "a",
                    "explanation": (
                        "Because the process changes light energy into chemical energy, "
                        "it performs the conversion described in the source."
                    ),
                    "source_evidence_id": self.source_sentence_id,
                }
                for index in range(1, 6)
            ]
        }


def _create_grounded_concept(db_session, email: str = "generated-bank@example.com"):
    user = User(email=email, password_hash="test-hash")
    db_session.add(user)
    db_session.flush()
    document = Document(
        user_id=user.id,
        title="Photosynthesis source",
        original_filename="photosynthesis.pdf",
        size_bytes=100,
        sha256_hash="d" * 64,
        storage_backend="local",
        storage_key="photosynthesis.pdf",
        status=DocumentStatus.COMPLETED,
        page_count=1,
        extracted_page_count=1,
        semantic_status="COMPLETED",
    )
    db_session.add(document)
    db_session.flush()
    subject = Subject(document_id=document.id, name="Science", normalized_name="science")
    db_session.add(subject)
    db_session.flush()
    chapter = Chapter(subject_id=subject.id, title="Plants", order_index=0)
    db_session.add(chapter)
    db_session.flush()
    topic = Topic(chapter_id=chapter.id, title="Photosynthesis", order_index=0)
    db_session.add(topic)
    db_session.flush()
    concept = Concept(
        document_id=document.id,
        topic_id=topic.id,
        name="Photosynthesis",
        normalized_name="photosynthesis",
        definition=SOURCE_QUOTE,
    )
    db_session.add(concept)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        text=SOURCE_QUOTE,
        char_count=len(SOURCE_QUOTE),
        source_pages=[1],
    )
    db_session.add(chunk)
    db_session.flush()
    db_session.add(
        SourceReference(
            document_id=document.id,
            chunk_id=chunk.id,
            topic_id=topic.id,
            concept_id=concept.id,
            page_number=1,
            excerpt=SOURCE_QUOTE,
        )
    )
    db_session.commit()
    return user, document, concept


def test_generated_question_is_committed_retrieved_and_used_by_game_service(
    db_session,
    test_settings,
):
    user, document, concept = _create_grounded_concept(db_session)
    generator = QuestionBankGenerator(FixtureGenerator(), "fixture-model")
    service = LearningService(db_session, generator, test_settings)

    generated = service.generate_practice(
        user.id,
        concept.id,
        1,
        None,
        ["mcq"],
        bank_target=1,
    )
    assert len(generated) == 1
    question_id = generated[0].id
    assert service._usable_question(generated[0], concept, service._question_source_refs(concept))
    assert service.question_bank_status(user.id, concept.id)["target_count"] == 1

    db_session.expunge_all()
    service = LearningService(db_session, generator, test_settings)
    retrieved = service.generate_practice(
        user.id,
        concept.id,
        1,
        None,
        ["mcq"],
        bank_target=1,
    )
    assert [question.id for question in retrieved] == [question_id]

    game = service.create_quiz_session(
        user.id,
        document.id,
        concept.id,
        1,
        GameType.QUIZ_CHALLENGE,
        require_source_refs=True,
    )
    result = service.submit_quiz_attempt(
        user.id,
        game.id,
        question_id,
        "a",
        1,
        0,
    )
    assert result["is_correct"] is True
    assert db_session.get(Question, question_id) is not None


def test_rejected_distractors_are_not_saved_and_valid_bank_rows_are_preserved(
    db_session,
    test_settings,
    caplog,
):
    user, _document, concept = _create_grounded_concept(
        db_session,
        "preserved-bank@example.com",
    )
    refs = LearningService(db_session)._question_source_refs(concept)
    valid_question = QuestionBankGenerator(
        FixtureGenerator(),
        "fixture-model",
    ).generate_batch(
        concept.name,
        SOURCE_QUOTE,
        refs,
        [1],
        set(),
        concept_definition=concept.definition,
    )[0]
    valid_question.user_id = user.id
    valid_question.concept_id = concept.id
    db_session.add(valid_question)
    db_session.commit()
    preserved_id = valid_question.id
    second_sentence = "Chlorophyll captures light energy in leaves for photosynthesis."
    source_ref = db_session.scalar(
        select(SourceReference).where(SourceReference.concept_id == concept.id)
    )
    chunk = db_session.get(DocumentChunk, source_ref.chunk_id)
    chunk.text = f"{SOURCE_QUOTE} {second_sentence}"
    chunk.char_count = len(chunk.text)
    source_ref.excerpt = chunk.text
    db_session.commit()

    class IrrelevantDistractorGenerator(FixtureGenerator):
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            payload = await super().generate_json(prompt, max_output_tokens)
            for item in payload["questions"]:
                item["options"][3]["text"] = (
                    "By removing unnecessary pages to decrease processing overhead."
                )
            return payload

    service = LearningService(
        db_session,
        QuestionBankGenerator(IrrelevantDistractorGenerator(), "fixture-model"),
        test_settings,
    )
    with caplog.at_level(logging.WARNING):
        returned = service.generate_practice(
            user.id,
            concept.id,
            2,
            None,
            ["mcq"],
            bank_target=2,
        )

    assert [question.id for question in returned] == [preserved_id]
    assert "citation_or_educational_quality" in caplog.text
    rows = list(
        db_session.scalars(
            select(Question).where(
                Question.user_id == user.id,
                Question.concept_id == concept.id,
            )
        ).all()
    )
    assert [question.id for question in rows] == [preserved_id]
    assert service.question_bank_status(user.id, concept.id)["total_questions"] == 1


def test_generation_request_is_capped_by_explanatory_evidence_units():
    provider = FixtureGenerator()
    generator = QuestionBankGenerator(provider, "fixture-model")
    source_refs = [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}]

    questions = generator.generate_batch(
        "Photosynthesis",
        SOURCE_QUOTE,
        source_refs,
        [1, 1, 1, 1, 1],
        set(),
    )

    assert len(questions) == 1
    assert "Requested difficulties: [1]" in provider.prompts[0]


def test_empty_generation_returns_no_questions_with_a_retryable_bank_status(
    db_session,
    test_settings,
):
    user, _document, concept = _create_grounded_concept(
        db_session,
        "empty-bank@example.com",
    )

    class EmptyPayloadGenerator:
        def __init__(self) -> None:
            self.calls = 0

        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            self.calls += 1
            return {"questions": []}

    provider = EmptyPayloadGenerator()
    service = LearningService(
        db_session,
        QuestionBankGenerator(provider, "fixture-model"),
        test_settings,
    )

    assert service.generate_practice(
        user.id,
        concept.id,
        5,
        None,
        ["mcq"],
    ) == []
    status = service.question_bank_status(user.id, concept.id)

    assert provider.calls == 2
    assert status["total_questions"] == 0
    assert status["unseen_questions"] == 0
    assert status["target_count"] == 1
    assert status["status"] == "failed"
    assert "no supported educational questions" in status["message"]
    assert db_session.scalars(
        select(Question).where(Question.user_id == user.id, Question.concept_id == concept.id)
    ).all() == []


def test_guest_quota_is_consumed_for_each_bounded_provider_request():
    class EmptyPayloadGenerator:
        def __init__(self) -> None:
            self.calls = 0

        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            self.calls += 1
            return {"questions": []}

    provider = EmptyPayloadGenerator()
    generator = QuestionBankGenerator(provider, "fixture-model")
    quota_checks = 0

    def consume_request():
        nonlocal quota_checks
        quota_checks += 1
        if quota_checks == 2:
            raise RateLimitError("The guest Gemini request limit has been reached.")

    with pytest.raises(QuestionBatchError, match="quota is exhausted"):
        generator.generate_batch(
            "Photosynthesis",
            SOURCE_QUOTE,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
            [1],
            set(),
            before_request=consume_request,
        )

    assert provider.calls == 1
    assert quota_checks == 2


def test_provider_quota_failure_is_persisted_as_retryable_not_insufficient(
    db_session,
    test_settings,
):
    user, _document, concept = _create_grounded_concept(
        db_session,
        "provider-quota@example.com",
    )

    class QuotaGenerator:
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            raise AIQuotaError("The Gemini provider quota is exhausted. Try again later.")

    service = LearningService(
        db_session,
        QuestionBankGenerator(QuotaGenerator(), "fixture-model"),
        test_settings,
    )
    with pytest.raises(HTTPException) as error:
        service.generate_practice(user.id, concept.id, 5, None, ["mcq"])

    assert error.value.status_code == 429
    db_session.expunge_all()
    status = LearningService(db_session).question_bank_status(user.id, concept.id)
    assert status["status"] == "failed"
    assert status["source_insufficient"] is False
    assert "quota is exhausted" in status["message"]


@pytest.mark.parametrize(
    "game_type",
    [
        GameType.QUIZ_CHALLENGE,
        GameType.CAR_RACER,
        GameType.ESCAPE_ROOM,
        GameType.BOSS_BATTLE,
    ],
)
def test_all_game_modes_complete_with_a_source_limited_single_question_bank(
    db_session,
    test_settings,
    game_type,
):
    user, document, concept = _create_grounded_concept(
        db_session,
        f"short-bank-{game_type.value}@example.com",
    )
    service = LearningService(
        db_session,
        QuestionBankGenerator(FixtureGenerator(), "fixture-model"),
        test_settings,
    )
    question = service.generate_practice(
        user.id,
        concept.id,
        1,
        None,
        ["mcq"],
        bank_target=1,
    )[0]
    correct_answer = question.correct_answer["selected_option_id"]
    game = service.create_quiz_session(
        user.id,
        document.id,
        concept.id,
        1,
        game_type,
        require_source_refs=True,
    )

    assert game.config["question_count"] == 1
    commits = []
    listener = lambda _session: commits.append(True)
    event.listen(db_session, "before_commit", listener)
    try:
        attempt = service.submit_quiz_attempt(
            user.id,
            game.id,
            question.id,
            correct_answer,
            1,
            0,
        )
    finally:
        event.remove(db_session, "before_commit", listener)
    assert attempt["is_correct"] is True
    assert len(commits) == 1
    if game_type == GameType.BOSS_BATTLE:
        assert game.state["run_state"]["boss_health"] == 0
    if game_type == GameType.ESCAPE_ROOM:
        assert game.state["run_state"]["room_index"] == 1

    completed = service.complete_game_session(user.id, game.id, True)
    assert completed.summary["won"] is True
    assert completed.summary["stars"] == 3


def test_partial_bank_reports_valid_count_without_filling_missing_evidence(
    db_session,
    test_settings,
):
    user, _document, concept = _create_grounded_concept(
        db_session,
        "partial-bank@example.com",
    )
    second_sentence = "Chlorophyll captures light energy in leaves for photosynthesis."
    source_ref = db_session.scalar(
        select(SourceReference).where(SourceReference.concept_id == concept.id)
    )
    chunk = db_session.get(DocumentChunk, source_ref.chunk_id)
    chunk.text = f"{SOURCE_QUOTE} {second_sentence}"
    chunk.char_count = len(chunk.text)
    source_ref.excerpt = chunk.text
    db_session.commit()

    service = LearningService(
        db_session,
        QuestionBankGenerator(FixtureGenerator(), "fixture-model"),
        test_settings,
    )
    questions = service.generate_practice(
        user.id,
        concept.id,
        5,
        None,
        ["mcq"],
    )
    status = service.question_bank_status(user.id, concept.id)

    assert len(questions) == 1
    assert status["total_questions"] == 1
    assert status["target_count"] == 2
    assert status["status"] == "partial"
    assert "1 eligible question(s) are available from 2 source evidence unit(s)" in status["message"]


def test_question_bank_creates_source_cited_unique_mcqs_with_requested_difficulty():
    provider = FixtureGenerator()
    generator = QuestionBankGenerator(provider, "fixture-model")
    source_refs = [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}]

    questions = generator.generate_batch(
        "Photosynthesis",
        SOURCE_QUOTE,
        source_refs,
        [2],
        set(),
    )

    assert len(questions) == 1
    assert [question.difficulty for question in questions] == [2]
    assert all(question.question_type.value == "mcq" for question in questions)
    assert questions[0].source_refs[0]["chunk_id"] == source_refs[0]["chunk_id"]
    assert all(question.q_metadata["ai_model"] == "fixture-model" for question in questions)
    assert len({question.fingerprint for question in questions}) == 1
    assert "Do not use outside knowledge" in provider.prompts[0]
    assert "Do not merely restate a sentence" in provider.prompts[0]


def test_question_bank_generates_from_a_procedural_source_example():
    code = (
        "text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)\n"
        "split_docs = text_splitter.split_documents(cleaned_pages)"
    )
    source_refs = [
        {
            "chunk_id": "chunking-definition",
            "page_number": 39,
            "excerpt": "Chunking: Breaking text into small pieces, making indexing more efficient.",
        },
        {"chunk_id": "chunking-code", "page_number": 42, "excerpt": code},
    ]

    class ProceduralExampleGenerator:
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            return {
                "questions": [
                    {
                        "prompt": "Which call in the example applies the configured splitter to cleaned pages?",
                        "focus": "Applying the chunk splitter",
                        "options": [
                            {"id": "a", "text": "text_splitter.split_documents(cleaned_pages)"},
                            {
                                "id": "b",
                                "text": "RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)",
                            },
                            {"id": "c", "text": "cleaned_pages = text_splitter.split_documents(split_docs)"},
                            {"id": "d", "text": "split_docs = RecursiveCharacterTextSplitter(cleaned_pages)"},
                        ],
                        "correct_option_id": "a",
                        "explanation": (
                            "The example applies the configured splitter with split_documents(cleaned_pages) "
                            "and assigns the resulting documents to split_docs."
                        ),
                        "source_evidence_id": 1,
                    }
                ]
            }

    questions = QuestionBankGenerator(
        ProceduralExampleGenerator(),
        "fixture-model",
    ).generate_batch(
        "Chunking",
        "\n\n".join(ref["excerpt"] for ref in source_refs),
        source_refs,
        [2],
        set(),
        concept_definition="Breaking text into small pieces, making indexing more efficient.",
    )

    assert len(questions) == 1
    assert questions[0].source_refs == [source_refs[1]]
    assert questions[0].correct_answer == {"selected_option_id": "a"}


def test_question_bank_rejects_questions_without_verifiable_source_quotes():
    generator = QuestionBankGenerator(FixtureGenerator(99), "fixture-model")

    with pytest.raises(QuestionBatchError, match="educationally useful"):
        generator.generate_batch(
            "Photosynthesis",
            SOURCE_QUOTE,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
            [2] * 5,
            set(),
        )


def test_question_bank_rejects_a_question_prompt_not_grounded_in_its_source_quote():
    class UnrelatedPromptGenerator(FixtureGenerator):
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            payload = await super().generate_json(prompt, max_output_tokens)
            for item in payload["questions"]:
                item["prompt"] = "How many moons orbit Saturn?"
            return payload

    generator = QuestionBankGenerator(UnrelatedPromptGenerator(), "fixture-model")

    with pytest.raises(QuestionBatchError, match="educationally useful"):
        generator.generate_batch(
            "Photosynthesis",
            SOURCE_QUOTE,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
            [2],
            set(),
        )


def test_question_bank_does_not_require_focus_label_to_repeat_source_words():
    class ParaphrasedFocusGenerator(FixtureGenerator):
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            payload = await super().generate_json(prompt, max_output_tokens)
            payload["questions"][0]["focus"] = "conversion process"
            return payload

    generator = QuestionBankGenerator(ParaphrasedFocusGenerator(), "fixture-model")
    questions = generator.generate_batch(
        "Photosynthesis",
        SOURCE_QUOTE,
        [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
        [2],
        set(),
    )

    assert len(questions) == 1


def test_educational_quality_accepts_effect_explanation_using_which_makes():
    source = "Chunking breaks text into smaller pieces, which makes indexing more efficient."
    citation = {"chunk_id": "chunking-source", "page_number": 39, "excerpt": source}

    assert is_educationally_useful(
        prompt="How does chunking affect indexing?",
        focus="Chunking and indexing",
        options=[
            {"id": "a", "text": "It divides text into smaller pieces for indexing."},
            {"id": "b", "text": "It combines all text into one unbroken sequence."},
            {"id": "c", "text": "It replaces indexing with unrelated image editing."},
            {"id": "d", "text": "It removes the need to organize text at all."},
        ],
        correct_option_id="a",
        explanation=(
            "The source says chunking breaks text into smaller pieces, which makes "
            "indexing more efficient."
        ),
        concept_name="Chunking",
        concept_definition="Chunking breaks text into smaller pieces.",
        source_refs=[citation],
        allowed_refs=[citation],
    )


def test_quality_filter_rejects_captured_chunking_question_with_unrelated_distractors():
    source = {
        "chunk_id": "chunking-source",
        "page_number": 39,
        "excerpt": "Chunking: Breaking text into small pieces, making indexing more efficient.",
    }
    allowed_refs = [
        source,
        {
            "chunk_id": "chunking-source",
            "page_number": 40,
            "excerpt": "Common methods of chunking: sentence; paragraph; page; section; semantically.",
        },
        {
            "chunk_id": "chunking-source",
            "page_number": 41,
            "excerpt": "from langchain.text_splitter import RecursiveCharacterTextSplitter",
        },
        {
            "chunk_id": "chunking-source",
            "page_number": 42,
            "excerpt": (
                "text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)\n"
                "split_docs = text_splitter.split_documents(cleaned_pages)"
            ),
        },
    ]

    assert not is_educationally_useful(
        prompt="How does the process of chunking improve text handling?",
        focus="Effect of chunking",
        options=[
            {
                "id": "a",
                "text": "By breaking text into small pieces to make indexing more efficient.",
            },
            {
                "id": "b",
                "text": "By combining multiple documents into a single large file to save storage space.",
            },
            {
                "id": "c",
                "text": "By translating documents into semantic code for faster execution.",
            },
            {
                "id": "d",
                "text": "By removing unnecessary pages to decrease processing overhead.",
            },
        ],
        correct_option_id="a",
        explanation=(
            "The evidence explicitly states that chunking involves breaking text into small "
            "pieces, which makes indexing more efficient."
        ),
        concept_name="Chunking",
        concept_definition="Breaking text into small pieces makes indexing more efficient.",
        source_refs=[source],
        allowed_refs=allowed_refs,
    )


def test_quality_filter_accepts_supported_procedural_question_without_fixed_prompt_phrases():
    code = (
        "text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)\n"
        "split_docs = text_splitter.split_documents(cleaned_pages)"
    )
    citation = {"chunk_id": "chunking-code", "page_number": 42, "excerpt": code}

    assert is_educationally_useful(
        prompt="Which call in the example applies the configured splitter to cleaned pages?",
        focus="Applying the chunk splitter",
        options=[
            {"id": "a", "text": "text_splitter.split_documents(cleaned_pages)"},
            {"id": "b", "text": "RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)"},
            {"id": "c", "text": "cleaned_pages = text_splitter.split_documents(split_docs)"},
            {"id": "d", "text": "split_docs = RecursiveCharacterTextSplitter(cleaned_pages)"},
        ],
        correct_option_id="a",
        explanation=(
            "The example applies the configured splitter with split_documents(cleaned_pages) "
            "and assigns the resulting documents to split_docs."
        ),
        concept_name="Chunking",
        concept_definition="Breaking text into small pieces makes indexing more efficient.",
        source_refs=[citation],
        allowed_refs=[citation],
    )


def test_quality_filter_rejects_cleanup_distractor_even_when_pages_appear_in_source():
    source = {
        "chunk_id": "chunking-source",
        "page_number": 39,
        "excerpt": "Chunking: Breaking text into small pieces, making indexing more efficient.",
    }

    assert not is_educationally_useful(
        prompt="How does chunking improve text indexing?",
        focus="Chunking and indexing",
        options=[
            {"id": "a", "text": "It breaks text into smaller pieces for indexing."},
            {"id": "b", "text": "It combines all text into a single sequence."},
            {"id": "c", "text": "It splits text into pieces without improving indexing."},
            {"id": "d", "text": "It removes unnecessary pages to reduce processing overhead."},
        ],
        correct_option_id="a",
        explanation=(
            "The source says chunking breaks text into small pieces, making indexing more efficient."
        ),
        concept_name="Chunking",
        concept_definition="Breaking text into small pieces makes indexing more efficient.",
        source_refs=[source],
        allowed_refs=[source],
    )


def test_question_bank_rejects_repeated_question_prompts():
    provider = FixtureGenerator()
    generator = QuestionBankGenerator(provider, "fixture-model")
    existing_prompts = {
        f"How does photosynthesis change light energy, item {index}?"
        for index in range(1, 6)
    }

    with pytest.raises(QuestionBatchError, match="repeated questions"):
        generator.generate_batch(
            "Photosynthesis",
            SOURCE_QUOTE,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
            [2] * 5,
            {prompt.casefold() for prompt in existing_prompts},
        )


class ShortQuoteGenerator:
    async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
        return {
            "questions": [
                {
                    "prompt": "How does light help plants use energy?",
                    "focus": "light and plant energy",
                    "options": [
                        {"id": "a", "text": "It helps plants use energy."},
                        {"id": "b", "text": "It makes plants receive animal energy."},
                        {"id": "c", "text": "It makes darkness create chemical energy."},
                        {"id": "d", "text": "It replaces water with stored light."},
                    ],
                    "correct_option_id": "a",
                    "explanation": "Because light helps plants use energy, it supports that use.",
                    "source_evidence_id": 0,
                }
            ]
        }


def test_question_bank_accepts_a_short_complete_source_sentence():
    generator = QuestionBankGenerator(ShortQuoteGenerator(), "fixture-model")

    questions = generator.generate_batch(
        "Plant growth",
        "Light helps plants use energy.",
        [{"chunk_id": "short-source", "page_number": 1, "excerpt": "Light helps plants use energy."}],
        [1],
        set(),
    )

    assert len(questions) == 1
    assert questions[0].source_refs[0]["excerpt"] == "Light helps plants use energy."


def test_question_bank_retries_a_truncated_quote_and_accepts_a_complete_replacement():
    class RetryGenerator(FixtureGenerator):
        def __init__(self) -> None:
            super().__init__()

        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            attempt = len(self.prompts)
            payload = await super().generate_json(prompt, max_output_tokens)
            for item in payload["questions"]:
                item["source_evidence_id"] = 99 if attempt == 0 else 0
            return payload

    provider = RetryGenerator()
    generator = QuestionBankGenerator(provider, "fixture-model")
    source = f"{SOURCE_QUOTE}\nChlorophyll captur"

    questions = generator.generate_batch(
        "Photosynthesis",
        source,
        [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": source}],
        [1],
        set(),
    )

    assert len(questions) == 1
    assert len(provider.prompts) == 2
    assert questions[0].source_refs[0]["excerpt"] == SOURCE_QUOTE


def test_quality_retry_uses_the_rejection_reason_to_repair_distractors():
    class RetryQualityGenerator(FixtureGenerator):
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            payload = await super().generate_json(prompt, max_output_tokens)
            if len(self.prompts) == 1:
                for item in payload["questions"]:
                    item["options"][3]["text"] = (
                        "By removing unnecessary pages to decrease processing overhead."
                    )
            return payload

    provider = RetryQualityGenerator()
    questions = QuestionBankGenerator(provider, "fixture-model").generate_batch(
        "Photosynthesis",
        SOURCE_QUOTE,
        [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
        [1],
        set(),
    )

    assert len(questions) == 1
    assert len(provider.prompts) == 2
    assert "Keep every distractor distinct, plausible, and related to the concept" in provider.prompts[1]


def test_question_batch_error_reports_safe_quality_rejection_categories():
    class RejectedDistractorGenerator(FixtureGenerator):
        async def generate_json(self, prompt: str, max_output_tokens: int = 2000) -> dict:
            payload = await super().generate_json(prompt, max_output_tokens)
            for item in payload["questions"]:
                item["options"][3]["text"] = (
                    "By removing unnecessary pages to decrease processing overhead."
                )
            return payload

    provider = RejectedDistractorGenerator()
    with pytest.raises(QuestionBatchError) as error:
        QuestionBankGenerator(provider, "fixture-model").generate_batch(
            "Photosynthesis",
            SOURCE_QUOTE,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": SOURCE_QUOTE}],
            [1],
            set(),
        )

    assert "option relevance" in str(error.value)
    assert "removing unnecessary pages" not in str(error.value)
    assert len(provider.prompts) == 2


def test_question_bank_retries_unverifiable_source_evidence_ids():
    provider = FixtureGenerator(99)
    generator = QuestionBankGenerator(provider, "fixture-model")
    source = f"{SOURCE_QUOTE}\nChlorophyll captur"

    with pytest.raises(QuestionBatchError, match="concept-relevant"):
        generator.generate_batch(
            "Photosynthesis",
            source,
            [{"chunk_id": "source-chunk", "page_number": 1, "excerpt": source}],
            [1],
            set(),
        )

    assert len(provider.prompts) == 2


def test_previous_insufficient_source_cache_is_ignored_after_evidence_policy_update(
    db_session,
    test_settings,
):
    user, _document, concept = _create_grounded_concept(
        db_session,
        "updated-evidence-cache@example.com",
    )
    refs = LearningService(db_session)._question_source_refs(concept)
    source_fingerprint = LearningService._question_source_fingerprint(refs)
    concept.learning_elements = {
        "question_bank_generation": {
            "source_fingerprint": source_fingerprint,
            "generator_version": "source-grounded-mcq-v5",
            "status": "insufficient_source",
            "message": "Cached by the previous evidence policy.",
        }
    }
    db_session.commit()

    provider = FixtureGenerator()
    service = LearningService(
        db_session,
        QuestionBankGenerator(provider, "fixture-model"),
        test_settings,
    )
    generated = service.generate_practice(
        user.id,
        concept.id,
        1,
        None,
        ["mcq"],
        bank_target=1,
    )

    assert len(generated) == 1
    assert provider.prompts


def test_source_cleaning_removes_explicit_presentation_production_instructions_only():
    cleaned = clean_question_source_text(
        "Revision Notes: chunking splits text into pieces.\n"
        "Remove the speaker notes before exporting the PDF.\n"
        "Chunking improves indexing."
    )

    assert "Revision Notes: chunking splits text into pieces." in cleaned
    assert "Chunking improves indexing." in cleaned
    assert "Remove the speaker notes" not in cleaned


def test_quality_filter_rejects_trivia_and_accepts_conceptual_reasoning():
    source = {
        "chunk_id": "source-chunk",
        "page_number": 1,
        "excerpt": SOURCE_QUOTE,
    }
    options = [
        {"id": "a", "text": "It converts light energy into chemical energy."},
        {"id": "b", "text": "It converts chemical energy into light energy."},
        {"id": "c", "text": "It converts plant material into animal energy."},
        {"id": "d", "text": "It converts water directly into light energy."},
    ]
    shared = {
        "focus": "photosynthesis energy conversion",
        "options": options,
        "correct_option_id": "a",
        "explanation": (
            "Because the process changes light energy into chemical energy, "
            "it performs the conversion described in the source."
        ),
        "concept_name": "Photosynthesis",
        "concept_definition": "Photosynthesis converts light energy into chemical energy in plants.",
        "source_refs": [source],
        "allowed_refs": [source],
    }

    assert is_educationally_useful(
        prompt="How does photosynthesis change light energy?",
        **shared,
    )
    assert not is_educationally_useful(
        prompt="Who is Karl Seguin?",
        **shared,
    )
    assert not is_educationally_useful(
        prompt="What should be removed from the PDF?",
        **shared,
    )


def test_question_source_retrieval_excludes_unrelated_pages_from_a_wide_chunk(db_session):
    user = User(email="source-filter@example.com", password_hash="test-hash")
    db_session.add(user)
    db_session.flush()
    document = Document(
        user_id=user.id,
        title="RAG course",
        original_filename="rag.pdf",
        size_bytes=100,
        sha256_hash="c" * 64,
        storage_backend="local",
        storage_key="rag-course.pdf",
        status=DocumentStatus.COMPLETED,
        page_count=7,
        extracted_page_count=7,
        semantic_status="COMPLETED",
    )
    db_session.add(document)
    db_session.flush()
    subject = Subject(document_id=document.id, name="RAG", normalized_name="rag")
    db_session.add(subject)
    db_session.flush()
    chapter = Chapter(subject_id=subject.id, title="Data", order_index=0)
    db_session.add(chapter)
    db_session.flush()
    topic = Topic(chapter_id=chapter.id, title="Learning Objectives", order_index=0)
    db_session.add(topic)
    db_session.flush()
    concept = Concept(
        document_id=document.id,
        topic_id=topic.id,
        name="Chunking",
        normalized_name="chunking",
        definition="Breaking text into small pieces, making indexing more efficient.",
    )
    db_session.add(concept)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        text="Wide chunk for pages 38 through 44.",
        char_count=40,
        source_pages=[38, 39, 40, 41, 42, 43, 44],
    )
    db_session.add(chunk)
    db_session.flush()
    db_session.add(
        SourceReference(
            document_id=document.id,
            chunk_id=chunk.id,
            topic_id=topic.id,
            concept_id=concept.id,
            page_number=39,
            excerpt="Chunking: Breaking text into small pieces, making indexing more efficient",
        )
    )
    page_texts = {
        38: "About the author. Karl Seguin is a technical writer.",
        39: "Prepare the Data\n\nChunking:\nBreaking text into small\npieces, making indexing\nmore efficient",
        40: "Common Methods\n\nof Chunking:\n\n●Sentence\n\n●Paragraph\n\n●Page\n\n●Section\n\n●Semantically",
        41: "from langchain.text_splitter import RecursiveCharacterTextSplitter",
        42: "text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)\nsplit_docs = text_splitter.split_documents(cleaned_pages)",
        43: "text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=150)\nsplit_docs = text_splitter.split_documents(cleaned_pages)",
        44: "A database can have zero or more collections.",
    }
    db_session.add_all(
        DocumentPage(
            document_id=document.id,
            page_number=page_number,
            raw_text=text,
            char_count=len(text),
            extraction_method=ExtractionMethod.PYMUPDF,
            page_metadata={},
        )
        for page_number, text in page_texts.items()
    )
    db_session.commit()

    refs = LearningService(db_session)._question_source_refs(concept)

    assert [ref["page_number"] for ref in refs] == [39, 40, 41, 42]
    assert source_question_capacity(refs) == 2
    evidence = _educational_evidence_records(refs)
    assert len(evidence) == 2
    assert [record["reference"]["page_number"] for record in evidence] == [39, 42]
    assert all(
        " ".join(record["evidence"].split())
        in " ".join(record["reference"]["excerpt"].split())
        for record in evidence
    )
    assert all(ref["chunk_id"] == str(chunk.id) for ref in refs)
    assert all("Karl Seguin" not in ref["excerpt"] for ref in refs)
    assert all("collections" not in ref["excerpt"] for ref in refs)


def test_insufficient_source_result_is_cached_for_the_same_concept(db_session):
    user = User(email="question-bank@example.com", password_hash="test-hash")
    db_session.add(user)
    db_session.flush()
    document = Document(
        user_id=user.id,
        title="Truncated source",
        original_filename="truncated-source.pdf",
        size_bytes=32,
        sha256_hash="b" * 64,
        storage_backend="local",
        storage_key="truncated-source.pdf",
        status=DocumentStatus.COMPLETED,
        page_count=1,
        extracted_page_count=1,
        semantic_status="COMPLETED",
    )
    db_session.add(document)
    db_session.flush()
    subject = Subject(document_id=document.id, name="Science", normalized_name="science")
    db_session.add(subject)
    db_session.flush()
    chapter = Chapter(subject_id=subject.id, title="Plants", order_index=0)
    db_session.add(chapter)
    db_session.flush()
    topic = Topic(chapter_id=chapter.id, title="Photosynthesis", order_index=0)
    db_session.add(topic)
    db_session.flush()
    concept = Concept(
        document_id=document.id,
        topic_id=topic.id,
        name="Photosynthesis",
        normalized_name="photosynthesis",
        definition="A source excerpt is incomplete.",
    )
    db_session.add(concept)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        text="Chlorophyll captur",
        char_count=18,
        source_pages=[1],
    )
    db_session.add(chunk)
    db_session.flush()
    db_session.add(
        SourceReference(
            document_id=document.id,
            chunk_id=chunk.id,
            topic_id=topic.id,
            concept_id=concept.id,
            page_number=1,
            excerpt="Chlorophyll captur",
        )
    )
    db_session.commit()

    refs = LearningService(db_session)._question_source_refs(concept)
    old_fingerprint = LearningService._question_source_fingerprint(refs)
    concept.learning_elements = {
        "question_bank_generation": {
            "source_fingerprint": old_fingerprint,
            "status": "insufficient_source",
            "message": "Cached by the previous validator.",
        }
    }
    db_session.commit()

    provider = FixtureGenerator()
    service = LearningService(db_session, QuestionBankGenerator(provider, "fixture-model"))
    first_request = service.generate_practice(user.id, concept.id, 20, None, ["mcq"])
    status = service.question_bank_status(user.id, concept.id)
    second_request = service.generate_practice(user.id, concept.id, 20, None, ["mcq"])

    assert first_request == []
    assert second_request == []
    assert len(provider.prompts) == 0
    assert status["total_questions"] == 0
    assert status["target_count"] == 0
    assert status["status"] == "insufficient"
    assert status["source_insufficient"] is True
    assert "no complete, question-supporting evidence" in status["message"]
