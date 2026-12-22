"""Audit log of changes to reference data (stage targets, alert addresses, user accounts)."""

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEntry, User


def diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """``{"field": {"old": ..., "new": ...}}`` for the fields whose value changed."""
    return {
        key: {"old": before.get(key), "new": after[key]}
        for key in after
        if before.get(key) != after[key]
    }


def record_change(
    session: Session,
    *,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_key: str,
    changes: dict[str, dict[str, Any]],
) -> AuditEntry | None:
    """Add an audit entry, unless nothing changed. ``actor`` None means the command line."""
    if not changes:
        return None
    entry = AuditEntry(
        user_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type,
        entity_key=entity_key,
        changes=changes,
    )
    session.add(entry)
    return entry
