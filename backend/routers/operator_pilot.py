"""The pilot in the panel: its places and whether registration needs a code,
the codes handed out for each channel, and how the pilot goes against the
thresholds the board set - green, yellow or red, or "too early" while too
few companies are far enough in to tell.

The thresholds:
- activation: 60% put in 10+ documents in their first 2 weeks;
- retention: 50% work in the program every week of their third month;
- AI cost: up to 1.50 EUR a month for each company that works in it;
- early signal: 40% say "yes, for 5.90 EUR" in the sixth week;
- founders: 30% of the companies whose pilot is over become founders.
Yellow reaches down to half of each share - the board's own band for the
founders (15-30%). The AI cost is red when, with every place taken, it
would go past the monthly AI budget; yellow above 1.50 EUR until then.

Counts, dates and channels only, and the answer of the sixth week with any
note a company left for us - never what is in a company. The payments for
the founders' plan, and the refunds and disputes Stripe tells of, are shown
with the company's name, its amount and date, for the owner of the program
to settle a refund by hand; and here read-only after the pilot is switched
on or off (services/plans)."""
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import server
from server import User, limiter
from routers.operator import AI_BUDGET_EUR, ALL, DOCUMENT_COLLECTIONS, EUR_PER_USD, _utc, call_cost_usd, require_operator
from services import ai_pause, pilot, plans

router = APIRouter(prefix="/api/operator/pilot")

ACTIVATION_DOCUMENTS = 10
ACTIVATION_DAYS = 14
# The third month, in days since joining: four whole weeks.
MONTH3_WEEKS: Tuple[Tuple[int, int], ...] = ((61, 68), (68, 75), (75, 82), (82, 89))
AI_COST_DAYS = 30

ACTIVATION_SHARE = 0.60
RETENTION_SHARE = 0.50
AI_COST_EUR = 1.50
EARLY_YES_SHARE = 0.40
FOUNDERS_SHARE = 0.30


def share_status(value: Optional[float], target: float) -> str:
    if value is None:
        return "early"
    if value >= target:
        return "green"
    return "yellow" if value >= target / 2 else "red"


def cost_status(per_company: Optional[float], places: int) -> str:
    if per_company is None:
        return "early"
    if per_company * max(places, 1) > AI_BUDGET_EUR:
        return "red"
    return "green" if per_company <= AI_COST_EUR else "yellow"


async def _work_by_day(ids: List[str], since: datetime) -> Tuple[Dict[str, Dict[date, int]], Dict[str, Set[date]]]:
    """By company and day (UTC): the documents put in, and every day any
    work was done - a document or a recorded action."""
    documents: Dict[str, Dict[date, int]] = defaultdict(lambda: defaultdict(int))
    worked: Dict[str, Set[date]] = defaultdict(set)
    for collection in DOCUMENT_COLLECTIONS + ("audit_logs",):
        rows = await server.db[collection].aggregate([
            {"$match": {"company_id": {"$in": ids}, "created_at": {"$gte": since}}},
            {"$group": {
                "_id": {"c": "$company_id", "d": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}}},
                "n": {"$sum": 1},
            }},
        ]).to_list(ALL)
        for row in rows:
            key = row.get("_id") or {}
            company_id, day_text = key.get("c"), key.get("d")
            if not company_id or not day_text:
                continue
            day = date.fromisoformat(day_text)
            worked[company_id].add(day)
            if collection != "audit_logs":
                documents[company_id][day] += int(row.get("n") or 0)
    return documents, worked


def _company_row(member: Dict[str, Any], name: str, documents: Dict[date, int], worked: Set[date], now: datetime) -> Dict[str, Any]:
    joined = _utc(member.get("joined_at")) or now
    until = _utc(member.get("until"))
    joined_day, today = joined.date(), now.date()
    age = (now - joined).days
    first_weeks = sum(n for day, n in documents.items() if 0 <= (day - joined_day).days < ACTIVATION_DAYS)
    activated = first_weeks >= ACTIVATION_DOCUMENTS
    weeks_done = [week for week in MONTH3_WEEKS if age >= week[1]]
    answer = member.get("answer") or {}
    return {
        "company_id": member["company_id"],
        "name": name,
        "channel": member.get("channel") or "",
        "joined_at": joined,
        "until": until,
        "days_in": age,
        "documents_first_weeks": first_weeks,
        "activated": activated,
        # Activation is known once it happened, or once the two weeks are over.
        "activation_known": activated or age >= ACTIVATION_DAYS,
        "active_week": any(0 <= (today - day).days < 7 for day in worked),
        "active_month": any(0 <= (today - day).days < AI_COST_DAYS for day in worked),
        "month3_weeks_done": len(weeks_done),
        "retained": bool(weeks_done) and all(
            any(start <= (day - joined_day).days < end for day in worked) for start, end in weeks_done
        ),
        "asked": age >= pilot.QUESTION_FROM_DAY,
        "ended": until is not None and now >= until,
        "founder": bool(member.get("founder")),
        "answer": answer.get("value"),
        "answer_note": answer.get("note"),
        "answered_at": _utc(answer.get("at")),
    }


