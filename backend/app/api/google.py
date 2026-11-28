"""Google sign-in (OpenID Connect authorization-code flow with PKCE, state and nonce).

The ID token is received directly from Google's token endpoint over TLS, so per OIDC Core 3.1.3.7 its issuer is
validated by TLS instead of a signature check; we still verify iss, aud, exp, nonce and email_verified.
Disabled (404) unless GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.api.auth import find_user, grant_signup_credits, revoke_all_sessions
from app.api.deps import client_ip, now, start_session
from app.core import ratelimit
from app.core.config import get_settings
from app.core.security import new_token, same
from app.db.models import OAuthAccount, User
from app.db.session import get_db
from app.services.audit import audit

router = APIRouter(prefix="/api/v1/auth/google", tags=["auth"])
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
FLOW_COOKIE = "cf_oauth"


def _redirect_uri() -> str:
    return f"{get_settings().api_base_url}/api/v1/auth/google/callback"


def _enabled():
    if not get_settings().google_enabled:
        raise HTTPException(404, "Google sign-in is not configured.")


def exchange_code(code: str, verifier: str) -> dict:
    """POST to Google's token endpoint. Replaced in tests."""
    s = get_settings()
    r = httpx.post(TOKEN_URL, timeout=10, data={
        "code": code, "client_id": s.google_client_id, "client_secret": s.google_client_secret.get_secret_value(),
        "redirect_uri": _redirect_uri(), "grant_type": "authorization_code", "code_verifier": verifier})
    if r.status_code != 200:
        raise HTTPException(400, "Google sign-in failed.")
    return r.json()


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Google sign-in failed.")


@router.get("/start", dependencies=[Depends(_enabled)])
def start(request: Request):
    ratelimit.hit("oauth-ip", client_ip(request) or "unknown", limit=30, window_s=300)
    s = get_settings()
    state, nonce, verifier = new_token(), new_token(), new_token() + new_token()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = AUTH_URL + "?" + urlencode({
        "client_id": s.google_client_id, "redirect_uri": _redirect_uri(), "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(FLOW_COOKIE, f"{state}.{nonce}.{verifier}", max_age=600, httponly=True,
                    secure=s.cookie_secure, samesite="lax", path="/api/v1/auth/google")
    return resp


@router.get("/callback", dependencies=[Depends(_enabled)])
def callback(request: Request, code: str = "", state: str = "", db: DB = Depends(get_db)):
    s = get_settings()
    flow = (request.cookies.get(FLOW_COOKIE) or "").split(".")
    if len(flow) != 3 or not code or not state or not same(flow[0], state):
        raise HTTPException(400, "Google sign-in failed (state mismatch). Please try again.")
    _, nonce, verifier = flow
    claims = _claims(exchange_code(code, verifier).get("id_token", ""))
    if (claims.get("iss") not in ISSUERS or claims.get("aud") != s.google_client_id
            or float(claims.get("exp", 0)) < time.time() or not same(str(claims.get("nonce", "")), nonce)
            or not claims.get("sub") or not claims.get("email") or claims.get("email_verified") is not True):
        raise HTTPException(400, "Google sign-in failed.")

    ip = client_ip(request)
    link = db.scalar(select(OAuthAccount).where(OAuthAccount.provider == "google",
                                                OAuthAccount.provider_subject == claims["sub"]))
    user = db.get(User, link.user_id) if link else find_user(db, claims["email"])
    if user and user.status != "active":
        raise HTTPException(403, "This account is not active.")
    if not user:
        from app.services.flags import enabled
        if not enabled(db, "signups_enabled", True):
            raise HTTPException(403, "New sign-ups are paused right now.")
        user = User(email=claims["email"], display_name=(claims.get("name") or "")[:120] or None,
                    email_verified_at=now())
        db.add(user)
        db.flush()
        grant_signup_credits(db, user)
        audit(db, "auth.signup", user.id, "user", user.id, ip, method="google")
    if not link:
        if user.email_verified_at is None:
            # Pre-account hijacking guard: anyone can sign up with someone else's email and a password of their
            # choosing, then wait for the real owner to sign in with Google. An unverified account's existing
            # credentials were never proven to belong to this person, so they're discarded before linking.
            had_password = user.password_hash is not None
            user.password_hash = None
            revoke_all_sessions(db, user.id)
            audit(db, "auth.unverified_credentials_cleared", user.id, "user", user.id, ip, had_password=had_password)
        db.add(OAuthAccount(user_id=user.id, provider="google", provider_subject=claims["sub"]))
        if user.email_verified_at is None:
            user.email_verified_at = now()
            grant_signup_credits(db, user)
        audit(db, "auth.oauth_linked", user.id, "user", user.id, ip, provider="google")
    resp = RedirectResponse(f"{s.app_base_url}/dashboard", status_code=302)
    start_session(db, user, request, resp)
    resp.delete_cookie(FLOW_COOKIE, path="/api/v1/auth/google")
    audit(db, "auth.login", user.id, "user", user.id, ip, method="google")
    db.commit()
    return resp
