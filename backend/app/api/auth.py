"""Authentication: email/password, email verification, password reset, sessions, account deletion.

Anti-enumeration: signup, login, resend and forgot-password give the same answer whether or not an account exists.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session as DB

from app.api.deps import (clear_session_cookies, client_ip, current_session, current_user, now, start_session)
from app.core import ratelimit
from app.core.config import get_settings
from app.core.security import (hash_password, needs_rehash, new_token, password_problem, token_hash,
                               verify_password)
from app.db.models import AuthToken, CreditLedger, Payment, Session, User
from app.db.session import get_db
from app.services import mail, storage
from app.services.audit import audit

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
me_router = APIRouter(prefix="/api/v1/me", tags=["account"])

GENERIC_SIGNUP = {"status": "ok", "message": "Check your email to continue."}
GENERIC_SENT = {"status": "ok", "message": "If that account exists, we sent an email."}


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)
    display_name: str | None = Field(default=None, max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class EmailIn(BaseModel):
    email: EmailStr


class TokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class ResetIn(TokenIn):
    password: str = Field(max_length=256)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class DeleteIn(BaseModel):
    password: str | None = Field(default=None, max_length=256)
    confirm: str  # must be "DELETE"


class UserOut(BaseModel):
    id: str
    email: str
    display_name: str | None
    role: str
    email_verified: bool
    has_password: bool


def user_out(u: User) -> UserOut:
    return UserOut(id=str(u.id), email=u.email, display_name=u.display_name, role=u.role,
                   email_verified=u.email_verified_at is not None, has_password=u.password_hash is not None)


def find_user(db: DB, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.lower(), User.status != "deleted"))


def issue_token(db: DB, user: User, purpose: str, ttl: timedelta) -> str:
    # one live token per purpose: older ones stop working
    db.execute(update(AuthToken).where(AuthToken.user_id == user.id, AuthToken.purpose == purpose,
                                       AuthToken.used_at.is_(None)).values(used_at=now()))
    token = new_token()
    db.add(AuthToken(user_id=user.id, purpose=purpose, token_hash=token_hash(token), expires_at=now() + ttl))
    return token


def consume_token(db: DB, token: str, purpose: str) -> User:
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == token_hash(token),
                                            AuthToken.purpose == purpose).with_for_update())
    if not row or row.used_at or row.expires_at <= now():
        raise HTTPException(400, "This link is invalid or has expired.")
    row.used_at = now()
    user = db.get(User, row.user_id)
    if not user or user.status != "active":
        raise HTTPException(400, "This link is invalid or has expired.")
    return user


def send_verify(db: DB, user: User) -> None:
    s = get_settings()
    token = issue_token(db, user, "verify_email", timedelta(hours=s.verify_token_ttl_hours))
    mail.send(user.email, "Verify your ClipForge AI email",
              f"Confirm your email address:\n{s.app_base_url}/verify-email?token={token}\n\n"
              f"This link expires in {s.verify_token_ttl_hours} hours.")


def grant_signup_credits(db: DB, user: User) -> None:
    """Free credits, once per account (idempotency key), on first email verification."""
    from app.services import credits
    amount = get_settings().free_signup_credits
    if amount > 0:
        credits.grant(db, user.id, amount, key=f"signup-bonus:{user.id}", note="free signup credits")


def revoke_all_sessions(db: DB, user_id, except_id=None) -> None:
    q = update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None))
    if except_id:
        q = q.where(Session.id != except_id)
    db.execute(q.values(revoked_at=now()))


# ------------------------------------------------------------------ routes
@router.post("/signup", status_code=202)
def signup(body: SignupIn, request: Request, db: DB = Depends(get_db)):
    ip = client_ip(request) or "unknown"
    ratelimit.hit("signup-ip", ip, limit=10, window_s=3600)
    from app.services.flags import enabled
    if not enabled(db, "signups_enabled", True):
        raise HTTPException(403, "New sign-ups are paused right now.")
    if problem := password_problem(body.password, body.email):
        raise HTTPException(422, problem)
    existing = find_user(db, body.email)
    if existing:
        # don't reveal that the account exists; tell the owner instead
        mail.send(existing.email, "Someone tried to sign up with your email",
                  "An account already exists for this email. If this was you, sign in or reset your password.")
        audit(db, "auth.signup_existing", existing.id, "user", existing.id, ip)
        db.commit()
        return GENERIC_SIGNUP
    user = User(email=body.email.strip(), password_hash=hash_password(body.password), display_name=body.display_name)
    db.add(user)
    db.flush()
    send_verify(db, user)
    audit(db, "auth.signup", user.id, "user", user.id, ip)
    db.commit()
    return GENERIC_SIGNUP


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DB = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request) or "unknown"
    ratelimit.hit("login-ip", ip, limit=30, window_s=300)
    ratelimit.hit("login-email", body.email.lower(), limit=10, window_s=900)
    user = find_user(db, body.email)
    fail = HTTPException(401, "Email or password is incorrect.")
    if user and user.locked_until and user.locked_until > now():
        verify_password(None, body.password)  # constant-ish timing
        audit(db, "auth.login_locked", user.id, "user", user.id, ip)
        db.commit()
        raise HTTPException(423, "Too many failed attempts. Try again later or reset your password.")
    if not verify_password(user.password_hash if user else None, body.password) or user.status != "active":
        if user:
            user.failed_login_count += 1
            if user.failed_login_count >= s.max_failed_logins:
                user.locked_until = now() + timedelta(minutes=s.lockout_minutes)
                user.failed_login_count = 0
                audit(db, "auth.locked", user.id, "user", user.id, ip)
            audit(db, "auth.login_failed", user.id, "user", user.id, ip)
            db.commit()
        raise fail
    user.failed_login_count = 0
    user.locked_until = None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    start_session(db, user, request, response)
    audit(db, "auth.login", user.id, "user", user.id, ip, method="password")
    db.commit()
    return user_out(user)


@router.post("/logout")
def logout(response: Response, request: Request, sess: Session = Depends(current_session), db: DB = Depends(get_db)):
    sess = db.get(Session, sess.id)
    sess.revoked_at = now()
    audit(db, "auth.logout", sess.user_id, "session", sess.id, client_ip(request))
    db.commit()
    clear_session_cookies(response)
    return {"status": "ok"}


@router.post("/verify-email")
def verify_email(body: TokenIn, request: Request, db: DB = Depends(get_db)):
    ratelimit.hit("token-ip", client_ip(request) or "unknown", limit=30, window_s=900)
    user = consume_token(db, body.token, "verify_email")
    user.email_verified_at = user.email_verified_at or now()
    grant_signup_credits(db, user)
    audit(db, "auth.email_verified", user.id, "user", user.id, client_ip(request))
    db.commit()
    return {"status": "ok"}


@router.post("/resend-verification", status_code=202)
def resend_verification(body: EmailIn, request: Request, db: DB = Depends(get_db)):
    ratelimit.hit("resend-ip", client_ip(request) or "unknown", limit=10, window_s=3600)
    ratelimit.hit("resend-email", body.email.lower(), limit=3, window_s=3600)
    user = find_user(db, body.email)
    if user and not user.email_verified_at:
        send_verify(db, user)
        db.commit()
    return GENERIC_SENT


@router.post("/forgot-password", status_code=202)
def forgot_password(body: EmailIn, request: Request, db: DB = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request) or "unknown"
    ratelimit.hit("forgot-ip", ip, limit=10, window_s=3600)
    ratelimit.hit("forgot-email", body.email.lower(), limit=3, window_s=3600)
    user = find_user(db, body.email)
    if user and user.status == "active":
        token = issue_token(db, user, "reset_password", timedelta(minutes=s.reset_token_ttl_minutes))
        mail.send(user.email, "Reset your ClipForge AI password",
                  f"Reset your password:\n{s.app_base_url}/reset-password?token={token}\n\n"
                  f"This link expires in {s.reset_token_ttl_minutes} minutes. If you didn't ask for this, ignore it.")
        audit(db, "auth.reset_requested", user.id, "user", user.id, ip)
        db.commit()
    return GENERIC_SENT


@router.post("/reset-password")
def reset_password(body: ResetIn, request: Request, db: DB = Depends(get_db)):
    ratelimit.hit("token-ip", client_ip(request) or "unknown", limit=30, window_s=900)
    user = consume_token(db, body.token, "reset_password")
    if problem := password_problem(body.password, user.email):
        db.rollback()  # keep the token usable so the user can retry with a better password
        raise HTTPException(422, problem)
    user.password_hash = hash_password(body.password)
    user.failed_login_count, user.locked_until = 0, None
    user.email_verified_at = user.email_verified_at or now()  # they proved control of the inbox
    revoke_all_sessions(db, user.id)
    audit(db, "auth.password_reset", user.id, "user", user.id, client_ip(request))
    db.commit()
    return {"status": "ok"}


# ------------------------------------------------------------------ account (/me)
@me_router.get("", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user_out(user)


@me_router.get("/sessions")
def my_sessions(sess: Session = Depends(current_session), db: DB = Depends(get_db)):
    rows = db.scalars(select(Session).where(Session.user_id == sess.user_id, Session.revoked_at.is_(None),
                                            Session.expires_at > now()).order_by(Session.created_at.desc()))
    return [{"id": str(s.id), "current": s.id == sess.id, "created_at": s.created_at.isoformat(),
             "expires_at": s.expires_at.isoformat(), "ip": str(s.ip) if s.ip else None,
             "user_agent": s.user_agent} for s in rows]


@me_router.delete("/sessions/{session_id}")
def revoke_session(session_id: uuid.UUID, request: Request, response: Response, sess: Session = Depends(current_session),
                   db: DB = Depends(get_db)):
    target = db.scalar(select(Session).where(Session.id == session_id, Session.user_id == sess.user_id))
    if not target:
        raise HTTPException(404, "Not found.")
    target.revoked_at = target.revoked_at or now()
    audit(db, "auth.session_revoked", sess.user_id, "session", target.id, client_ip(request))
    db.commit()
    if target.id == sess.id:
        clear_session_cookies(response)
    return {"status": "ok"}


@me_router.post("/password")
def change_password(body: ChangePasswordIn, request: Request, sess: Session = Depends(current_session),
                    db: DB = Depends(get_db)):
    user = db.get(User, sess.user_id)
    if user.password_hash and not verify_password(user.password_hash, body.current_password):
        raise HTTPException(401, "Current password is incorrect.")
    if problem := password_problem(body.new_password, user.email):
        raise HTTPException(422, problem)
    user.password_hash = hash_password(body.new_password)
    revoke_all_sessions(db, user.id, except_id=sess.id)  # sign out everywhere else
    audit(db, "auth.password_changed", user.id, "user", user.id, client_ip(request))
    db.commit()
    return {"status": "ok"}


@me_router.delete("")
def delete_account(body: DeleteIn, request: Request, response: Response, sess: Session = Depends(current_session),
                   db: DB = Depends(get_db)):
    user = db.get(User, sess.user_id)
    if body.confirm != "DELETE":
        raise HTTPException(422, 'Type "DELETE" to confirm.')
    if user.password_hash and not verify_password(user.password_hash, body.password or ""):
        raise HTTPException(401, "Password is incorrect.")
    ip = client_ip(request)
    prefix = f"users/{user.id}/"
    has_money_history = (db.scalar(select(func.count()).select_from(Payment).where(Payment.user_id == user.id)) or
                         db.scalar(select(func.count()).select_from(CreditLedger).where(CreditLedger.user_id == user.id)))
    audit(db, "account.deleted", user.id, "user", user.id, ip, mode="anonymised" if has_money_history else "hard")
    if has_money_history:
        # Billing/credit records must be kept: anonymise the account and remove all content
        from app.db.models import MediaAsset, OAuthAccount, Project
        from app.services.editing import delete_exports_of_projects
        delete_exports_of_projects(db, select(Project.id).where(Project.owner_id == user.id))
        db.query(Project).filter(Project.owner_id == user.id).delete()
        db.query(MediaAsset).filter(MediaAsset.owner_id == user.id).delete()
        db.query(OAuthAccount).filter(OAuthAccount.user_id == user.id).delete()
        revoke_all_sessions(db, user.id)
        user.email = f"deleted+{user.id}@deleted.invalid"
        user.password_hash, user.display_name = None, None
        user.status, user.deleted_at = "deleted", now()
    else:
        from app.db.models import Project
        from app.services.editing import delete_exports_of_projects
        delete_exports_of_projects(db, select(Project.id).where(Project.owner_id == user.id))
        db.flush()
        db.delete(user)
    db.commit()
    try:  # media last: if storage fails now, the account is already gone and an admin can retry the cleanup
        storage.delete_prefix(prefix)
    except Exception as e:  # noqa: BLE001
        audit(db, "account.media_cleanup_failed", None, "storage_prefix", prefix, ip, error=str(e)[:200])
        db.commit()
    clear_session_cookies(response)
    return {"status": "ok"}
