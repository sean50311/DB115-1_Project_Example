"""Login sessions: a random token kept in server memory.

The frontend stores the token in sessionStorage (per browser tab) and sends
it as `Authorization: Bearer <token>`, so two tabs can log in as two
different users at the same time.
"""
import secrets
from functools import wraps
from threading import Lock

from flask import g, request

from errors import ApiError

_sessions = {}  # token -> {"user_id": int, "is_admin": bool}
_lock = Lock()


def create_session(user_id, is_admin):
    token = secrets.token_hex(16)
    with _lock:
        _sessions[token] = {"user_id": int(user_id), "is_admin": bool(is_admin)}
    return token


def drop_session(token):
    with _lock:
        _sessions.pop(token, None)


def _current_session():
    header = request.headers.get("Authorization", "")
    token = header.removeprefix("Bearer ").strip()
    with _lock:
        sess = _sessions.get(token)
    return token, sess


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token, sess = _current_session()
        if sess is None:
            raise ApiError(401, "請先登入。")
        g.token, g.user_id, g.is_admin = token, sess["user_id"], sess["is_admin"]
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*args, **kwargs):
        if not g.is_admin:
            raise ApiError(403, "僅限管理員使用。")
        return fn(*args, **kwargs)
    return wrapper