def _share(part: int, whole: int) -> Optional[float]:
    return part / whole if whole else None


async def build_report(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    settings = await pilot.get_settings(server.db)
    members = await server.db.pilot_members.find({}, {"_id": 0}).to_list(ALL)
    ids = [m["company_id"] for m in members if m.get("company_id")]
    names = {
        c["id"]: c.get("name") or ""
        for c in await server.db.companies.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1}).to_list(ALL)
    }
    # A place whose company is gone does not count.
    members = [m for m in members if m.get("company_id") in names]
    ids = [m["company_id"] for m in members]

    since = min((_utc(m.get("joined_at")) or now for m in members), default=now) - timedelta(days=1)
    documents, worked = await _work_by_day(ids, since)
    rows = [_company_row(m, names[m["company_id"]], documents.get(m["company_id"], {}), worked.get(m["company_id"], set()), now)
            for m in members]
    paid = {
        p["company_id"]: _utc(p.get("paid_until"))
        for p in await server.db.company_plans.find({"company_id": {"$in": ids}}, {"_id": 0, "company_id": 1, "paid_until": 1}).to_list(ALL)
    }
    for row in rows:
        row["paid_until"] = paid.get(row["company_id"])
    rows.sort(key=lambda r: r["joined_at"], reverse=True)

    # AI: what the pilot's companies cost in the last 30 days, for each one
    # that worked in the program in that time.
    ai_since = now - timedelta(days=AI_COST_DAYS)
    entries = await server.db.ai_usage_log.find(
        {"company_id": {"$in": ids}, "created_at": {"$gte": ai_since}},
        {"_id": 0, "model": 1, "input_tokens": 1, "output_tokens": 1,
         "cache_creation_input_tokens": 1, "cache_read_input_tokens": 1},
    ).to_list(ALL)
    ai_cost = sum(call_cost_usd(entry) for entry in entries) * EUR_PER_USD
    working = sum(1 for r in rows if r["active_month"])
    per_company = ai_cost / working if working else None

    known = [r for r in rows if r["activation_known"]]
    in_month3 = [r for r in rows if r["month3_weeks_done"]]
    asked = [r for r in rows if r["asked"]]
    ended = [r for r in rows if r["ended"]]
    thresholds = [
        {"key": "activation", "value": _share(sum(r["activated"] for r in known), len(known)),
         "basis": len(known), "target": ACTIVATION_SHARE,
         "status": share_status(_share(sum(r["activated"] for r in known), len(known)), ACTIVATION_SHARE)},
        {"key": "retention", "value": _share(sum(r["retained"] for r in in_month3), len(in_month3)),
         "basis": len(in_month3), "target": RETENTION_SHARE,
         "status": share_status(_share(sum(r["retained"] for r in in_month3), len(in_month3)), RETENTION_SHARE)},
        {"key": "ai_cost", "value": round(per_company, 2) if per_company is not None else None,
         "basis": working, "target": AI_COST_EUR, "cost_eur": round(ai_cost, 2),
         "red_above": round(AI_BUDGET_EUR / max(settings["places"], 1), 2),
         "status": cost_status(per_company, settings["places"])},
        {"key": "early_yes", "value": _share(sum(r["answer"] == "yes" for r in asked), len(asked)),
         "basis": len(asked), "target": EARLY_YES_SHARE,
         "status": share_status(_share(sum(r["answer"] == "yes" for r in asked), len(asked)), EARLY_YES_SHARE)},
        # Of the companies whose pilot is over: the ones that became founders -
        # "later" while the payments are not open, when none could.
        {"key": "founders", "value": _share(sum(r["founder"] for r in ended), len(ended)),
         "basis": len(ended), "target": FOUNDERS_SHARE,
         "status": share_status(_share(sum(r["founder"] for r in ended), len(ended)), FOUNDERS_SHARE)
         if server.BILLING_ENABLED else "later"},
    ]

    codes = await server.db.pilot_codes.find({}, {"_id": 0}).sort("created_at", -1).to_list(ALL)
    funnel: Dict[str, Dict[str, Any]] = {}

    def channel_row(channel: str) -> Dict[str, Any]:
        return funnel.setdefault(channel, {
            "channel": channel, "codes": 0, "registered": 0, "activated": 0, "first_weeks": 0,
            "active_week": 0, "retained": 0, "yes": 0, "maybe": 0, "no": 0, "founders": 0,
        })

    for code in codes:
        channel_row(code.get("channel") or "")["codes"] += 1
    for r in rows:
        row = channel_row(r["channel"])
        row["registered"] += 1
        row["activated"] += int(r["activated"])
        row["first_weeks"] += int(not r["activation_known"])
        row["active_week"] += int(r["active_week"])
        row["retained"] += int(r["retained"])
        row["founders"] += int(r["founder"])
        if r["answer"] in pilot.ANSWERS:
            row[r["answer"]] += 1
    channels = sorted(funnel.values(), key=lambda row: (-row["registered"], row["channel"]))
    total = {key: sum(row[key] for row in channels) for key in (
        "codes", "registered", "activated", "first_weeks", "active_week", "retained", "yes", "maybe", "no", "founders")}

    joined = len(rows)
    return {
        "plans": {
            "read_only_after_pilot": await plans.read_only_switch(server.db),
            "founders": sum(r["founder"] for r in rows),
            "ended": len(ended),
            "lapsed": sum(r["ended"] and not (r["paid_until"] and r["paid_until"] > now) for r in rows),
        },
        "payments": await _payments(),
        "settings": {**settings, "joined": joined, "free": max(0, settings["places"] - joined)},
        "ai_pause": await ai_pause.describe(server.db),
        "terms": {"months": pilot.PILOT_MONTHS, "credits": pilot.PILOT_CREDITS,
                  "price_eur": pilot.FOUNDER_PRICE_EUR, "founder_months": pilot.FOUNDER_MONTHS},
        "thresholds": thresholds,
        "funnel": {"channels": channels, "total": {"channel": "", **total}},
        "companies": rows,
        "codes": [{**code, "link": f"{server.FRONTEND_URL}/login?code={code['code']}"} for code in codes],
    }


