from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID

from fastapi import Depends
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deps import get_current_user
from app.core.security import create_access_token, verify_password
from app.db.session import get_db
from app.main import create_app
from app.models.document import Document, DocumentStatus
from app.models.user import User
from app.repositories.document_repo import DocumentRepository
from app.repositories.user_repo import UserRepository
from app.storage.factory import get_storage_backend
from app.storage.local import LocalDiskStorage

VALID_PASSWORD = "StrongPassword!123"
NEW_PASSWORD = "NewStrongPassword@456"


def _register(client: TestClient, email: str = "student@example.com", password: str = VALID_PASSWORD, name: str = "Alex Student"):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": name},
    )


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def test_register_success_normalizes_email_and_hashes_password(client: TestClient, db_session: Session, caplog):
    with caplog.at_level(logging.INFO):
        resp = _register(client, email="  Alice.Smith@Example.COM  ", name="  Alice Smith  ")

    assert resp.status_code == 201
    data = resp.json()
    assert data["token_type"] == "bearer"
    assert data["access_token"]
    assert data["user"]["email"] == "alice.smith@example.com"
    assert data["user"]["profile"]["display_name"] == "Alice Smith"
    assert "password" not in data["user"]
    assert "password_hash" not in data["user"]

    stored = UserRepository(db_session).get_by_email("alice.smith@example.com")
    assert stored is not None
    assert stored.password_hash != VALID_PASSWORD
    assert stored.password_hash.startswith("$argon2id$")
    assert verify_password(VALID_PASSWORD, stored.password_hash)

    # Ensure sensitive data is never logged
    combined_logs = " ".join(record.getMessage() for record in caplog.records)
    assert VALID_PASSWORD not in combined_logs
    assert data["access_token"] not in combined_logs
    assert stored.password_hash not in combined_logs


def test_register_duplicate_email_rejected(client: TestClient):
    first = _register(client, email="dup@example.com")
    assert first.status_code == 201

    second = _register(client, email="  DUP@example.com ")
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CONFLICT"


def test_register_invalid_email_rejected(client: TestClient):
    resp = _register(client, email="not-an-email")
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "weak_password",
    [
        "short1!",
        "alllowercase123!",
        "ALLUPPERCASE123!",
        "NoDigitsHere!",
        "NoSpecialChar123",
    ],
)
def test_register_weak_password_rejected(client: TestClient, weak_password: str):
    resp = _register(client, email="weak@example.com", password=weak_password)
    assert resp.status_code == 422
    assert weak_password not in resp.text


def test_register_rejects_mass_assignment_fields(client: TestClient):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "mass@example.com",
            "password": VALID_PASSWORD,
            "display_name": "Mass Test",
            "is_verified": True,
            "is_active": False,
            "token_version": 99,
        },
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

def test_login_success_and_updates_last_login(client: TestClient, db_session: Session):
    reg = _register(client, email="login@example.com")
    assert reg.status_code == 201

    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "  LOGIN@Example.com ", "password": VALID_PASSWORD},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    assert body["user"]["email"] == "login@example.com"
    assert body["user"]["last_login_at"] is not None
    assert "password_hash" not in body["user"]


def test_login_wrong_password_and_unknown_email_same_generic_error(client: TestClient):
    assert _register(client, email="known@example.com").status_code == 201

    wrong_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "known@example.com", "password": "WrongPassword!999"},
    )
    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "WrongPassword!999"},
    )
    assert wrong_pw.status_code == 401
    assert unknown.status_code == 401
    assert wrong_pw.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_login_inactive_account_rejected(client: TestClient, db_session: Session):
    assert _register(client, email="inactive@example.com").status_code == 201
    user = UserRepository(db_session).get_by_email("inactive@example.com")
    assert user is not None
    user.is_active = False
    db_session.commit()

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@example.com", "password": "WrongPassword!1"},
    )
    assert bad_pw.status_code == 401

    good_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@example.com", "password": VALID_PASSWORD},
    )
    assert good_pw.status_code == 403


# ---------------------------------------------------------------------------
# Token Validation & Auth Middleware
# ---------------------------------------------------------------------------

