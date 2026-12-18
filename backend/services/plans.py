"""The founders' plan after the pilot, and read-only without a plan.

The board's offer to the pilot's companies, as the pilot agreement puts it
to them: "Основател" - PILOT_CREDITS AI credits a month at the smaller
plan's price, FOUNDER_PRICE_EUR a month, for FOUNDER_MONTHS months. Paid at
once for 3 or 12 months, with no subscription and nothing renewed by
itself; the money for the first paid month back if they are not happy (by
hand, from Stripe - the refund is kept for the owner of the program). It
can be bought from the pilot's start until FOUNDER_MONTHS months after its
end, up to FOUNDER_MONTHS months in all; a month bought before the pilot is
over starts when it ends.

Without a plan once the pilot is over, a company is read-only: everything
is seen and can be downloaded, nothing new is put in, and no AI. With a
plan it goes on from where it stopped. Read-only waits on the owner of the
program's switch (READ_ONLY_SETTINGS_ID), off until the payments and the
lawyer are ready: off, a company whose pilot is over goes on as in the
pilot. A company outside the pilot is never read-only here.

A payment comes from Stripe's verified message only, and counts once
however often the message comes: the plan keeps the payments it holds and
takes a new one in the same atomic step as its months."""
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from services.pilot import (
    BY_PROGRAM, FOUNDER_MONTHS, FOUNDER_PRICE_EUR, PILOT_CREDITS, _utc, local_date_text, months_later,
)

FOUNDER_OPTIONS = (3, 12)
READ_ONLY_SETTINGS_ID = "plans"

READ_ONLY = (
    "Акаунтът е само за четене: всичко се вижда и може да се изтегли, но не се въвеждат нови данни и няма AI. "
    "Изберете план, за да продължите оттам, където сте спрели."
)
FOUNDER_ONLY_PILOT = "Планът „Основател“ е за фирмите от пилота."
FOUNDER_CLOSED = "Офертата „Основател“ вече не е отворена за тази фирма."
FOUNDER_TOO_LONG = "Цената за основатели важи за 12 месеца общо - изберете по-кратък срок."

# What stays open while a company is read-only: the person's own account,
# choosing a plan, the pilot's question, moving to or leaving a company,
# their own settings, a copy of the data, word to us, and stopping a
# monthly reload. Never a new entry and never AI.
_OPEN_PREFIXES = ("/api/auth/", "/api/plans/", "/api/pilot/", "/api/operator/", "/api/webhooks/")
_OPEN_PATHS = frozenset({
    "/api/companies/switch", "/api/company/leave", "/api/invitations/accept",
    "/api/notifications/settings", "/api/push/subscribe", "/api/push/unsubscribe",
    "/api/backup/create", "/api/accountant-pack/send", "/api/feedback",
    "/api/proactive/signals/state", "/api/scan-credits/auto-reload",
    # The app's own error reports keep naming the company.
    "/api/client-errors",
})
_OPEN_PATTERN = re.compile(r"^/api/messages/[^/]+/read$")


def open_in_read_only(path: str) -> bool:
    return path.startswith(_OPEN_PREFIXES) or path in _OPEN_PATHS or bool(_OPEN_PATTERN.match(path))


def founder_price_eur(months: int) -> float:
    return round(FOUNDER_PRICE_EUR * months, 2)


# ---------- the owner of the program's switch ----------

async def read_only_switch(db) -> bool:
    doc = await db.app_settings.find_one({"_id": READ_ONLY_SETTINGS_ID}, {"read_only_after_pilot": 1})
    return bool((doc or {}).get("read_only_after_pilot"))


async def set_read_only_switch(db, on: bool, by: str) -> None:
    await db.app_settings.update_one(
        {"_id": READ_ONLY_SETTINGS_ID},
        {"$set": {"read_only_after_pilot": on, "changed_at": datetime.now(timezone.utc), "changed_by": by}},
        upsert=True,
    )


# ---------- a company's plan ----------

def _offer(member: Optional[Dict[str, Any]], plan: Optional[Dict[str, Any]], now: datetime) -> Dict[str, Any]:
    pilot_until = _utc((member or {}).get("until"))
    bought = int((plan or {}).get("months_bought") or 0)
    left = max(0, FOUNDER_MONTHS - bought)
    window_end = months_later(pilot_until, FOUNDER_MONTHS) if pilot_until else None
    is_open = bool(member) and window_end is not None and now < window_end and left > 0
    return {
        "open": is_open,
        "price_eur": FOUNDER_PRICE_EUR,
        "credits": PILOT_CREDITS,
        "months_left": left,
        "until": window_end,
        "options": [
            {"months": months, "price_eur": founder_price_eur(months)}
            for months in FOUNDER_OPTIONS if is_open and months <= left
        ],
    }


def _lapsed(member: Optional[Dict[str, Any]], plan: Optional[Dict[str, Any]], now: datetime) -> bool:
    """The pilot is over and no paid month holds now."""
    pilot_until = _utc((member or {}).get("until"))
    if not member or pilot_until is None or now < pilot_until:
        return False
    paid_until = _utc((plan or {}).get("paid_until"))
    return paid_until is None or now >= paid_until


