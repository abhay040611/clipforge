from __future__ import annotations

import ipaddress
import uuid

from sqlalchemy.orm import Session

from app.db.models import AuditLog


def audit(db: Session, action: str, actor_id: uuid.UUID | None = None, target_type: str | None = None,
          target_id: object = None, ip: str | None = None, **meta) -> None:
    """Append an audit entry to the current transaction (committed with the action it records)."""
    try:
        ip = str(ipaddress.ip_address(ip)) if ip else None
    except ValueError:
        ip = None
    db.add(AuditLog(actor_id=actor_id, action=action, target_type=target_type,
                    target_id=str(target_id) if target_id is not None else None, ip=ip, meta=meta))
