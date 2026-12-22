"""The emergency pause of AI for the pilot's companies - the trial ones.

The owner of the program pauses it from the panel, with a reason, and lets
it run again. And by itself, once the month's AI costs reach
AUTO_PAUSE_SHARE of the AI budget, it pauses for them until the month is
over - so trial companies never use up the budget that the console's limit
would then stop for everyone, the owner's own company too. The owner can
turn the automatic pause off.

Paused, a trial company's AI actions are refused before a credit is taken
or the AI is asked, and the program's own AI (the line of the day, the
grouping of items) leaves it out; everything else works, by hand. A company
outside the pilot goes on - the owner's own, and later the founders."""
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from services import ai_cost

AUTO_PAUSE_SHARE = 0.9
PAUSE_ID = "ai_pause"

AI_PAUSED = "AI функциите са временно на пауза за пилотните фирми. Всичко останало работи - въведете данните ръчно."


def _utc(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


async def get_state(db) -> Dict[str, Any]:
    doc = await db.app_settings.find_one({"_id": PAUSE_ID}) or {}
    return {
        "paused": bool(doc.get("paused")),
        "reason": doc.get("reason"),
        "at": _utc(doc.get("at")),
        # On unless the owner turned it off.
        "auto": doc.get("auto") is not False,
    }


async def set_state(db, paused: Optional[bool] = None, reason: Optional[str] = None,
                    auto: Optional[bool] = None, by: Optional[str] = None) -> None:
    change: Dict[str, Any] = {}
    if paused is not None:
        now = datetime.now(timezone.utc)
        change.update(paused=paused, reason=reason if paused else None, at=now if paused else None,
                      by=by if paused else None)
    if auto is not None:
        change["auto"] = auto
    if change:
        await db.app_settings.update_one({"_id": PAUSE_ID}, {"$set": change}, upsert=True)


def auto_limit_eur() -> float:
    return round(AUTO_PAUSE_SHARE * ai_cost.AI_BUDGET_EUR, 2)


async def describe(db) -> Dict[str, Any]:
    """The pause as the panel shows it, with the month's cost read afresh."""
    state = await get_state(db)
    cost = await ai_cost.month_cost_eur(db, fresh=True)
    tripped = state["auto"] and cost >= auto_limit_eur()
    return {
        **state,
        "month_cost_eur": round(cost, 2),
        "budget_eur": ai_cost.AI_BUDGET_EUR,
        "auto_at_eur": auto_limit_eur(),
        "auto_tripped": tripped,
        "in_effect": state["paused"] or tripped,
    }


async def is_trial(db, company_id: str) -> bool:
    """In the pilot, and not a founder (the founders come with payments)."""
    return bool(await db.pilot_members.find_one({"company_id": company_id, "founder": {"$ne": True}}, {"_id": 1}))


async def paused_for(db, company_id: Optional[str]) -> bool:
    """Whether this company's AI waits now."""
    if not company_id:
        return False
    state = await get_state(db)
    if not state["paused"] and not state["auto"]:
        return False
    if not await is_trial(db, company_id):
        return False
    if state["paused"]:
        return True
    return await ai_cost.month_cost_eur(db) >= auto_limit_eur()
