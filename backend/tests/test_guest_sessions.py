from datetime import timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import UploadFile
import pytest
from app.core.config import Settings
from app.core.exceptions import RateLimitError
from app.db.base import utcnow
from app.models.document import Document, DocumentStatus
from app.models.user import User
from app.services.document_service import DocumentService
from app.services.guest_service import cleanup_expired_guest_data, consume_guest_ai_request
from app.storage.local import LocalDiskStorage


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _guest(client) -> dict:
    response = client.post("/api/v1/auth/guest")
    assert response.status_code == 201
    return response.json()


def _document(user_id: UUID, storage_key: str, *, expires_at=None) -> Document:
    return Document(
        user_id=user_id,
        title="Temporary notes",
        original_filename="notes.pdf",
        size_bytes=100,
        sha256_hash=uuid4().hex + uuid4().hex,
        storage_backend="local",
        storage_key=storage_key,
        status=DocumentStatus.UPLOADED,
        expires_at=expires_at,
    )


def test_guest_session_creation_and_refresh_are_authenticated(client):
    created = _guest(client)
    user = created["user"]
    assert user["is_guest"] is True
    assert user["profile"]["display_name"] == "Guest Learner"
    assert client.get(
        "/api/v1/users/me",
        headers=_auth_header(created["access_token"]),
    ).status_code == 200

    refreshed = client.post(
        "/api/v1/auth/guest/refresh",
        headers=_auth_header(created["access_token"]),
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"] != created["access_token"]
    assert refreshed.json()["user"]["id"] == user["id"]
    assert client.get(
        "/api/v1/users/me",
        headers=_auth_header(created["access_token"]),
    ).status_code == 401


def test_guest_sessions_are_isolated_from_each_other(client, db_session):
    first = _guest(client)
    second = _guest(client)
    first_user_id = UUID(first["user"]["id"])
    document = _document(first_user_id, "private-guest-document.pdf")
    db_session.add(document)
    db_session.commit()

    own_document = client.get(
        f"/api/v1/documents/{document.id}",
        headers=_auth_header(first["access_token"]),
    )
    other_document = client.get(
        f"/api/v1/documents/{document.id}",
        headers=_auth_header(second["access_token"]),
    )
    assert own_document.status_code == 200
    assert other_document.status_code == 404


def test_expired_guest_session_cannot_access_protected_data(client, db_session):
    created = _guest(client)
    user = db_session.get(User, UUID(created["user"]["id"]))
    assert user is not None
    user.guest_last_activity_at = utcnow() - timedelta(hours=25)
    db_session.commit()

    response = client.get(
        "/api/v1/users/me",
        headers=_auth_header(created["access_token"]),
    )
    assert response.status_code == 401


def test_guest_creation_rate_limit_is_per_client_ip(client, test_settings: Settings):
    test_settings.guest_sessions_per_ip_per_hour = 1
    assert client.post("/api/v1/auth/guest").status_code == 201
    limited = client.post("/api/v1/auth/guest")
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "RATE_LIMITED"


def test_production_settings_normalize_render_postgresql_url():
    settings = Settings(
        app_env="production",
        database_url="postgresql://user:password@db.example.net:5432/learnshape",
        jwt_secret_key="random-production-secret-value-0123456789",
        cors_origins="https://learnshape.vercel.app",
        storage_backend="local",
        max_upload_size_mb=15,
        ai_provider="gemini",
        ai_api_key="test-gemini-key",
        ai_model="test-model",
    )
    settings.validate_production_safety()
    assert settings.database_url.startswith("postgresql+psycopg://")


def test_production_settings_reject_placeholder_gemini_key():
    settings = Settings(
        app_env="production",
        database_url="postgresql://user:password@db.example.net:5432/learnshape",
        jwt_secret_key="random-production-secret-value-0123456789",
        cors_origins="https://learnshape.vercel.app",
        storage_backend="local",
        max_upload_size_mb=15,
        ai_provider="gemini",
        ai_api_key="YOUR_GEMINI_API_KEY",
        ai_model="test-model",
    )
    with pytest.raises(ValueError, match="AI_PROVIDER=gemini"):
        settings.validate_production_safety()


def test_health_endpoints_remain_available(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    with patch("app.api.v1.health.check_database_connection"):
        readiness = client.get("/health/ready")
    assert readiness.status_code == 200
    assert readiness.json()["status"] == "ready"


def test_guest_upload_is_capped_at_15_mb(client, test_settings: Settings):
    test_settings.max_upload_size_mb = 20
    guest = _guest(client)
    oversized_pdf = b"%PDF-" + b"x" * (15 * 1024 * 1024)

    response = client.post(
        "/api/v1/documents",
        headers=_auth_header(guest["access_token"]),
        files={"file": ("large.pdf", oversized_pdf, "application/pdf")},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_guest_upload_limit_and_ai_quota_are_enforced(client, db_session, test_settings: Settings):
    created = _guest(client)
    user_id = UUID(created["user"]["id"])
    db_session.add_all(
        [
            _document(user_id, "active-one.pdf"),
            _document(user_id, "active-two.pdf"),
        ]
    )
    db_session.commit()
    storage = LocalDiskStorage(Path(test_settings.storage_local_dir))
    service = DocumentService(db_session, test_settings, storage)

    with pytest.raises(RateLimitError, match="active uploads"):
        await service.upload_document(
            user_id=user_id,
            file=UploadFile(filename="third.pdf", file=BytesIO(b"")),
        )

    test_settings.guest_ai_requests_per_hour = 1
    consume_guest_ai_request(db_session, user_id, test_settings)
    with pytest.raises(RateLimitError, match="Gemini request limit"):
        consume_guest_ai_request(db_session, user_id, test_settings)


def test_cleanup_removes_only_expired_guest_data(client, db_session, test_settings: Settings):
    guest = _guest(client)
    guest_user = db_session.get(User, UUID(guest["user"]["id"]))
    assert guest_user is not None
    guest_user.guest_last_activity_at = utcnow() - timedelta(hours=25)

    registered_user = User(
        email="retained-student@example.com",
        password_hash="unused-test-password-hash",
    )
    db_session.add(registered_user)
    db_session.flush()

    old_document = _document(
        guest_user.id,
        "expired-guest.pdf",
        expires_at=utcnow() - timedelta(hours=1),
    )
    retained_document = _document(registered_user.id, "registered-student.pdf")
    db_session.add_all([old_document, retained_document])
    db_session.commit()

    storage = LocalDiskStorage(Path(test_settings.storage_local_dir))
    storage.save_bytes(old_document.storage_key, b"expired")
    storage.save_bytes(retained_document.storage_key, b"keep")

    result = cleanup_expired_guest_data(db_session, storage, test_settings)

    assert result["deleted_users"] == 1
    assert result["deleted_documents"] == 1
    assert db_session.get(User, guest_user.id) is None
    assert db_session.get(Document, old_document.id) is None
    assert db_session.get(User, registered_user.id) is not None
    assert db_session.get(Document, retained_document.id) is not None
    assert not storage.exists(old_document.storage_key)
    assert storage.exists(retained_document.storage_key)


def test_cleanup_marks_stale_missing_uploads_failed(client, db_session, test_settings: Settings):
    registered_user = User(
        email="missing-source-student@example.com",
        password_hash="unused-test-password-hash",
    )
    db_session.add(registered_user)
    db_session.flush()
    document = _document(registered_user.id, "missing-source.pdf")
    document.status = DocumentStatus.QUEUED
    document.updated_at = utcnow() - timedelta(minutes=20)
    db_session.add(document)
    db_session.commit()

    storage = LocalDiskStorage(Path(test_settings.storage_local_dir))
    result = cleanup_expired_guest_data(db_session, storage, test_settings)

    db_session.refresh(document)
    assert result["marked_missing_documents"] == 1
    assert document.status == DocumentStatus.FAILED
    assert "source PDF is missing" in document.error_message
