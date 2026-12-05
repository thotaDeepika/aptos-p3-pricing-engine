"""FastAPI dependencies: DB session and active rules loader."""
from __future__ import annotations

from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import PromotionRule as PromotionRuleRow
from app.db.session import get_db  # noqa: F401 — re-exported for routes
from app.domain.rules import parse_rule
from app.engine.compiler import CompiledRule, compile_rule


def get_active_rules(db: Session = Depends(get_db)) -> list[CompiledRule]:
    """
    Load enabled PromotionRules at the current (max) rule_version only.
    Old versions remain in DB for replay but are not used for new requests.
    Invalid rule configs are silently skipped.
    """
    max_version = db.execute(
        select(func.max(PromotionRuleRow.rule_version))
    ).scalar() or 1
    rows = db.execute(
        select(PromotionRuleRow).where(
            PromotionRuleRow.enabled.is_(True),
            PromotionRuleRow.rule_version == max_version,
        )
    ).scalars().all()
    result: list[CompiledRule] = []
    for row in rows:
        try:
            data = {"rule_id": row.rule_id, "type": row.rule_type, **row.config}
            result.append(compile_rule(parse_rule(data)))
        except Exception:
            pass
    return result
