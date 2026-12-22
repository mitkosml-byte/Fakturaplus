"""„Моите пари“: each person's own money, worked out from what they enter
and what their work already knows (routers/my_money). Plain arithmetic, no
AI: the period from pay to pay, what is free to spend until the next pay and
per day, the pace, the envelopes with what is carried over, the goals, the
yearly costs in monthly parts, and which short lesson fits now.

The ideas come from the best pocket tools and the research behind them: one
number of what is free until the pay (PocketGuard's "Leftover"); the period
from pay to pay, not the calendar month (Emma); every euro a job and the big
yearly costs in monthly parts (YNAB); envelopes for the everyday
(Goodbudget); named, separate pots save more (Soman & Cheema 2011); and a
lesson at the moment it helps, since what is taught fades (Fernandes, Lynch
& Netemeyer 2014)."""
from __future__ import annotations

import calendar
import uuid
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

# "bills" are set aside whole - that money is spoken for; the others are
# limits to spend within. A person can add their own.
DEFAULT_ENVELOPES: List[Dict[str, Any]] = [
    {"key": "food", "kind": "daily", "limit": 0.0},
    {"key": "bills", "kind": "bills", "limit": 0.0},
    {"key": "transport", "kind": "daily", "limit": 0.0},
    {"key": "home", "kind": "daily", "limit": 0.0},
    {"key": "kids", "kind": "daily", "limit": 0.0},
    {"key": "health", "kind": "daily", "limit": 0.0},
    {"key": "credit", "kind": "bills", "limit": 0.0},
    {"key": "me", "kind": "daily", "limit": 0.0},
    {"key": "gifts", "kind": "daily", "limit": 0.0},
]

# The yearly costs most households in Bulgaria have, with the month they
# usually come in (None: the person's own - insurance, the vignette...).
# Easter's month is worked out for the year (EASTER_KEY).
YEARLY_KEYS: List[Tuple[str, Optional[int]]] = [
    ("christmas", 12), ("easter", None), ("name_days", None), ("school", 9), ("local_taxes", 4),
    ("car_insurance", None), ("car_inspection", None), ("vignette", None), ("heating", 10), ("vacation", 7),
]
EASTER_KEY = "easter"

LESSONS = ("start", "envelopes", "cushion", "payday", "yearly", "credit", "pace", "small_wins")

# Spending within a tenth of what was planned by today is on pace - judged
# from the third day of the period: one purchase on payday is not a pace.
PACE_MARGIN = 0.10
PACE_FROM_DAY = 3


