"""Journal d'audit — chaque action significative laisse une trace."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.orm import AuditEvent


def audit(
    db: Session,
    *,
    entity: str,
    action: str,
    actor: str,
    campaign_id: int | None = None,
    entity_id: int | str | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        AuditEvent(
            campaign_id=campaign_id,
            entity=entity,
            entity_id=str(entity_id) if entity_id is not None else None,
            action=action,
            actor=actor,
            details=details,
        )
    )
