"""FastAPI dependencies: DB session and active rules loader."""
from __future__ import annotations

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PromotionRule as PromotionRuleRow
from app.db.session import get_db  # noqa: F401 — re-exported for routes
from app.domain.rules import parse_rule
from app.engine.compiler import CompiledRule, compile_rule


def get_active_rules(db: Session = Depends(get_db)) -> list[CompiledRule]:
    """
    Load all enabled PromotionRules from DB, compile, and return.
    Invalid rule configs are silently skipped.
    """
    rows = db.execute(
        select(PromotionRuleRow).where(PromotionRuleRow.enabled.is_(True))
    ).scalars().all()
    result: list[CompiledRule] = []
    for row in rows:
        try:
            data = {"rule_id": row.rule_id, "type": row.rule_type, **row.config}
            result.append(compile_rule(parse_rule(data)))
        except Exception:
            pass
    return result
