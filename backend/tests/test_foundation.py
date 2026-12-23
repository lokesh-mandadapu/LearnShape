import io
from pathlib import Path

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.exceptions import PayloadTooLargeError, ValidationAppError
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.models.document import Document, DocumentStatus
from app.repositories.document_repo import DocumentRepository
from app.repositories.user_repo import UserRepository
from app.storage.local import LocalDiskStorage

EXPECTED_TABLES = {
    "users",
    "user_profiles",
    "revoked_tokens",
    "documents",
    "processing_jobs",
    "document_pages",
    "document_blocks",
    "document_chunks",
    "subjects",
    "chapters",
    "topics",
    "concepts",
    "concept_relationships",
    "source_references",
    "learning_content",
    "questions",
    "learning_sessions",
    "question_attempts",
    "game_sessions",
    "game_attempts",
    "learner_mastery",
    "mastery_history",
    "adaptive_recommendations",
}


def test_all_expected_tables_exist(db_engine):
    tables = set(inspect(db_engine).get_table_names())
    assert EXPECTED_TABLES.issubset(tables)


def test_production_safety_rejects_weak_secret():
    cfg = Settings(
        app_env="production",
        jwt_secret_key="dev-only-insecure-secret",
        debug=False,
    )
    with pytest.raises(ValueError):
        cfg.validate_production_safety()


def test_password_hashing_and_jwt_round_trip(test_settings: Settings):
    pw_hash = hash_password("StrongPassword!123")
    assert pw_hash != "StrongPassword!123"
    assert verify_password("StrongPassword!123", pw_hash)
    assert not verify_password("WrongPassword", pw_hash)

    token, jti, _ = create_access_token("user-uuid-123", settings=test_settings)
    payload = decode_access_token(token, settings=test_settings)
    assert payload["sub"] == "user-uuid-123"
    assert payload["jti"] == jti
    assert payload["type"] == "access"


def test_user_repo_and_document_isolation(db_session):
    user_repo = UserRepository(db_session)
    doc_repo = DocumentRepository(db_session)

    alice = user_repo.create_with_profile(
        email="Alice@Example.com",
        password_hash=hash_password("AlicePass!123"),
        display_name="Alice",
    )
    bob = user_repo.create_with_profile(
        email="bob@example.com",
        password_hash=hash_password("BobPass!123"),
        display_name="Bob",
    )
    assert alice.email == "alice@example.com"
    assert alice.profile is not None and alice.profile.display_name == "Alice"

    doc = Document(
        user_id=alice.id,
        title="Intro PDF",
        original_filename="intro.pdf",
        size_bytes=1234,
        sha256_hash="a" * 64,
        storage_backend="local",
        storage_key="doc-1.pdf",
        status=DocumentStatus.UPLOADED,
    )
    doc_repo.add(doc)
    db_session.commit()

    assert doc_repo.get_for_user(doc.id, alice.id) is not None
    assert doc_repo.get_for_user(doc.id, bob.id) is None

    # Duplicate email must fail unique constraint
    with pytest.raises(IntegrityError):
        user_repo.create_with_profile(
            email="alice@example.com",
            password_hash=hash_password("OtherPass!123"),
            display_name="Duplicate",
        )
    db_session.rollback()


def test_local_storage_safety_and_limits(tmp_path: Path):
    storage = LocalDiskStorage(tmp_path / "uploads")

    with pytest.raises(ValidationAppError):
        storage.save_bytes("../escape.pdf", b"%PDF-1.7")

    size = storage.save_stream("ok.pdf", io.BytesIO(b"%PDF-1.7 test"), max_bytes=1024)
    assert size == len(b"%PDF-1.7 test")
    assert storage.exists("ok.pdf")
    assert storage.read_bytes("ok.pdf") == b"%PDF-1.7 test"

    with pytest.raises(PayloadTooLargeError):
        storage.save_stream("too_big.pdf", io.BytesIO(b"x" * 2048), max_bytes=1024)
    assert not storage.exists("too_big.pdf")

    storage.delete("ok.pdf")
    assert not storage.exists("ok.pdf")


def test_health_and_root_endpoints(client):
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["status"] == "Backend is running"

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert "X-Request-ID" in health.headers
    assert health.headers["X-Content-Type-Options"] == "nosniff"