def money(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def default_plan() -> Dict[str, Any]:
    return {
        "income": None, "pay_day": None,
        "envelopes": [dict(e) for e in DEFAULT_ENVELOPES],
        "yearly": [],
        "goals": [{"id": "cushion", "kind": "cushion", "name": None, "target": 0.0, "monthly": 0.0}],
        "lessons_seen": [],
    }


def new_goal_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------- the period

def _on(year: int, month: int, day: int) -> date:
    """The day in that month - the 31st is the last day of a shorter one."""
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _months(year: int, month: int, by: int) -> Tuple[int, int]:
    index = year * 12 + (month - 1) + by
    return index // 12, index % 12 + 1


def pay_cycle(today: date, pay_day: Optional[int]) -> Tuple[date, date]:
    """From the last pay day to the day before the next; without a pay day,
    the calendar month."""
    if not pay_day:
        return today.replace(day=1), _on(today.year, today.month, 31)
    this = _on(today.year, today.month, pay_day)
    if today >= this:
        year, month = _months(today.year, today.month, 1)
        return this, _on(year, month, pay_day) - timedelta(days=1)
    year, month = _months(today.year, today.month, -1)
    return _on(year, month, pay_day), this - timedelta(days=1)


def cycle_before(start: date, pay_day: Optional[int]) -> Tuple[date, date]:
    return pay_cycle(start - timedelta(days=1), pay_day)


# ---------------------------------------------------------------- the numbers

def yearly_monthly(plan: Dict[str, Any]) -> float:
    return money(sum(money(item.get("amount")) for item in plan.get("yearly") or []) / 12)


def _spent_by_envelope(entries: Iterable[Dict[str, Any]]) -> Dict[str, float]:
    spent: Dict[str, float] = {}
    for entry in entries:
        if entry.get("kind") == "spend":
            key = entry.get("envelope") or "other"
            spent[key] = spent.get(key, 0.0) + money(entry.get("amount"))
    return spent


def summarize(
    plan: Dict[str, Any], entries: List[Dict[str, Any]], start: date, end: date, today: date,
    income_from_work: Optional[float] = None, previous_entries: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """What is free until the next pay, per day, and the pace; each envelope
    with its limit, what was carried over and what is left."""
    days_total = (end - start).days + 1
    days_left = max((end - today).days + 1, 1)
    elapsed = min(max((today - start).days + 1, 1), days_total)
    envelopes = plan.get("envelopes") or []
    kind_of = {e["key"]: e.get("kind", "daily") for e in envelopes}

    spent = _spent_by_envelope(entries)
    extra_income = money(sum(money(e.get("amount")) for e in entries if e.get("kind") == "income"))
    saved = money(sum(money(e.get("amount")) for e in entries if e.get("kind") == "save"))
    own_income = plan.get("income")
    base_income = money(own_income if own_income is not None else (income_from_work or 0))
    income = money(base_income + extra_income)

    set_aside_plan = money(yearly_monthly(plan) + sum(money(g.get("monthly")) for g in plan.get("goals") or []))
    set_aside = max(set_aside_plan, saved)
    bills_limit = money(sum(money(e.get("limit")) for e in envelopes if e.get("kind") == "bills"))
    bills_spent = money(sum(v for k, v in spent.items() if kind_of.get(k) == "bills"))
    bills = max(bills_limit, bills_spent)
    daily_spent = money(sum(v for k, v in spent.items() if kind_of.get(k) != "bills"))

    # What the everyday envelopes did not use last period is still there -
    # when the person kept track of it (else nothing is known of it).
    before = _spent_by_envelope(previous_entries or [])
    carried_by: Dict[str, float] = {}
    if previous_entries:
        for e in envelopes:
            if e.get("kind") != "bills" and money(e.get("limit")) > 0:
                carried_by[e["key"]] = money(max(money(e.get("limit")) - before.get(e["key"], 0.0), 0.0))
    carried = money(sum(carried_by.values()))

    left = money(income + carried - set_aside - bills - daily_spent)
    per_day = money(left / days_left) if left > 0 else 0.0

    free_for_days = income + carried - set_aside_plan - bills_limit
    pace = None
    if base_income > 0 and free_for_days > 0 and elapsed >= PACE_FROM_DAY:
        expected = free_for_days * elapsed / days_total
        if daily_spent > expected * (1 + PACE_MARGIN):
            pace = "fast"
        elif daily_spent < expected * (1 - PACE_MARGIN):
            pace = "slow"
        else:
            pace = "even"

    rows = []
    for e in envelopes:
        limit = money(e.get("limit"))
        carry = carried_by.get(e["key"], 0.0)
        used = money(spent.get(e["key"], 0.0))
        rows.append({
            "key": e["key"], "name": e.get("name"), "kind": e.get("kind", "daily"), "limit": limit,
            "carried": carry, "spent": used, "left": money(limit + carry - used),
        })
    if spent.get("other"):
        rows.append({"key": "other", "name": None, "kind": "daily", "limit": 0.0, "carried": 0.0,
                     "spent": money(spent["other"]), "left": money(-spent["other"])})
    return {
        "income": income, "base_income": base_income, "extra_income": extra_income,
        "income_source": "own" if own_income is not None else ("work" if income_from_work else None),
        "set_aside": money(set_aside), "set_aside_plan": set_aside_plan, "saved": saved,
        "bills": money(bills), "spent": daily_spent, "carried": carried,
        "left": left, "per_day": per_day, "days_left": days_left, "days_total": days_total,
        "pace": pace, "envelopes": rows,
    }


def goals_with_progress(plan: Dict[str, Any], all_entries: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    saved: Dict[str, float] = {}
    for entry in all_entries:
        if entry.get("kind") == "save" and entry.get("goal"):
            saved[entry["goal"]] = saved.get(entry["goal"], 0.0) + money(entry.get("amount"))
    return [{**goal, "saved": money(saved.get(goal["id"], 0.0))} for goal in plan.get("goals") or []]


def cushion_steps(plan: Dict[str, Any], base_income: float) -> List[float]:
    """The safety cushion: first one month's pay, then three months of what
    the household spends (its envelopes, or the pay when none are set)."""
    month_costs = money(sum(money(e.get("limit")) for e in plan.get("envelopes") or [])) or base_income
    return [money(base_income), money(3 * month_costs)]


def yearly_view(plan: Dict[str, Any], today: date, easter_month: int) -> Dict[str, Any]:
    items = []
    for item in plan.get("yearly") or []:
        month = item.get("month") or (easter_month if item.get("key") == EASTER_KEY else None)
        items.append({**item, "month": month, "monthly": money(money(item.get("amount")) / 12)})
    return {
        "items": items, "monthly": yearly_monthly(plan),
        "this_month": [i["key"] for i in items if i.get("month") == today.month and money(i.get("amount")) > 0],
    }


def lesson_now(plan: Dict[str, Any], summary: Dict[str, Any], goals: List[Dict[str, Any]], today: date, start: date) -> Optional[str]:
    """The one lesson that fits this moment and was not read yet."""
    seen = set(plan.get("lessons_seen") or [])
    fits: List[str] = []
    if not summary.get("base_income"):
        fits.append("start")
    if not any(money(e.get("limit")) > 0 for e in plan.get("envelopes") or []):
        fits.append("envelopes")
    cushion = next((g for g in goals if g.get("kind") == "cushion"), None)
    if not cushion or money(cushion.get("saved")) < max(money(cushion.get("target")), 0.01):
        fits.append("cushion")
    if (today - start).days < 3:
        fits.append("payday")
    if today.month in (10, 11) or not plan.get("yearly"):
        fits.append("yearly")
    credit = next((e for e in summary.get("envelopes") or [] if e["key"] == "credit"), None)
    if credit and (credit["limit"] > 0 or credit["spent"] > 0):
        fits.append("credit")
    if summary.get("pace") == "fast":
        fits.append("pace")
    fits.append("small_wins")
    return next((key for key in fits if key not in seen), None)