def test_protected_route_valid_missing_malformed_expired_and_inactive(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
):
    reg = _register(client, email="authcheck@example.com").json()
    token = reg["access_token"]
    user_id = reg["user"]["id"]

    # Valid
    ok = client.get("/api/v1/users/me", headers=_auth_header(token))
    assert ok.status_code == 200
    assert ok.json()["email"] == "authcheck@example.com"

    # Missing
    assert client.get("/api/v1/users/me").status_code == 401

    # Malformed scheme / garbage token
    assert client.get("/api/v1/users/me", headers={"Authorization": "Basic abc"}).status_code == 401
    assert client.get("/api/v1/users/me", headers=_auth_header("not.a.jwt")).status_code == 401

    # Expired token
    now = datetime.now(timezone.utc)
    expired_token = jwt.encode(
        {
            "sub": user_id,
            "jti": "expired-jti-1",
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "type": "access",
            "ver": 0,
        },
        test_settings.jwt_secret_key,
        algorithm=test_settings.jwt_algorithm,
    )
    assert client.get("/api/v1/users/me", headers=_auth_header(expired_token)).status_code == 401

    # Token missing `ver` claim must be rejected
    no_ver_token, _, _ = create_access_token(user_id, settings=test_settings)
    assert client.get("/api/v1/users/me", headers=_auth_header(no_ver_token)).status_code == 401

    # Inactive user holding previously valid token
    user = UserRepository(db_session).get_by_id(UUID(user_id))
    assert user is not None
    user.is_active = False
    db_session.commit()
    assert client.get("/api/v1/users/me", headers=_auth_header(token)).status_code == 401


# ---------------------------------------------------------------------------
# Logout & Token Revocation
# ---------------------------------------------------------------------------

def test_logout_revokes_token_and_is_idempotent(client: TestClient):
    token = _register(client, email="logout@example.com").json()["access_token"]
    headers = _auth_header(token)

    assert client.get("/api/v1/users/me", headers=headers).status_code == 200

    first_logout = client.post("/api/v1/auth/logout", headers=headers)
    assert first_logout.status_code == 200

    # Repeat logout with same validly signed token is idempotent
    second_logout = client.post("/api/v1/auth/logout", headers=headers)
    assert second_logout.status_code == 200

    # Revoked token rejected on all protected routes
    assert client.get("/api/v1/users/me", headers=headers).status_code == 401
    assert client.patch("/api/v1/users/me", headers=headers, json={"bio": "Should fail"}).status_code == 401


# ---------------------------------------------------------------------------
# Profile Management & Password Change
# ---------------------------------------------------------------------------