async def status_for(db, company_id: Optional[str], now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    member = await db.pilot_members.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    plan = await db.company_plans.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    lapsed = _lapsed(member, plan, now)
    paid_until = _utc((plan or {}).get("paid_until"))
    pilot_until = _utc((member or {}).get("until"))
    return {
        "in_pilot": bool(member),
        "pilot_until": pilot_until,
        "pilot_days_left": max(0, (pilot_until - now).days) if pilot_until and now < pilot_until else 0,
        "plan": "founder" if paid_until else None,
        "paid_until": paid_until,
        "lapsed": lapsed,
        "read_only": lapsed and await read_only_switch(db),
        "founder": _offer(member, plan, now),
    }


async def read_only_for(db, company_id: Optional[str], now: Optional[datetime] = None) -> bool:
    """Whether this company is read-only now: only with the switch on."""
    if not company_id or not await read_only_switch(db):
        return False
    now = now or datetime.now(timezone.utc)
    member = await db.pilot_members.find_one({"company_id": company_id}, {"_id": 0, "until": 1})
    if not member:
        return False
    plan = await db.company_plans.find_one({"company_id": company_id}, {"_id": 0, "paid_until": 1})
    return _lapsed(member, plan, now)


class PlanRefused(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.message = message
        self.status = status


async def check_founder_purchase(db, company_id: Optional[str], months: int, now: Optional[datetime] = None) -> float:
    """The price of these months for this company, or PlanRefused."""
    now = now or datetime.now(timezone.utc)
    member = await db.pilot_members.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    if not member:
        raise PlanRefused(FOUNDER_ONLY_PILOT, 403)
    plan = await db.company_plans.find_one({"company_id": company_id}, {"_id": 0})
    offer = _offer(member, plan, now)
    if not offer["open"]:
        raise PlanRefused(FOUNDER_CLOSED)
    if months > offer["months_left"]:
        raise PlanRefused(FOUNDER_TOO_LONG)
    return founder_price_eur(months)


async def apply_founder_payment(
    db, credits, company_id: str, months: int, price_eur: float, payment_reference: str,
    payment_intent: Optional[str] = None, user_id: str = "", user_name: str = "",
    now: Optional[datetime] = None,
) -> bool:
    """A founders' payment Stripe confirmed: its months on the plan (from
    the pilot's end, or from where the paid months end), the company a
    founder, its credits a month kept. Once per payment; returns whether
    the months were added now."""
    now = now or datetime.now(timezone.utc)
    await db.plan_purchases.update_one(
        {"payment_reference": payment_reference},
        {"$setOnInsert": {
            "id": str(uuid.uuid4()), "company_id": company_id, "plan": "founder", "months": months,
            "price_eur": price_eur, "payment_reference": payment_reference, "payment_intent": payment_intent,
            "user_id": user_id, "user_name": user_name, "at": now,
        }},
        upsert=True,
    )
    await db.company_plans.update_one(
        {"company_id": company_id},
        {"$setOnInsert": {"company_id": company_id, "plan": "founder", "paid_until": None,
                          "months_bought": 0, "payments": [], "since": now}},
        upsert=True,
    )
    member = await db.pilot_members.find_one({"company_id": company_id}, {"_id": 0, "until": 1})
    pilot_until = _utc((member or {}).get("until"))
    added_until: Optional[datetime] = None
    for _ in range(5):
        plan = await db.company_plans.find_one({"company_id": company_id}) or {}
        if payment_reference in (plan.get("payments") or []):
            break
        current = _utc(plan.get("paid_until"))
        start = max(moment for moment in (now, pilot_until, current) if moment is not None)
        until = months_later(start, months)
        # Only over the plan as it was read: two payments at once each count.
        result = await db.company_plans.update_one(
            {"company_id": company_id, "paid_until": plan.get("paid_until"), "payments": {"$ne": payment_reference}},
            {"$set": {"paid_until": until, "plan": "founder", "updated_at": now},
             "$inc": {"months_bought": months}, "$push": {"payments": payment_reference}},
        )
        if result.matched_count:
            added_until = until
            break
    else:
        # Stripe tries again; what is done is safe to do again.
        raise RuntimeError("the plan kept changing while a payment was added")
    await db.pilot_members.update_one(
        {"company_id": company_id, "founder": {"$ne": True}}, {"$set": {"founder": True, "founder_at": now}},
    )
    if added_until is None:
        return False
    await credits.set_monthly(
        company_id, PILOT_CREDITS,
        f"Основател: {PILOT_CREDITS} AI кредита на месец до {local_date_text(added_until)}", BY_PROGRAM,
    )
    return True


async def purchases_for_panel(db, limit: int = 50) -> List[Dict[str, Any]]:
    return await db.plan_purchases.find(
        {}, {"_id": 0, "id": 1, "company_id": 1, "months": 1, "price_eur": 1, "at": 1},
    ).sort("at", -1).to_list(limit)
