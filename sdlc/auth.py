"""Local classroom authentication backed by SQLite."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from contextlib import closing, contextmanager

import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, SecretStr

from .config import AUTH_SESSION_HOURS, data_directory, input_directory

router = APIRouter(prefix="/auth", tags=["authentication"])
bearer = HTTPBearer(auto_error=False)
_lock = threading.Lock()
_iterations = 600_000
_user_record = "salt, iterations, pbkdf2_sha256"
_insert_user = """
    INSERT INTO users (username_key, username, salt, iterations, pbkdf2_sha256)
    VALUES (?, ?, ?, ?, ?) ON CONFLICT(username_key) DO NOTHING
"""


class Login(BaseModel):
    username: str
    password: SecretStr


def _derive(password: str, salt: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()


def _record(password: str):
    salt = secrets.token_hex(16)
    return {"salt": salt, "iterations": _iterations,
            "pbkdf2_sha256": _derive(password, salt, _iterations)}


def _account_values(username, record):
    return (username.casefold(), username, record["salt"], record["iterations"], record["pbkdf2_sha256"])


@contextmanager
def _user_database(root):
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "users.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                username_key TEXT PRIMARY KEY NOT NULL,
                username TEXT NOT NULL,
                salt TEXT NOT NULL,
                iterations INTEGER NOT NULL CHECK (iterations > 0),
                pbkdf2_sha256 TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS auth_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                signing_key BLOB NOT NULL CHECK (length(signing_key) = 32)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS revoked_sessions (
                token_id TEXT PRIMARY KEY NOT NULL,
                expires_at INTEGER NOT NULL
            )
        """)
        legacy = root / "users.json"
        with _lock:
            if legacy.exists():
                users = json.loads(legacy.read_text(encoding="utf-8"))
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    for username, record in users.items():
                        values = _account_values(username, record)
                        db.execute(_insert_user, values)
                        saved = db.execute(
                            f"SELECT username_key, username, {_user_record} FROM users WHERE username_key = ?",
                            (values[0],),
                        ).fetchone()
                        if tuple(saved) != values:
                            raise ValueError("Existing SQLite account conflicts with legacy signup data")
                legacy.unlink(missing_ok=True)
        with db:
            yield db


def _account_root():
    output = data_directory()
    # Existing installs can continue signing in until the offline layout migration runs.
    if (output / "users.sqlite3").exists() or (output / "users.json").exists():
        return output
    return input_directory(output)


def _find_user(username):
    root = _account_root()
    if not (root / "users.sqlite3").exists() and not (root / "users.json").exists():
        return None
    with _user_database(root) as db:
        return db.execute(
            f"SELECT {_user_record} FROM users WHERE username_key = ? AND username = ?",
            (username.casefold(), username),
        ).fetchone()


def unauthorized(message="Invalid or expired session"):
    return HTTPException(401, message, headers={"WWW-Authenticate": "Bearer"})


def require_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials:
        raise unauthorized()
    root = _account_root()
    if not (root / "users.sqlite3").exists():
        raise unauthorized()
    with _user_database(root) as db:
        row = db.execute("SELECT signing_key FROM auth_settings WHERE id = 1").fetchone()
        if row is None:
            raise unauthorized()
        try:
            claims = jwt.decode(credentials.credentials, row["signing_key"], algorithms=["HS256"],
                                options={"require": ["sub", "iat", "exp", "jti"]})
        except jwt.ExpiredSignatureError:
            raise unauthorized("Session expired. Please sign in again.") from None
        except jwt.InvalidTokenError:
            raise unauthorized() from None
        if db.execute("SELECT 1 FROM revoked_sessions WHERE token_id = ?", (claims["jti"],)).fetchone():
            raise unauthorized()
    return claims


@router.post("/login")
def login(data: Login, response: Response):
    record = _find_user(data.username)
    # Perform the same expensive check for unknown usernames.
    candidate = record or {"salt": "00" * 16, "iterations": _iterations, "pbkdf2_sha256": "00" * 32}
    digest = _derive(data.password.get_secret_value(), candidate["salt"], candidate["iterations"])
    if not hmac.compare_digest(digest, candidate["pbkdf2_sha256"]) or not record:
        raise unauthorized("Invalid username or password")
    return _session(data.username, response)


@router.post("/signup", status_code=201)
def signup(data: Login, response: Response):
    username = data.username.strip()
    password = data.password.get_secret_value()
    if not 3 <= len(username) <= 32 or not all(c.isalnum() or c in "._-" for c in username):
        raise HTTPException(422, "Use 3–32 letters, digits, dots, underscores or hyphens for your username.")
    if not 8 <= len(password) <= 128 or not password.strip():
        raise HTTPException(422, "Use a password of 8–128 characters.")
    values = _account_values(username, _record(password))
    with _user_database(_account_root()) as db:
        if db.execute(_insert_user, values).rowcount != 1:
            raise HTTPException(409, "Username already taken")
    return _session(username, response)


def _session(username: str, response: Response):
    now = int(time.time())
    expiry = now + AUTH_SESSION_HOURS * 3600
    claims = {"sub": username, "iat": now, "exp": expiry, "jti": secrets.token_hex(16)}
    with _user_database(_account_root()) as db:
        row = db.execute("SELECT signing_key FROM auth_settings WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT INTO auth_settings VALUES (1, ?) ON CONFLICT(id) DO NOTHING",
                       (secrets.token_bytes(32),))
            row = db.execute("SELECT signing_key FROM auth_settings WHERE id = 1").fetchone()
        token = jwt.encode(claims, row["signing_key"], algorithm="HS256")
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer",
            "username": username, "expires_at": expiry}


@router.get("/me")
def current_user(claims=Depends(require_user)):
    return {"username": claims["sub"], "expires_at": claims["exp"]}


@router.post("/logout")
def logout(claims=Depends(require_user)):
    with _user_database(_account_root()) as db:
        db.execute("DELETE FROM revoked_sessions WHERE expires_at <= ?", (int(time.time()),))
        db.execute("INSERT INTO revoked_sessions VALUES (?, ?) ON CONFLICT(token_id) DO NOTHING",
                   (claims["jti"], claims["exp"]))
    return {"logged_out": True}