async def _payments() -> Dict[str, Any]:
    """The founders' payments, newest first, and the refunds and disputes -
    the ones still to settle first."""
    purchases = await plans.purchases_for_panel(server.db)
    events = await server.db.billing_events.find(
        {}, {"_id": 0, "id": 1, "kind": 1, "company_id": 1, "amount_eur": 1, "description": 1,
             "delta": 1, "at": 1, "settled": 1, "outcome": 1},
    ).sort("at", -1).to_list(100)
    events.sort(key=lambda e: bool(e.get("settled")))
    ids = list({row.get("company_id") for row in purchases + events if row.get("company_id")})
    names = {
        c["id"]: c.get("name") or ""
        for c in await server.db.companies.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1}).to_list(ALL)
    }
    for row in purchases + events:
        row["name"] = names.get(row.get("company_id") or "", "")
        row["at"] = _utc(row.get("at"))
    return {"purchases": purchases, "events": events}


async def _log(operator: User, what: str, details: Dict[str, Any]) -> None:
    await server.db.operator_actions.insert_one({
        "id": str(uuid.uuid4()), "at": datetime.now(timezone.utc), "kind": "pilot",
        "operator_email": operator.email, "what": what, **details,
    })


@router.get("")
@limiter.limit("30/minute")
async def operator_pilot(request: Request, operator: User = Depends(require_operator)) -> Dict[str, Any]:
    return await build_report()


class PilotSettingsChange(BaseModel):
    invite_only: Optional[bool] = None
    places: Optional[int] = Field(default=None, ge=1, le=1000)


