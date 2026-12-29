import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import jwt
import pytest

from sdlc import auth


def stored_users(root):
    with closing(sqlite3.connect(root / "users.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        return {row["username"]: dict(row) for row in db.execute("SELECT * FROM users")}


def test_public_and_protected_routes(anonymous):
    assert anonymous.get("/health").status_code == 200
    for path, methods in anonymous.get("/openapi.json").json()["paths"].items():
        if path in {"/health", "/auth/login", "/auth/signup"}:
            continue
        for method, operation in methods.items():
            assert operation.get("security"), path
            assert anonymous.request(method, path).status_code == 401, path


def test_login_never_creates_accounts(anonymous, tmp_path):
    result = anonymous.post("/auth/login", json={"username": "demo", "password": "classroom"})
    assert result.status_code == 401
    assert not (tmp_path / "users.json").exists()
    assert not (tmp_path / "users.sqlite3").exists()
    assert not (tmp_path / "data" / "users.sqlite3").exists()


def test_password_store_and_invalid_login(client, tmp_path):
    for name, password in [("teacher", "wrong"), ("unknown", "lesson-secret")]:
        result = client.post("/auth/login", json={"username": name, "password": password})
        assert result.status_code == 401
        assert result.json()["detail"] == "Invalid username or password"
    account = stored_users(tmp_path / "data")["teacher"]
    assert "lesson-secret" not in account.values()
    assert account["pbkdf2_sha256"] == auth._derive("lesson-secret", account["salt"], account["iterations"])
    assert not (tmp_path / "users.json").exists()


def test_signup_and_login(anonymous, tmp_path):
    data = {"username": "student", "password": "lesson-two"}
    result = anonymous.post("/auth/signup", json=data)
    assert result.status_code == 201
    headers = {"Authorization": "Bearer " + result.json()["access_token"]}
    assert anonymous.get("/auth/me", headers=headers).json()["username"] == "student"
    assert anonymous.post("/auth/logout", headers=headers).is_success
    for name in ["Student", "student"]:
        assert anonymous.post("/auth/signup", json={"username": name, "password": "overwritten"}).status_code == 409
    assert anonymous.post("/auth/login", json=data).is_success
    assert set(stored_users(tmp_path / "data")) == {"student"}


def test_sqlite_prevents_unicode_casefold_duplicates(anonymous, tmp_path):
    assert anonymous.post("/auth/signup", json={
        "username": "Straße", "password": "lesson-one",
    }).status_code == 201
    assert anonymous.post("/auth/signup", json={
        "username": "STRASSE", "password": "lesson-two",
    }).status_code == 409
    assert set(stored_users(tmp_path / "data")) == {"Straße"}


def test_existing_json_accounts_migrate_on_login(anonymous, tmp_path):
    legacy = tmp_path / "users.json"
    record = auth._record("original-password")
    legacy.write_text(json.dumps({"ExistingUser": record}), encoding="utf-8")
    data = {"username": "ExistingUser", "password": "original-password"}
    assert anonymous.post("/auth/login", json=data).is_success
    assert not legacy.exists()
    assert {key: stored_users(tmp_path)["ExistingUser"][key] for key in record} == record
    assert anonymous.post("/auth/login", json=data).is_success
    assert anonymous.post("/auth/login", json={**data, "username": "existinguser"}).status_code == 401


def test_conflicting_legacy_migration_keeps_source_and_rolls_back(tmp_path):
    existing = auth._record("sqlite-password")
    with auth._user_database(tmp_path) as db:
        db.execute(auth._insert_user, auth._account_values("Teacher", existing))
    legacy = tmp_path / "users.json"
    existing_file = json.dumps({"Student": existing, "teacher": auth._record("different-password")})
    legacy.write_text(existing_file, encoding="utf-8")
    with pytest.raises(ValueError, match="conflicts"):
        with auth._user_database(tmp_path):
            pytest.fail("Migration should fail before opening the account store")
    assert legacy.read_text(encoding="utf-8") == existing_file
    assert set(stored_users(tmp_path)) == {"Teacher"}


def test_invalid_signup(anonymous):
    for name, password in [("a b", "strong-enough"), ("student", "short")]:
        assert anonymous.post("/auth/signup", json={"username": name, "password": password}).status_code == 422


def test_session_logout(client):
    assert client.get("/auth/me").json()["username"] == "teacher"
    assert client.post("/auth/logout").is_success
    assert client.get("/auth/me").status_code == 401
    assert client.get("/projects").status_code == 401
    assert client.post("/auth/login", json={"username": "teacher", "password": "lesson-secret"}).is_success


def test_sessions_and_logout_survive_a_new_process(client):
    signed_in = client.post("/auth/login", json={"username": "teacher", "password": "lesson-secret"}).json()
    token = signed_in["access_token"]
    headers = {"Authorization": "Bearer " + token}
    assert 8 * 3600 - 5 <= signed_in["expires_at"] - int(time.time()) <= 8 * 3600

    def check_from_new_process():
        script = """
import sys
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sdlc.auth import require_user
try:
    print(require_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=sys.stdin.read()))["sub"])
except HTTPException as error:
    print(error.status_code)
"""
        result = subprocess.run([sys.executable, "-c", script], input=token, capture_output=True,
                                text=True, check=True, timeout=15)
        return result.stdout.strip()

    assert check_from_new_process() == "teacher"
    assert client.post("/auth/logout", headers=headers).is_success
    assert check_from_new_process() == "401"


def test_expired_and_invalid_tokens(client, tmp_path):
    with closing(sqlite3.connect(tmp_path / "data" / "users.sqlite3")) as db:
        signing_key, = db.execute("SELECT signing_key FROM auth_settings WHERE id = 1").fetchone()
    now = int(time.time())
    claims = {"sub": "teacher", "iat": now - 90, "exp": now - 1, "jti": "expired"}
    expired = jwt.encode(claims, signing_key, algorithm="HS256")
    invalid = jwt.encode(dict(claims, exp=now + 60), b"x" * 32, algorithm="HS256")
    for token in [expired, invalid, "malformed"]:
        result = client.get("/projects", headers={"Authorization": "Bearer " + token})
        assert result.status_code == 401
        assert result.headers["www-authenticate"] == "Bearer"
        if token == expired:
            assert result.json()["detail"] == "Session expired. Please sign in again."
