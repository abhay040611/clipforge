"""Admin routes (role 'admin'; 'support' may read). More admin features arrive in Phase 10."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session as DB

from app.api.auth import revoke_all_sessions, user_out
from app.api.deps import client_ip, require_role
from app.db.models import AuditLog, User
from app.db.session import get_db
from app.services.audit import audit

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
staff = require_role("admin", "support")
admin_only = require_role("admin")


class StatusIn(BaseModel):
    status: str  # active | suspended


class CreditsIn(BaseModel):
    amount: int  # positive adds, negative removes (never below what running jobs hold)
    note: str
    idempotency_key: str


class RoleIn(BaseModel):
    role: str  # user | support | admin


@router.get("/users")
def list_users(q: str | None = None, limit: int = 50, offset: int = 0, _: User = Depends(staff),
               db: DB = Depends(get_db)):
    limit = max(1, min(limit, 200))
    stmt = select(User).where(User.status != "deleted")
    if q:
        stmt = stmt.where(func.lower(User.email).contains(q.lower()))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(User.created_at.desc()).limit(limit).offset(offset))
    return {"total": total, "items": [{**user_out(u).model_dump(), "status": u.status,
                                       "created_at": u.created_at.isoformat()} for u in rows]}


@router.post("/users/{user_id}/status")
def set_status(user_id: uuid.UUID, body: StatusIn, request: Request, actor: User = Depends(admin_only),
               db: DB = Depends(get_db)):
    if body.status not in ("active", "suspended"):
        raise HTTPException(422, "status must be active or suspended")
    if user_id == actor.id:
        raise HTTPException(400, "You can't change your own status.")
    u = db.get(User, user_id)
    if not u or u.status == "deleted":
        raise HTTPException(404, "Not found.")
    u.status = body.status
    if body.status == "suspended":
        revoke_all_sessions(db, u.id)
    audit(db, "admin.user_status", actor.id, "user", u.id, client_ip(request), status=body.status)
    db.commit()
    return {"status": "ok"}


@router.post("/users/{user_id}/role")
def set_role(user_id: uuid.UUID, body: RoleIn, request: Request, actor: User = Depends(admin_only),
             db: DB = Depends(get_db)):
    if body.role not in ("user", "support", "admin"):
        raise HTTPException(422, "invalid role")
    if user_id == actor.id:
        raise HTTPException(400, "You can't change your own role.")
    u = db.get(User, user_id)
    if not u or u.status == "deleted":
        raise HTTPException(404, "Not found.")
    old, u.role = u.role, body.role
    audit(db, "admin.user_role", actor.id, "user", u.id, client_ip(request), old=old, new=body.role)
    db.commit()
    return {"status": "ok"}


@router.get("/audit")
def audit_log(limit: int = 100, action: str | None = None, _: User = Depends(admin_only), db: DB = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(max(1, min(limit, 500)))
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return [{"id": a.id, "actor_id": str(a.actor_id) if a.actor_id else None, "action": a.action,
             "target": f"{a.target_type}:{a.target_id}" if a.target_type else None, "ip": str(a.ip) if a.ip else None,
             "meta": a.meta, "at": a.created_at.isoformat()} for a in db.scalars(stmt)]


@router.post("/users/{user_id}/credits")
def adjust_credits(user_id: uuid.UUID, body: CreditsIn, request: Request, actor: User = Depends(admin_only),
                   db: DB = Depends(get_db)):
    from app.services import credits
    if body.amount == 0 or abs(body.amount) > 1_000_000 or not body.note.strip():
        raise HTTPException(422, "amount must be non-zero (max 1,000,000) and a note is required")
    u = db.get(User, user_id)
    if not u or u.status == "deleted":
        raise HTTPException(404, "Not found.")
    try:
        applied = credits.grant(db, u.id, body.amount, key=f"admin:{body.idempotency_key}", kind="admin_adjust",
                                actor_id=actor.id, note=body.note[:255])
    except credits.InsufficientCredits:
        raise HTTPException(409, "That would take the balance below credits held by running jobs.")
    if applied:
        audit(db, "admin.credits", actor.id, "user", u.id, client_ip(request), amount=body.amount, note=body.note)
    db.commit()
    return {"applied": applied, **credits.balance(db, u.id)}