def test_profile_retrieve_update_and_mass_assignment_protection(client: TestClient):
    token = _register(client, email="profile@example.com", name="Initial Name").json()["access_token"]
    headers = _auth_header(token)

    me = client.get("/api/v1/users/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["profile"]["display_name"] == "Initial Name"

    updated = client.patch(
        "/api/v1/users/me",
        headers=headers,
        json={
            "display_name": "  Updated Name  ",
            "bio": "Studying CS",
            "education_level": "Undergraduate",
            "learning_goals": "Master OOP and databases",
            "preferred_difficulty": "intermediate",
            "timezone": "Asia/Kolkata",
            "preferences": {"hints_enabled": True},
        },
    )
    assert updated.status_code == 200
    prof = updated.json()["profile"]
    assert prof["display_name"] == "Updated Name"
    assert prof["bio"] == "Studying CS"
    assert prof["preferred_difficulty"] == "intermediate"
    assert prof["timezone"] == "Asia/Kolkata"
    assert prof["preferences"] == {"hints_enabled": True}

    # Unauthorized update rejected
    assert client.patch("/api/v1/users/me", json={"bio": "No auth"}).status_code == 401

    # Protected fields rejected (mass assignment protection)
    for bad_payload in (
        {"is_active": False},
        {"is_verified": True},
        {"user_id": "00000000-0000-0000-0000-000000000001"},
        {"id": "00000000-0000-0000-0000-000000000001"},
        {"password_hash": "hacked"},
        {"token_version": 99},
    ):
        resp = client.patch("/api/v1/users/me", headers=headers, json=bad_payload)
        assert resp.status_code == 422


def test_change_password_revokes_all_sessions_and_rejects_bad_inputs(client: TestClient, db_session: Session):
    reg = _register(client, email="pwchange@example.com").json()
    token_device_1 = reg["access_token"]

    login_2 = client.post(
        "/api/v1/auth/login",
        json={"email": "pwchange@example.com", "password": VALID_PASSWORD},
    ).json()
    token_device_2 = login_2["access_token"]

    # Wrong current password
    wrong_cur = client.post(
        "/api/v1/users/me/change-password",
        headers=_auth_header(token_device_1),
        json={"current_password": "IncorrectPassword!1", "new_password": NEW_PASSWORD},
    )
    assert wrong_cur.status_code == 401

    # Same password rejected
    same_pw = client.post(
        "/api/v1/users/me/change-password",
        headers=_auth_header(token_device_1),
        json={"current_password": VALID_PASSWORD, "new_password": VALID_PASSWORD},
    )
    assert same_pw.status_code == 400

    # Weak new password rejected
    weak_new = client.post(
        "/api/v1/users/me/change-password",
        headers=_auth_header(token_device_1),
        json={"current_password": VALID_PASSWORD, "new_password": "weak"},
    )
    assert weak_new.status_code == 422

    # Valid change succeeds
    changed = client.post(
        "/api/v1/users/me/change-password",
        headers=_auth_header(token_device_1),
        json={"current_password": VALID_PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert changed.status_code == 200

    # Both device tokens are now invalid (token_version incremented + current jti revoked)
    assert client.get("/api/v1/users/me", headers=_auth_header(token_device_1)).status_code == 401
    assert client.get("/api/v1/users/me", headers=_auth_header(token_device_2)).status_code == 401

    # Old password fails, new password succeeds
    old_login = client.post(
        "/api/v1/auth/login",
        json={"email": "pwchange@example.com", "password": VALID_PASSWORD},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/v1/auth/login",
        json={"email": "pwchange@example.com", "password": NEW_PASSWORD},
    )
    assert new_login.status_code == 200
    assert client.get("/api/v1/users/me", headers=_auth_header(new_login.json()["access_token"])).status_code == 200


# ---------------------------------------------------------------------------
# Cross-User Authorization / Data Isolation
# ---------------------------------------------------------------------------

def test_user_cannot_access_other_users_profile_or_resources(
    test_settings: Settings,
    db_session: Session,
):
    app = create_app(test_settings)
    storage = LocalDiskStorage(test_settings.resolved_storage_dir)

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_storage_backend] = lambda: storage

    # Temporary test-only scoped resource route using the real auth dependency + repo scoping
    @app.get("/api/v1/test-documents/{doc_id}")
    def get_scoped_doc(
        doc_id: UUID,
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ):
        doc = DocumentRepository(db).get_for_user(doc_id, current_user.id)
        if doc is None:
            from app.core.exceptions import NotFoundError
            raise NotFoundError("Document not found.")
        return {"id": str(doc.id), "owner_id": str(doc.user_id)}

    with TestClient(app) as client:
        alice = _register(client, email="alice.iso@example.com", name="Alice").json()
        bob = _register(client, email="bob.iso@example.com", name="Bob").json()

        # No arbitrary /users/{id} access exposed
        assert client.get(f"/api/v1/users/{bob['user']['id']}", headers=_auth_header(alice["access_token"])).status_code in (404, 405)
        assert client.patch(
            f"/api/v1/users/{bob['user']['id']}",
            headers=_auth_header(alice["access_token"]),
            json={"display_name": "Pwned"},
        ).status_code in (404, 405)

        # Create a document owned by Bob
        bob_doc = Document(
            user_id=UUID(bob["user"]["id"]),
            title="Bob Private Notes",
            original_filename="bob.pdf",
            size_bytes=512,
            sha256_hash="b" * 64,
            storage_backend="local",
            storage_key="bob-private.pdf",
            status=DocumentStatus.UPLOADED,
        )
        DocumentRepository(db_session).add(bob_doc)
        db_session.commit()

        # Bob can access his own document; Alice gets 404
        assert client.get(f"/api/v1/test-documents/{bob_doc.id}", headers=_auth_header(bob["access_token"])).status_code == 200
        assert client.get(f"/api/v1/test-documents/{bob_doc.id}", headers=_auth_header(alice["access_token"])).status_code == 404
