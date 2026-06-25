"""Autenticação por cookie de sessão. bcrypt para senha, token opaco no DB."""
import secrets
import time
from typing import Optional

import bcrypt
from fastapi import Cookie, HTTPException, Response

from .db import get_conn

COOKIE_NAME = "cmp_session"
SESSION_TTL_SECONDS = 14 * 24 * 3600  # 14 dias


# ---------- senha ----------
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ---------- usuários ----------
def create_user(email: str, password: str) -> int:
    email = email.lower().strip()
    if "@" not in email or len(email) < 5:
        raise ValueError("email inválido")
    if len(password) < 8:
        raise ValueError("senha precisa de pelo menos 8 caracteres")
    now = int(time.time())
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?)",
            (email, hash_password(password), now),
        )
        return cur.lastrowid


def get_user_by_email(email: str) -> Optional[dict]:
    with get_conn() as c:
        row = c.execute(
            "SELECT * FROM users WHERE email = ?",
            (email.lower().strip(),),
        ).fetchone()
    return dict(row) if row else None


def authenticate(email: str, password: str) -> Optional[dict]:
    user = get_user_by_email(email)
    if not user:
        return None
    if not verify_password(password, user["password_hash"]):
        return None
    return user


# ---------- sessões ----------
def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with get_conn() as c:
        c.execute(
            "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user_id, now, now + SESSION_TTL_SECONDS),
        )
    return token


def delete_session(token: str) -> None:
    if not token:
        return
    with get_conn() as c:
        c.execute("DELETE FROM sessions WHERE token = ?", (token,))


def current_user(cmp_session: Optional[str] = Cookie(default=None)) -> dict:
    """Dependency do FastAPI. Levanta 401 se sem cookie ou sessão expirada."""
    if not cmp_session:
        raise HTTPException(401, "Não autenticado")
    now = int(time.time())
    with get_conn() as c:
        row = c.execute(
            """SELECT u.id, u.email, u.created_at
               FROM sessions s
               JOIN users u ON s.user_id = u.id
               WHERE s.token = ? AND s.expires_at > ?""",
            (cmp_session, now),
        ).fetchone()
    if not row:
        raise HTTPException(401, "Sessão expirada")
    return dict(row)


def set_session_cookie(response: Response, token: str, secure: bool = False) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")
