"""Request dependencies: DB session, current user from the session cookie, CSRF check, role checks."""
from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.core.config import get_settings
from app.core.security import new_token, same, token_hash
from app.db.models import Session, User
from app.db.session import get_db

SESSION_COOKIE = "cf_session"
CSRF_COOKIE = "cf_csrf"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def client_ip(request: Request) -> str | None:
    # Behind a reverse proxy, configure uvicorn --proxy-headers / --forwarded-allow-ips instead of trusting headers here
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:  # e.g. unix socket or test transport: not an IP, store nothing
        return None


def start_session(db: DB, user: User, request: Request, response: Response) -> None:
    s = get_settings()
    token = new_token()
    db.add(Session(user_id=user.id, token_hash=token_hash(token), expires_at=now() + timedelta(days=s.session_ttl_days),
                   ip=client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:512]))
    max_age = s.session_ttl_days * 86400
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True, secure=s.cookie_secure,
                        samesite="lax", path="/")
    # double-submit CSRF token: readable by the frontend JS, must be echoed in the X-CSRF-Token header
    response.set_cookie(CSRF_COOKIE, new_token(), max_age=max_age, httponly=False, secure=s.cookie_secure,
                        samesite="lax", path="/")


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _session(request: Request, db: DB) -> Session | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    sess = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    if not sess or sess.revoked_at or sess.expires_at <= now():
        return None
    return sess


def check_csrf(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    cookie, header = request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER)
    if not cookie or not header or not same(cookie, header):
        raise HTTPException(403, "CSRF check failed.")


def current_session(request: Request, db: DB = Depends(get_db)) -> Session:
    sess = _session(request, db)
    if not sess:
        raise HTTPException(401, "Not signed in.")
    check_csrf(request)
    user = db.get(User, sess.user_id)
    if not user or user.status != "active":
        raise HTTPException(401, "Not signed in.")
    request.state.user = user
    return sess


def current_user(request: Request, sess: Session = Depends(current_session)) -> User:
    return request.state.user


def verified_user(user: User = Depends(current_user)) -> User:
    if not user.email_verified_at:
        raise HTTPException(403, "Verify your email address first.")
    return user


def require_role(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Not allowed.")
        return user
    return dep
