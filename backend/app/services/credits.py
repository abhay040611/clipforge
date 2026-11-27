"""Credit ledger. Every change locks the user's credit_accounts row (SELECT ... FOR UPDATE), so concurrent jobs can't
overspend; the DB CHECK (balance >= held) is the last line of defence. Ledger rows are append-only and idempotent.

Model: balance = credits owned; held = reserved by running/queued jobs; available = balance - held.
ledger.delta = change in AVAILABLE credits.
"""
from __future__ import annotations

import math
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import CreditAccount, CreditLedger


class InsufficientCredits(Exception):
    def __init__(self, needed: int, available: int):
        super().__init__(f"needs {needed} credits, {available} available")
        self.needed, self.available = needed, available


def cost_for_seconds(seconds: float) -> int:
    """1 credit per started minute of media (minimum 1)."""
    return max(1, math.ceil(seconds / 60.0))


def _locked(db: Session, user_id: uuid.UUID) -> CreditAccount:
    db.execute(insert(CreditAccount).values(user_id=user_id).on_conflict_do_nothing(index_elements=["user_id"]))
    return db.scalar(select(CreditAccount).where(CreditAccount.user_id == user_id).with_for_update())


def _seen(db: Session, key: str | None) -> bool:
    return bool(key) and db.scalar(select(CreditLedger.id).where(CreditLedger.idempotency_key == key)) is not None


def _write(db, acct, kind, delta, key, job_id=None, actor_id=None, note=None, payment_id=None):
    db.add(CreditLedger(user_id=acct.user_id, kind=kind, delta=delta, balance_after=acct.balance,
                        held_after=acct.held, job_id=job_id, actor_id=actor_id, payment_id=payment_id,
                        idempotency_key=key, note=note))


def balance(db: Session, user_id: uuid.UUID) -> dict:
    acct = db.get(CreditAccount, user_id)
    b, h = (acct.balance, acct.held) if acct else (0, 0)
    return {"balance": b, "held": h, "available": b - h}


def grant(db: Session, user_id, amount: int, key: str, kind: str = "grant", actor_id=None, note=None,
          payment_id=None) -> bool:
    """Add (or with admin_adjust, possibly remove) credits. Returns False if this key was already applied."""
    acct = _locked(db, user_id)
    if _seen(db, key):
        return False
    if acct.balance + amount < acct.held:
        raise InsufficientCredits(-amount, acct.balance - acct.held)
    acct.balance += amount
    _write(db, acct, kind, amount, key, actor_id=actor_id, note=note, payment_id=payment_id)
    return True


def hold(db: Session, user_id, amount: int, job_id, key: str) -> None:
    acct = _locked(db, user_id)
    if _seen(db, key):
        return
    if acct.balance - acct.held < amount:
        raise InsufficientCredits(amount, acct.balance - acct.held)
    acct.held += amount
    _write(db, acct, "hold", -amount, key, job_id=job_id)


def capture(db: Session, user_id, held: int, actual: int, job_id, key: str) -> int:
    """Charge `actual` (capped at what was held) and free the rest of the hold. Returns the amount charged."""
    acct = _locked(db, user_id)
    if _seen(db, key):
        return 0
    actual = max(0, min(actual, held))
    acct.held -= held
    acct.balance -= actual
    _write(db, acct, "capture", held - actual, key, job_id=job_id, note=f"charged {actual}")
    return actual


def release(db: Session, user_id, held: int, job_id, key: str) -> None:
    acct = _locked(db, user_id)
    if _seen(db, key) or held <= 0:
        return
    acct.held -= held
    _write(db, acct, "release", held, key, job_id=job_id)
