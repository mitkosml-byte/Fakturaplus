"""Пулт на програмата: the program owner's own panel, apart from every
company in it (their own included).

Who may open it: the one person whose email is ADMIN_EMAIL, signed in with
the second step - a session opened before the second step was turned on
does not count.

What it shows is how the program is used, never what is in it: the names
of the companies and how to reach their owner, counts, dates, AI spend and
credits. No invoice, amount, salary, customer or employee leaves through
here. The one thing it changes is a company's AI credits - each change with
a reason, written in the company's own credits history and in the owner's
log of actions.

The panel itself is a small site of its own (operator_panel/), served at
/pult by this same server: not part of the app the companies use, so it
never ships inside a phone's app either.
"""
import calendar
import os
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

import server
from server import User, get_current_user, get_session_token, is_app_admin, limiter
from services import object_storage, push_service
from services.business_calendar import BUSINESS_TZ, now_local
from services.scan_credit_service import FREE_SCANS_PER_MONTH, monthly_free

router = APIRouter(prefix="/api/operator")
panel_router = APIRouter()

# Anthropic's published prices, USD per million tokens: input, output,
# cache write, cache read. Sonnet and Haiku keep Opus's proportions for the
# two cache prices. A model that is not listed is priced as the dearest,
# so the estimate errs towards more, never less.
RATES_USD_PER_MTOK: Dict[str, Tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.0, 20.0, 5.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 2.5, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
DEAREST = RATES_USD_PER_MTOK["claude-opus-5-5"]

# The bill comes in dollars; the panel speaks euros. Both can be set in
# Render without a change in the code.
EUR_PER_USD = float(os.environ.get("OPERATOR_EUR_PER_USD") or 0.86)
AI_BUDGET_EUR = float(os.environ.get("OPERATOR_AI_BUDGET_EUR") or 80)

# Share of the month's AI budget at which the panel turns amber, then red.
WATCH_SHARE = 0.5
ALERT_SHARE = 0.8

# What counts as a document a company entered.
DOCUMENT_COLLECTIONS = ("invoices", "daily_revenue", "expenses", "billing_documents")

ALL = 1_000_000


def call_cost_usd(entry: Dict[str, Any]) -> float:
    """One AI call's price, from the tokens Anthropic reported for it."""
    model = str(entry.get("model") or "")
    rates = next((r for name, r in RATES_USD_PER_MTOK.items() if model.startswith(name)), DEAREST)
    tokens = (
        entry.get("input_tokens") or 0,
        entry.get("output_tokens") or 0,
        entry.get("cache_creation_input_tokens") or 0,
        entry.get("cache_read_input_tokens") or 0,
    )
    return sum(count * rate for count, rate in zip(tokens, rates)) / 1_000_000


def _utc(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _local_day(value: Any) -> Optional[date]:
    moment = _utc(value)
    return moment.astimezone(BUSINESS_TZ).date() if moment else None


def _day_start_utc(day: date) -> datetime:
    """Midnight of a business day (Sofia time), as the moment in UTC."""
    return datetime.combine(day, time(0), tzinfo=BUSINESS_TZ).astimezone(timezone.utc)


def _latest(*moments: Optional[datetime]) -> Optional[datetime]:
    known = [m for m in moments if m is not None]
    return max(known) if known else None


def _refuse(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


async def require_operator(request: Request, current_user: User = Depends(get_current_user)) -> User:
    """The owner of the program, with the second step, in a session opened
    with it - anyone else is turned away before any number is read."""
    if not is_app_admin(current_user.email):
        raise _refuse("not_operator", "Пултът е само за собственика на програмата.")
    user_doc = await server.db.users.find_one({"user_id": current_user.user_id}, {"_id": 0, "two_factor": 1}) or {}
    second = user_doc.get("two_factor") or {}
    if not second.get("method"):
        raise _refuse(
            "operator_two_factor_required",
            "Включете втора стъпка при вход в приложението (Профил → Сигурност) и влезте отново.",
        )
    enabled_at = _utc(second.get("enabled_at"))
    if enabled_at:
        token = await get_session_token(request)
        session = await server.db.user_sessions.find_one({"session_token": token}, {"_id": 0, "created_at": 1}) or {}
        opened = _utc(session.get("created_at"))
        if not opened or opened < enabled_at:
            raise _refuse("operator_sign_in_again", "Влезте отново - с втората стъпка.")
    return current_user


def _features() -> Dict[str, bool]:
    return {
        "ai": bool(server.AI_FEATURES_ENABLED),
        "email": bool(server.EMAIL_FEATURES_ENABLED),
        "payments": bool(server.BILLING_ENABLED),
        "push": push_service.is_configured(),
        "storage": object_storage.enabled(),
    }


@router.get("/me")
@limiter.limit("60/minute")
async def operator_me(request: Request, operator: User = Depends(require_operator)) -> Dict[str, Any]:
    return {
        "name": operator.name,
        "email": operator.email,
        "ai_budget_eur": AI_BUDGET_EUR,
        "eur_per_usd": EUR_PER_USD,
        "features": _features(),
        "version": (os.environ.get("RENDER_GIT_COMMIT") or "")[:7] or None,
    }


def _cost_entry() -> Dict[str, Any]:
    return {"cost_eur": 0.0, "calls": 0}


def _add(bucket: Dict[str, Any], cost_eur: float) -> None:
    bucket["cost_eur"] += cost_eur
    bucket["calls"] += 1


def _rounded(bucket: Dict[str, Any]) -> Dict[str, Any]:
    return {**bucket, "cost_eur": round(bucket["cost_eur"], 2)}


async def _company_names(ids: List[str]) -> Dict[str, str]:
    if not ids:
        return {}
    rows = await server.db.companies.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1}).to_list(len(ids))
    return {row["id"]: row.get("name") or "" for row in rows}


@router.get("/ai")
@limiter.limit("30/minute")
async def operator_ai(request: Request, days: int = 30, operator: User = Depends(require_operator)) -> Dict[str, Any]:
    """What AI cost, from the usage every call logs: by day, and this month
    by feature, by company and by model - an estimate at the published
    prices; the bill itself is in Anthropic's console."""
    days = max(7, min(days, 90))
    today = now_local().date()
    first_day = today - timedelta(days=days - 1)
    month_first = today.replace(day=1)
    since = _day_start_utc(min(first_day, month_first))

    entries = await server.db.ai_usage_log.find(
        {"created_at": {"$gte": since}},
        {"_id": 0, "company_id": 1, "endpoint": 1, "model": 1, "created_at": 1,
         "input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 1, "cache_read_input_tokens": 1},
    ).to_list(ALL)

    by_day: Dict[date, Dict[str, Any]] = {first_day + timedelta(days=n): _cost_entry() for n in range(days)}
    today_total, month_total = _cost_entry(), _cost_entry()
    by_feature: Dict[str, Dict[str, Any]] = defaultdict(_cost_entry)
    by_company: Dict[Optional[str], Dict[str, Any]] = defaultdict(_cost_entry)
    by_model: Dict[str, Dict[str, Any]] = defaultdict(_cost_entry)
    for entry in entries:
        day = _local_day(entry.get("created_at"))
        if day is None:
            continue
        cost = call_cost_usd(entry) * EUR_PER_USD
        if day in by_day:
            _add(by_day[day], cost)
        if day == today:
            _add(today_total, cost)
        if day >= month_first:
            _add(month_total, cost)
            _add(by_feature[entry.get("endpoint") or "unknown"], cost)
            _add(by_company[entry.get("company_id")], cost)
            _add(by_model[entry.get("model") or "unknown"], cost)

    days_in_month = calendar.monthrange(today.year, today.month)[1]
    month_cost = month_total["cost_eur"]
    forecast = month_cost / today.day * days_in_month
    used_share = month_cost / AI_BUDGET_EUR if AI_BUDGET_EUR > 0 else 0.0
    level = "alert" if used_share >= ALERT_SHARE else "watch" if used_share >= WATCH_SHARE else "ok"

    top = sorted(by_company.items(), key=lambda item: item[1]["cost_eur"], reverse=True)[:20]
    names = await _company_names([company_id for company_id, _ in top if company_id])

    def share(bucket: Dict[str, Any]) -> float:
        return round(bucket["cost_eur"] / month_cost, 4) if month_cost > 0 else 0.0

    return {
        "currency": "EUR",
        "eur_per_usd": EUR_PER_USD,
        "today": _rounded(today_total),
        "month": {
            **_rounded(month_total),
            "first_day": month_first.isoformat(),
            "days_in_month": days_in_month,
            "days_elapsed": today.day,
            "forecast_eur": round(forecast, 2),
        },
        "budget": {
            "eur": AI_BUDGET_EUR,
            "used_share": round(used_share, 4),
            "forecast_share": round(forecast / AI_BUDGET_EUR, 4) if AI_BUDGET_EUR > 0 else 0.0,
            "level": level,
            "daily_eur": round(AI_BUDGET_EUR / days_in_month, 2),
        },
        "by_day": [{"day": day.isoformat(), **_rounded(bucket)} for day, bucket in sorted(by_day.items())],
        "by_feature": sorted(
            ({"feature": feature, **_rounded(bucket), "share": share(bucket)} for feature, bucket in by_feature.items()),
            key=lambda row: row["cost_eur"], reverse=True,
        ),
        "by_company": [
            {"company_id": company_id, "name": names.get(company_id or "") if company_id else None,
             **_rounded(bucket), "share": share(bucket)}
            for company_id, bucket in top
        ],
        "by_model": sorted(
            ({"model": model, **_rounded(bucket), "share": share(bucket)} for model, bucket in by_model.items()),
            key=lambda row: row["cost_eur"], reverse=True,
        ),
    }


async def _count_by_company(collection: str, match: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """How many records each company has in a collection, and the latest."""
    rows = await server.db[collection].aggregate([
        {"$match": match},
        {"$group": {"_id": "$company_id", "count": {"$sum": 1}, "last": {"$max": "$created_at"}}},
    ]).to_list(ALL)
    return {row["_id"]: row for row in rows if row.get("_id")}


@router.get("/companies")
@limiter.limit("30/minute")
async def operator_companies(request: Request, operator: User = Depends(require_operator)) -> Dict[str, Any]:
    """Every company, by how it uses the program: when it came, who to call,
    how many people, when anyone last worked in it, how many documents went
    in, scans, AI spend and credits. Counts and dates only."""
    local = now_local()
    now = local.astimezone(timezone.utc)
    today = local.date()
    month_start = _day_start_utc(today.replace(day=1))
    week_ago = now - timedelta(days=7)

    companies = await server.db.companies.find({}, {"_id": 0, "id": 1, "name": 1, "created_at": 1}).to_list(ALL)
    ids = [c["id"] for c in companies if c.get("id")]
    in_companies = {"company_id": {"$in": ids}}

    # People: whoever has the company open now, and every membership.
    users = await server.db.users.find(
        in_companies, {"_id": 0, "user_id": 1, "company_id": 1, "role": 1, "name": 1, "email": 1, "created_at": 1},
    ).to_list(ALL)
    memberships = await server.db.company_memberships.find(
        in_companies, {"_id": 0, "user_id": 1, "company_id": 1, "role": 1},
    ).to_list(ALL)
    members: Dict[str, Set[str]] = defaultdict(set)
    owner_ids: Dict[str, List[str]] = defaultdict(list)
    for person in users + memberships:
        company_id, user_id = person.get("company_id"), person.get("user_id")
        if not company_id or not user_id:
            continue
        members[company_id].add(user_id)
        if person.get("role") == "owner" and user_id not in owner_ids[company_id]:
            owner_ids[company_id].append(user_id)

    every_member = sorted({user_id for ids_ in members.values() for user_id in ids_})
    people = {
        u["user_id"]: u
        for u in await server.db.users.find(
            {"user_id": {"$in": every_member}}, {"_id": 0, "user_id": 1, "name": 1, "email": 1, "created_at": 1},
        ).to_list(ALL)
    }
    signed_in = {
        row["_id"]: _utc(row.get("last"))
        for row in await server.db.user_sessions.aggregate([
            {"$match": {"user_id": {"$in": every_member}}},
            {"$group": {"_id": "$user_id", "last": {"$max": "$created_at"}}},
        ]).to_list(ALL)
    }

    documents_total: Dict[str, int] = defaultdict(int)
    documents_month: Dict[str, int] = defaultdict(int)
    last_document: Dict[str, Optional[datetime]] = {}
    for collection in DOCUMENT_COLLECTIONS:
        for company_id, row in (await _count_by_company(collection, in_companies)).items():
            documents_total[company_id] += int(row["count"])
            last_document[company_id] = _latest(last_document.get(company_id), _utc(row.get("last")))
        month = await _count_by_company(collection, {**in_companies, "created_at": {"$gte": month_start}})
        for company_id, row in month.items():
            documents_month[company_id] += int(row["count"])
    last_action = {
        company_id: _utc(row.get("last"))
        for company_id, row in (await _count_by_company("audit_logs", in_companies)).items()
    }
    # Credits spent this month - one for each AI action a person started.
    spent = await _count_by_company(
        "scan_transactions", {**in_companies, "type": "scan_used", "created_at": {"$gte": month_start}},
    )

    ai_month: Dict[str, Dict[str, Any]] = defaultdict(_cost_entry)
    for entry in await server.db.ai_usage_log.find(
        {**in_companies, "created_at": {"$gte": month_start}},
        {"_id": 0, "company_id": 1, "model": 1,
         "input_tokens": 1, "output_tokens": 1, "cache_creation_input_tokens": 1, "cache_read_input_tokens": 1},
    ).to_list(ALL):
        _add(ai_month[entry["company_id"]], call_cost_usd(entry) * EUR_PER_USD)

    balances = {
        doc["_id"]: doc
        for doc in await server.db.scan_balances.find(
            {"_id": {"$in": ids}},
            {"_id": 1, "free_remaining": 1, "purchased_balance": 1, "free_reset_at": 1, "monthly_free": 1},
        ).to_list(ALL)
    }
    # The pilot: the channel a company came through, and until when.
    pilots = {
        member["company_id"]: member
        for member in await server.db.pilot_members.find(
            {"company_id": {"$in": ids}}, {"_id": 0, "company_id": 1, "channel": 1, "until": 1},
        ).to_list(ALL)
    }

    rows: List[Dict[str, Any]] = []
    for company in companies:
        company_id = company.get("id")
        if not company_id:
            continue
        owner = next((people[o] for o in owner_ids.get(company_id, []) if o in people), None)
        last_sign_in = _latest(*(signed_in.get(user_id) for user_id in members.get(company_id, set())))
        balance = balances.get(company_id) or {}
        reset_at = _utc(balance.get("free_reset_at"))
        monthly = monthly_free(balance)
        free = monthly if not balance or (reset_at and reset_at <= now) else int(balance.get("free_remaining") or 0)
        rows.append({
            "id": company_id,
            "name": company.get("name") or "",
            "created_at": _utc(company.get("created_at")),
            "owner_name": (owner or {}).get("name"),
            "owner_email": (owner or {}).get("email"),
            "members": len(members.get(company_id, set())),
            "last_activity": _latest(last_sign_in, last_document.get(company_id), last_action.get(company_id)),
            "documents_month": documents_month.get(company_id, 0),
            "documents_total": documents_total.get(company_id, 0),
            "credits_used_month": int((spent.get(company_id) or {}).get("count") or 0),
            "ai_calls_month": ai_month[company_id]["calls"] if company_id in ai_month else 0,
            "ai_cost_month_eur": round(ai_month[company_id]["cost_eur"], 2) if company_id in ai_month else 0.0,
            "credits_monthly": monthly,
            "credits_free": free,
            "credits_purchased": int(balance.get("purchased_balance") or 0),
            "pilot": (
                {"channel": pilots[company_id].get("channel") or "", "until": _utc(pilots[company_id].get("until"))}
                if company_id in pilots else None
            ),
        })

    never = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(key=lambda row: row["last_activity"] or never, reverse=True)
    return {
        "summary": {
            "companies": len(rows),
            "new_this_month": sum(1 for row in rows if row["created_at"] and row["created_at"] >= month_start),
            "active_7_days": sum(1 for row in rows if row["last_activity"] and row["last_activity"] >= week_ago),
        },
        "companies": rows,
    }


class CreditChange(BaseModel):
    """A company's monthly credits, credits given (or taken back with a
    minus) - or both - and why."""
    monthly: Optional[int] = Field(default=None, ge=0, le=1000)
    add: Optional[int] = Field(default=None, ge=-10_000, le=10_000)
    reason: str = Field(min_length=3, max_length=200)


@router.put("/companies/{company_id}/credits")
@limiter.limit("30/minute")
async def operator_change_credits(
    request: Request, company_id: str, change: CreditChange, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """The owner of the program sets a company's monthly AI credits (a pilot
    gets 80) or gives credits - with a reason, which the company sees in its
    own credits history too."""
    reason = change.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=400, detail="Напишете причина за промяната.")
    if change.monthly is None and not change.add:
        raise HTTPException(status_code=400, detail="Няма какво да се промени.")
    company = await server.db.companies.find_one({"id": company_id}, {"_id": 0, "id": 1, "name": 1})
    if not company:
        raise HTTPException(status_code=404, detail="Фирмата не е намерена")

    credits = server.scan_credit_service
    # The company's own history says the program did it - the owner's name
    # stays in the owner's log only.
    by = "Фактура+"
    record: Dict[str, Any] = {
        "id": str(uuid.uuid4()), "at": datetime.now(timezone.utc), "kind": "credits",
        "operator_email": operator.email, "company_id": company_id,
        "company_name": company.get("name") or "", "reason": reason,
    }
    if change.monthly is not None:
        before = monthly_free(await credits.get_or_create_balance(company_id, ""))
        await credits.set_monthly(company_id, change.monthly, f"Месечни AI кредити: {change.monthly} ({reason})", by)
        record["monthly"] = {"from": before, "to": change.monthly}
    if change.add:
        given = "Добавени" if change.add > 0 else "Отнети"
        record["added"] = await credits.add_credits(company_id, change.add, f"{given} от Фактура+: {reason}", by)
    await server.db.operator_actions.insert_one(dict(record))
    return {"balance": await credits.get_balance_summary(company_id, ""), "action": record}


@router.get("/credit-actions")
@limiter.limit("30/minute")
async def operator_credit_actions(
    request: Request, limit: int = 50, operator: User = Depends(require_operator),
) -> Dict[str, Any]:
    """The owner's own changes to credits, newest first."""
    limit = max(1, min(limit, 200))
    rows = await server.db.operator_actions.find({"kind": "credits"}, {"_id": 0}).sort("at", -1).to_list(limit)
    for row in rows:
        # The database gives the moment back without its zone; it is UTC.
        row["at"] = _utc(row.get("at"))
    return {"actions": rows}


# ===================== THE PANEL'S OWN PAGES =====================

PANEL_DIR = Path(__file__).resolve().parent.parent / "operator_panel"
PANEL_FILES = {
    "panel.js": "text/javascript; charset=utf-8",
    "panel.css": "text/css; charset=utf-8",
    "icon.png": "image/png",
}
# Nothing but the panel's own files may run in it, no other site may frame
# it, and no search engine keeps it.
PANEL_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "Cache-Control": "no-cache",
}


@panel_router.get("/pult", include_in_schema=False)
async def panel_page() -> FileResponse:
    return FileResponse(PANEL_DIR / "index.html", media_type="text/html; charset=utf-8", headers=PANEL_HEADERS)


@panel_router.get("/pult/", include_in_schema=False)
async def panel_page_slash() -> RedirectResponse:
    return RedirectResponse("/pult", status_code=307)


@panel_router.get("/pult/{name}", include_in_schema=False)
async def panel_file(name: str) -> FileResponse:
    # Only the panel's own few files - never a path into the server.
    if name not in PANEL_FILES:
        raise HTTPException(status_code=404, detail="Няма такъв файл")
    return FileResponse(PANEL_DIR / name, media_type=PANEL_FILES[name], headers=PANEL_HEADERS)