@router.put("/settings")
@limiter.limit("30/minute")
async def operator_pilot_settings(
    request: Request, change: PilotSettingsChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """Registration open or by invitation only, and the pilot's places."""
    if change.invite_only is None and change.places is None:
        raise HTTPException(status_code=400, detail="Няма какво да се промени.")
    before = await pilot.get_settings(server.db)
    after = await pilot.update_settings(server.db, change.invite_only, change.places)
    await _log(operator, "settings", {"before": before, "after": after})
    return after


class AiPauseChange(BaseModel):
    paused: Optional[bool] = None
    reason: Optional[str] = Field(default=None, max_length=200)
    auto: Optional[bool] = None


@router.put("/ai-pause")
@limiter.limit("30/minute")
async def operator_ai_pause(
    request: Request, change: AiPauseChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """AI paused for the pilot's companies, or let run again; and whether
    it pauses by itself near the month's budget."""
    if change.paused is None and change.auto is None:
        raise HTTPException(status_code=400, detail="Няма какво да се промени.")
    reason = " ".join((change.reason or "").split())
    if change.paused and len(reason) < 3:
        raise HTTPException(status_code=400, detail="Напишете защо спирате AI.")
    await ai_pause.set_state(server.db, paused=change.paused, reason=reason or None, auto=change.auto, by=operator.email)
    what = []
    if change.paused is not None:
        what.append("ai_paused" if change.paused else "ai_resumed")
    if change.auto is not None:
        what.append("auto_pause_on" if change.auto else "auto_pause_off")
    state = await ai_pause.describe(server.db)
    await _log(operator, ",".join(what), {"reason": reason or None, "state": {k: state[k] for k in ("paused", "auto", "in_effect")}})
    return state


class PilotCodeNew(BaseModel):
    channel: str = Field(min_length=2, max_length=80)
    uses: int = Field(ge=1, le=500)


@router.post("/codes")
@limiter.limit("30/minute")
async def operator_pilot_new_code(
    request: Request, body: PilotCodeNew, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """A code for one channel - an accountant, a group, your own circle - and
    how many companies it may bring."""
    channel = " ".join(body.channel.split())
    if len(channel) < 2:
        raise HTTPException(status_code=400, detail="Напишете откъде идват фирмите с този код.")
    code = await pilot.create_code(server.db, channel, body.uses, operator.email)
    await _log(operator, "code", {"code": code["code"], "channel": channel, "uses": body.uses})
    return {**code, "link": f"{server.FRONTEND_URL}/login?code={code['code']}"}


class PilotCodeChange(BaseModel):
    active: bool


@router.put("/codes/{code_id}")
@limiter.limit("30/minute")
async def operator_pilot_code(
    request: Request, code_id: str, change: PilotCodeChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """A code stopped, or let work again."""
    code = await pilot.set_code_active(server.db, code_id, change.active)
    if not code:
        raise HTTPException(status_code=404, detail="Кодът не е намерен.")
    await _log(operator, "resumed" if change.active else "stopped", {"code": code["code"]})
    return {**code, "link": f"{server.FRONTEND_URL}/login?code={code['code']}"}


class PlansChange(BaseModel):
    read_only_after_pilot: bool


@router.put("/plans")
@limiter.limit("30/minute")
async def operator_plans(
    request: Request, change: PlansChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """Read-only after the pilot for a company with no plan: on or off."""
    await plans.set_read_only_switch(server.db, change.read_only_after_pilot, operator.email)
    await _log(operator, "read_only_on" if change.read_only_after_pilot else "read_only_off", {})
    return {"read_only_after_pilot": await plans.read_only_switch(server.db)}


class BillingEventChange(BaseModel):
    settled: bool


@router.put("/billing-events/{event_id}")
@limiter.limit("30/minute")
async def operator_billing_event(
    request: Request, event_id: str, change: BillingEventChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """A refund or dispute marked settled by hand - or not yet."""
    result = await server.db.billing_events.update_one(
        {"id": event_id},
        {"$set": {"settled": change.settled, "settled_at": datetime.now(timezone.utc) if change.settled else None,
                  "settled_by": operator.email if change.settled else None}},
    )
    if not result.matched_count:
        raise HTTPException(status_code=404, detail="Плащането не е намерено.")
    await _log(operator, "settled" if change.settled else "unsettled", {"billing_event": event_id})
    return {"id": event_id, "settled": change.settled}
