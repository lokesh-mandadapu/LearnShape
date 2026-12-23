from uuid import UUID

from sqlalchemy import select

from app.models.content import Question, QuestionAttempt, QuestionType
from app.models.document import Document, DocumentChunk, DocumentStatus
from app.models.game import GameAttempt, GameSession, GameType
from app.models.knowledge import Chapter, Concept, SourceReference, Subject, Topic
from app.models.learner import LearnerMastery
from app.models.user import User


def test_game_modes_persist_attempts_and_complete_with_mastery(client, db_session):
    registration = client.post(
        "/api/v1/auth/register",
        json={
            "email": "arcade@example.com",
            "password": "ArcadePass123!",
            "display_name": "Arcade Learner",
        },
    )
    assert registration.status_code == 201
    headers = {"Authorization": f"Bearer {registration.json()['access_token']}"}
    user = db_session.scalar(select(User).where(User.email == "arcade@example.com"))
    assert user is not None

    document = Document(
        user_id=user.id,
        title="Learning Source",
        original_filename="learning-source.pdf",
        size_bytes=100,
        sha256_hash="a" * 64,
        storage_backend="local",
        storage_key="learning-source.pdf",
        status=DocumentStatus.COMPLETED,
        page_count=1,
        extracted_page_count=1,
        semantic_status="COMPLETED",
    )
    db_session.add(document)
    db_session.flush()
    subject = Subject(
        document_id=document.id,
        name="Science",
        normalized_name="science",
    )
    db_session.add(subject)
    db_session.flush()
    chapter = Chapter(subject_id=subject.id, title="Energy", order_index=0)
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
        definition="Plants convert light energy into chemical energy.",
    )
    db_session.add(concept)
    db_session.flush()
    source_sentences = [
        "Photosynthesis converts light energy into chemical energy in plants.",
        "Chlorophyll in leaves captures light energy for photosynthesis.",
        "Plants use carbon dioxide and water to produce glucose during photosynthesis.",
        "Glucose stores chemical energy that plants can use.",
        "Oxygen is released as a by-product of photosynthesis.",
        "In plants, stomata allow gases to move into and out of leaves during photosynthesis.",
        "Photosynthesis uses captured light to produce glucose and release oxygen.",
    ]
    source_text = " ".join(source_sentences)
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        text=source_text,
        char_count=len(source_text),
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
            excerpt=source_text,
        )
    )
    question_rows = [
        (
            "How does photosynthesis change captured light energy?",
            "photosynthesis energy conversion",
            "It changes light energy into chemical energy.",
            "It changes chemical energy into light energy.",
            "It changes water directly into light energy.",
            "It changes plant matter into animal energy.",
            "Because photosynthesis converts light energy into chemical energy, it changes the form of energy captured by plants.",
        ),
        (
            "What role does chlorophyll play during photosynthesis?",
            "chlorophyll light capture",
            "It captures light energy in leaves.",
            "It stores light energy in leaves instead of capturing it.",
            "It reflects light energy away from the leaves.",
            "It uses captured light to release chemical energy in leaves.",
            "Because chlorophyll captures light energy in leaves, it supplies the light input named in the source.",
        ),
        (
            "How do carbon dioxide and water contribute to glucose production?",
            "photosynthesis input materials",
            "Plants use both to produce glucose.",
            "Plants use carbon dioxide to release light energy instead of producing glucose.",
            "Plants use water and carbon dioxide to store oxygen rather than produce glucose.",
            "Plants release carbon dioxide and water after producing glucose.",
            "Because the source says plants use carbon dioxide and water to produce glucose, both are inputs to that process.",
        ),
        (
            "Why is glucose useful to a plant after it is produced?",
            "glucose chemical energy",
            "It stores chemical energy the plant can use.",
            "Glucose captures light energy in leaves instead of storing chemical energy.",
            "Glucose stores light energy rather than chemical energy.",
            "Glucose releases chemical energy but is not used by plants.",
            "Because glucose stores chemical energy, a plant can use the energy held in that product.",
        ),
        (
            "What happens to oxygen during photosynthesis?",
            "photosynthesis oxygen byproduct",
            "Oxygen is released as a by-product.",
            "Oxygen becomes the plant's stored glucose.",
            "Oxygen captures light in chlorophyll.",
            "Oxygen prevents water from entering leaves.",
            "Because the source identifies oxygen as a by-product, it is released during the process.",
        ),
        (
            "How do stomata support gas movement in leaves during photosynthesis?",
            "photosynthesis stomata gas exchange",
            "They allow gases to move into and out of leaves.",
            "They stop gases from moving into leaves during photosynthesis.",
            "They let oxygen move out of leaves but keep other gases inside.",
            "They store gases in leaves rather than letting them move in or out.",
            "Because stomata allow gases to move in both directions, they provide a route for leaf gas exchange.",
        ),
        (
            "How are captured light, glucose, and oxygen connected in photosynthesis?",
            "photosynthesis products",
            "Captured light supports glucose production and oxygen release.",
            "Glucose captures light and prevents oxygen release.",
            "Oxygen stores light energy instead of glucose.",
            "Captured light is released as carbon dioxide.",
            "Because photosynthesis uses captured light to produce glucose and release oxygen, the three are linked in the process.",
        ),
    ]
    for question_index, row in enumerate(question_rows):
        prompt, focus, correct, wrong_one, wrong_two, wrong_three, explanation = row
        citation = source_sentences[question_index]
        db_session.add(
            Question(
                user_id=user.id,
                concept_id=concept.id,
                question_type=QuestionType.MCQ,
                prompt=prompt,
                options=[
                    {"id": "a", "text": correct},
                    {"id": "b", "text": wrong_one},
                    {"id": "c", "text": wrong_two},
                    {"id": "d", "text": wrong_three},
                ],
                correct_answer={"selected_option_id": "a"},
                explanation=explanation,
                hints=["Use the source excerpt."],
                difficulty=question_index // 4 + 1,
                source_refs=[{
                    "chunk_id": str(chunk.id),
                    "page_number": 1,
                    "excerpt": citation,
                }],
                q_metadata={
                    "prompt_version": "test-fixture",
                    "grounded": True,
                    "focus": focus,
                },
            )
        )
    ineligible_question = Question(
        user_id=user.id,
        concept_id=concept.id,
        question_type=QuestionType.MCQ,
        prompt="How many moons orbit Saturn?",
        options=[
            {"id": "a", "text": "No moons orbit Saturn."},
            {"id": "b", "text": "One moon orbits Saturn."},
            {"id": "c", "text": "Two moons orbit Saturn."},
            {"id": "d", "text": "Three moons orbit Saturn."},
        ],
        correct_answer={"selected_option_id": "a"},
        explanation="This is unrelated to the selected source.",
        source_refs=[{
            "chunk_id": str(chunk.id),
            "page_number": 1,
            "excerpt": source_sentences[0],
        }],
        q_metadata={"prompt_version": "test-fixture", "focus": "Saturn moons"},
        fingerprint="ineligible-game-question",
    )
    db_session.add(ineligible_question)
    ungrounded_concept = Concept(
        document_id=document.id,
        topic_id=topic.id,
        name="Cellular Respiration",
        normalized_name="cellular respiration",
        definition="Cells release energy from nutrients.",
    )
    db_session.add(ungrounded_concept)
    db_session.flush()
    db_session.add(
        SourceReference(
            document_id=document.id,
            chunk_id=chunk.id,
            topic_id=topic.id,
            concept_id=ungrounded_concept.id,
            page_number=1,
            excerpt=source_sentences[0],
        )
    )
    db_session.commit()

    learning_session = client.post(
        "/api/v1/learning/sessions",
        headers=headers,
        json={"concept_id": str(concept.id), "intention": "LEARN_IT"},
    )
    assert learning_session.status_code == 200
    assert learning_session.json()["document_id"] == str(document.id)

    ungrounded_session = client.post(
        "/api/v1/games/sessions",
        headers=headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(ungrounded_concept.id),
            "game_type": GameType.QUIZ_CHALLENGE.value,
        },
    )
    assert ungrounded_session.status_code == 422
    assert "eligible source-grounded questions" in ungrounded_session.json()["detail"]
    document_only_game = client.post(
        "/api/v1/games/sessions",
        headers=headers,
        json={"document_id": str(document.id), "game_type": GameType.QUIZ_CHALLENGE.value},
    )
    assert document_only_game.status_code == 422
    legacy_document_only_game = client.post(
        "/api/v1/games/quiz/session",
        headers=headers,
        json={"document_id": str(document.id), "game_type": GameType.QUIZ_CHALLENGE.value},
    )
    assert legacy_document_only_game.status_code == 422

    practice = client.post(
        f"/api/v1/learning/concepts/{concept.id}/practice",
        headers=headers,
        json={"count": 20, "question_types": ["mcq"]},
    )
    assert practice.status_code == 200
    bank = practice.json()
    assert len(bank) == 7
    assert len({row["prompt"] for row in bank}) == 7
    assert all(row["question_type"] == "mcq" and row["source_refs"] for row in bank)
    assert all(len(row["options"]) == 4 for row in bank)
    legacy_session = client.post(
        "/api/v1/games/quiz/session",
        headers=headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(concept.id),
            "game_type": GameType.QUIZ_CHALLENGE.value,
        },
    )
    assert legacy_session.status_code == 200
    assert legacy_session.json()["question_count"] == 5
    assert legacy_session.json()["document_id"] == str(document.id)
    closed_legacy_session = client.post(
        f"/api/v1/games/{legacy_session.json()['id']}/complete",
        headers=headers,
        json={"won": False},
    )
    assert closed_legacy_session.status_code == 200
    question = bank[0]
    question_record = db_session.get(Question, UUID(question["id"]))
    assert question_record is not None
    answer = question_record.correct_answer["selected_option_id"]

    for game_type in (
        GameType.QUIZ_CHALLENGE,
        GameType.CAR_RACER,
        GameType.ESCAPE_ROOM,
        GameType.BOSS_BATTLE,
    ):
        created = client.post(
            "/api/v1/games/sessions",
            headers=headers,
            json={
                "document_id": str(document.id),
                "concept_id": str(concept.id),
                "game_type": game_type.value,
                "difficulty": 1,
            },
        )
        assert created.status_code == 200
        assert created.json()["question_count"] == 5
        assert created.json()["document_id"] == str(document.id)
        assert created.json()["concept_id"] == str(concept.id)
        game_id = created.json()["id"]
        assert created.json()["game_type"] == game_type.value

        if game_type == GameType.QUIZ_CHALLENGE:
            rejected_question = client.post(
                "/api/v1/games/quiz/attempt",
                headers=headers,
                json={
                    "game_session_id": game_id,
                    "question_id": str(ineligible_question.id),
                    "answer": "a",
                    "round_number": 1,
                },
            )
            assert rejected_question.status_code == 422

        if game_type == GameType.QUIZ_CHALLENGE:
            active_games = client.get("/api/v1/games/sessions", headers=headers)
            assert active_games.status_code == 200
            assert len(active_games.json()) == 1
            assert active_games.json()[0]["id"] == game_id
            out_of_order = client.post(
                "/api/v1/games/quiz/attempt",
                headers=headers,
                json={
                    "game_session_id": game_id,
                    "question_id": str(question["id"]),
                    "answer": answer,
                    "round_number": 2,
                },
            )
            assert out_of_order.status_code == 409

        attempt = client.post(
            "/api/v1/games/quiz/attempt",
            headers=headers,
            json={
                "game_session_id": game_id,
                "question_id": str(question["id"]),
                "answer": answer,
                "round_number": 1,
                "game_state": {
                    "player_x": 123,
                    "player_y": 80,
                    "distance": 900,
                    "room_index": 99,
                    "boss_health": 0,
                    "lives": 10,
                    "combo": 99,
                    "checkpoint_ready": True,
                    "score": 999999,
                    "unexpected": "ignored",
                },
            },
        )
        assert attempt.status_code == 200
        assert attempt.json()["is_correct"] is True
        assert "matches the source definition" in attempt.json()["feedback"]["explanation"]
        expected_attempt_count = 1
        if game_type == GameType.QUIZ_CHALLENGE:
            second_question = practice.json()[1]
            second_question_record = db_session.get(Question, UUID(second_question["id"]))
            assert second_question_record is not None
            incorrect = client.post(
                "/api/v1/games/quiz/attempt",
                headers=headers,
                json={
                    "game_session_id": game_id,
                    "question_id": str(second_question["id"]),
                    "answer": second_question_record.options[1]["id"],
                    "round_number": 2,
                },
            )
            assert incorrect.status_code == 200
            assert incorrect.json()["is_correct"] is False
            assert "The correct answer is" in incorrect.json()["feedback"]["explanation"]
            expected_attempt_count = 2
        state = client.get(f"/api/v1/games/sessions/{game_id}", headers=headers)
        assert state.status_code == 200
        assert len(state.json()["attempts"]) == expected_attempt_count
        if game_type == GameType.QUIZ_CHALLENGE:
            assert state.json()["game_state"]["player_x"] == 123
            assert state.json()["game_state"]["distance"] == 900
            assert state.json()["game_state"]["combo"] == 0
            assert "score" not in state.json()["game_state"]
        elif game_type == GameType.CAR_RACER:
            assert state.json()["game_state"]["distance"] == 1160
        elif game_type == GameType.ESCAPE_ROOM:
            assert state.json()["game_state"]["room_index"] == 1
        elif game_type == GameType.BOSS_BATTLE:
            assert state.json()["game_state"]["boss_health"] == 80

        completed = client.post(
            f"/api/v1/games/{game_id}/complete",
            headers=headers,
            json={"won": True},
        )
        assert completed.status_code == 200
        assert completed.json()["status"] == "COMPLETED"

        persisted = db_session.get(GameSession, UUID(game_id))
        assert persisted is not None
        assert persisted.document_id == document.id
        assert persisted.status.value == "COMPLETED"
        assert persisted.summary["won"] is False
        assert len(persisted.attempts) == expected_attempt_count

    assert db_session.scalar(select(GameAttempt.id)) is not None
    assert db_session.scalar(select(QuestionAttempt.id)) is not None
    bank_status = client.get(
        f"/api/v1/learning/concepts/{concept.id}/question-bank",
        headers=headers,
    )
    assert bank_status.status_code == 200
    assert bank_status.json()["total_questions"] == 7
    assert bank_status.json()["unseen_questions"] == 5
    assert bank_status.json()["target_count"] == 7
    mastery = db_session.scalar(select(LearnerMastery).where(LearnerMastery.concept_id == concept.id))
    assert mastery is not None
    assert mastery.total_attempts == 5
    assert mastery.correct_attempts == 4

    progression_params = {
        "document_id": str(document.id),
        "concept_id": str(concept.id),
        "game_type": GameType.QUIZ_CHALLENGE.value,
    }
    progression = client.get("/api/v1/games/progression", headers=headers, params=progression_params)
    assert progression.status_code == 200
    assert progression.json()["unlocked_level"] == 1
    locked = client.post(
        "/api/v1/games/sessions",
        headers=headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(concept.id),
            "game_type": GameType.QUIZ_CHALLENGE.value,
            "difficulty": 2,
        },
    )
    assert locked.status_code == 422

    fresh_practice_response = client.post(
        f"/api/v1/learning/concepts/{concept.id}/practice",
        headers=headers,
        json={"count": 20, "question_types": ["mcq"]},
    )
    assert fresh_practice_response.status_code == 200
    fresh_practice = fresh_practice_response.json()
    progression_game = client.post(
        "/api/v1/games/sessions",
        headers=headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(concept.id),
            "game_type": GameType.QUIZ_CHALLENGE.value,
            "difficulty": 1,
        },
    )
    assert progression_game.status_code == 200
    progression_game_id = progression_game.json()["id"]
    for round_number, bank_question in enumerate(fresh_practice[:5], start=1):
        question_row = db_session.get(Question, UUID(bank_question["id"]))
        assert question_row is not None
        response = client.post(
            "/api/v1/games/quiz/attempt",
            headers=headers,
            json={
                "game_session_id": progression_game_id,
                "question_id": bank_question["id"],
                "answer": question_row.correct_answer["selected_option_id"],
                "round_number": round_number,
            },
        )
        assert response.status_code == 200
        assert response.json()["is_correct"] is True
    completed_progression_game = client.post(
        f"/api/v1/games/{progression_game_id}/complete",
        headers=headers,
        json={"won": True},
    )
    assert completed_progression_game.status_code == 200
    assert completed_progression_game.json()["summary"]["won"] is True
    unlocked = client.get("/api/v1/games/progression", headers=headers, params=progression_params)
    assert unlocked.status_code == 200
    assert unlocked.json()["unlocked_level"] == 2
    next_level = client.post(
        "/api/v1/games/sessions",
        headers=headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(concept.id),
            "game_type": GameType.QUIZ_CHALLENGE.value,
            "difficulty": 2,
        },
    )
    assert next_level.status_code == 422
    assert "No unseen eligible source-grounded questions" in next_level.json()["detail"]

    other_user = client.post(
        "/api/v1/auth/register",
        json={
            "email": "other-arcade@example.com",
            "password": "OtherPass123!",
            "display_name": "Other Learner",
        },
    )
    assert other_user.status_code == 201
    other_headers = {"Authorization": f"Bearer {other_user.json()['access_token']}"}
    denied = client.post(
        "/api/v1/games/sessions",
        headers=other_headers,
        json={
            "document_id": str(document.id),
            "concept_id": str(concept.id),
            "game_type": GameType.BOSS_BATTLE.value,
        },
    )
    assert denied.status_code == 404
    denied_progression = client.get(
        "/api/v1/games/progression",
        headers=other_headers,
        params=progression_params,
    )
    assert denied_progression.status_code == 404
    denied_question_bank = client.get(
        f"/api/v1/learning/concepts/{concept.id}/question-bank",
        headers=other_headers,
    )
    assert denied_question_bank.status_code == 404
