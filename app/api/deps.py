"""FastAPI dependencies: DB session and active rules loader."""
from __future__ import annotations

import threading
from dataclasses import dataclass

from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import PromotionRule as PromotionRuleRow
from app.db.session import get_db  # noqa: F401 — re-exported for routes
from app.domain.rules import parse_rule
from app.engine.compiler import CompiledRule, compile_rule
from app.engine.index import RuleIndex


@dataclass
class RuleSnapshot:
    version: int
    rules: list[CompiledRule]
    index: RuleIndex


# Per-process cache: one cheap SELECT max(version) per request;
# full DB fetch + compile only when rule_version changes.
_snapshot: RuleSnapshot | None = None
_snapshot_lock = threading.Lock()


def _load_snapshot(db: Session, version: int) -> RuleSnapshot:
    rows = db.execute(
        select(PromotionRuleRow).where(
            PromotionRuleRow.enabled.is_(True),
            PromotionRuleRow.rule_version == version,
        )
    ).scalars().all()
    rules: list[CompiledRule] = []
    for row in rows:
        try:
            data = {"rule_id": row.rule_id, "type": row.rule_type, **row.config}
            rules.append(compile_rule(parse_rule(data)))
        except Exception:
            pass
    return RuleSnapshot(version=version, rules=rules, index=RuleIndex(rules))


def _current_snapshot(db: Session) -> RuleSnapshot:
    """Core: check version, return cached snapshot or reload from DB."""
    global _snapshot

    max_version: int = db.execute(
        select(func.max(PromotionRuleRow.rule_version))
    ).scalar() or 1

    snap = _snapshot
    if snap is not None and snap.version == max_version:
        return snap

    new_snap = _load_snapshot(db, max_version)
    with _snapshot_lock:
        _snapshot = new_snap
    return new_snap


def get_rule_snapshot(db: Session = Depends(get_db)) -> RuleSnapshot:
    """
    FastAPI dependency: returns RuleSnapshot (rules + RuleIndex) for current version.
    One SELECT max(version) per request; full reload only on version change.
    """
    return _current_snapshot(db)


def get_active_rules(db: Session = Depends(get_db)) -> list[CompiledRule]:
    """Backward-compatible dependency: return the CompiledRule list."""
    return _current_snapshot(db).rules
