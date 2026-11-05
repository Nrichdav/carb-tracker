"""Passwords, session tokens, and role checks."""
import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, Request

from . import config
from .db import get_db


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":")
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def new_token(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO tokens(token, user_id, created_at) VALUES(?,?,?)",
        (token, user_id, int(time.time())),
    )
    conn.commit()
    return token


# Simple in-memory login throttle: 10 failures per 5 minutes per client+name.
_failures: dict[str, deque] = defaultdict(deque)
WINDOW, MAX_FAILURES = 300, 10


def check_throttle(key: str) -> None:
    now = time.time()
    q = _failures[key]
    while q and now - q[0] > WINDOW:
        q.popleft()
    if len(q) >= MAX_FAILURES:
        raise HTTPException(429, "Too many attempts. Please wait a few minutes.")


def record_failure(key: str) -> None:
    _failures[key].append(time.time())


def clear_failures(key: str) -> None:
    _failures.pop(key, None)


def current_user(request: Request, db=Depends(get_db)) -> dict:
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else request.query_params.get("t")
    if not token:
        raise HTTPException(401, "Not signed in")
    row = db.execute(
        "SELECT u.id, u.name, u.role, t.created_at AS issued FROM tokens t "
        "JOIN users u ON u.id = t.user_id WHERE t.token = ?",
        (token,),
    ).fetchone()
    if not row or time.time() - row["issued"] > config.TOKEN_TTL_SECONDS:
        raise HTTPException(401, "Session expired. Please sign in again.")
    return dict(row)


def require_role(role: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] != role:
            raise HTTPException(403, "Not allowed")
        return user

    return dep
