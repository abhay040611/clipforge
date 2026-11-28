"""Feature flags (admin-controlled switches stored in the feature_flags table).

Known flags (all default ON when unset):
  signups_enabled     new accounts (email and Google)
  uploads_enabled     new uploads (maintenance switch)
  ai_moments_enabled  use the LLM for moment detection (off = heuristic only, no AI cost)
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import FeatureFlag

KNOWN = {
    "signups_enabled": "Allow new accounts (email and Google)",
    "uploads_enabled": "Allow new uploads (turn off for maintenance)",
    "ai_moments_enabled": "Use the AI model for moment detection (off = heuristic only)",
}


def enabled(db: Session, key: str, default: bool = True) -> bool:
    f = db.get(FeatureFlag, key)
    return default if f is None else bool(f.enabled)
