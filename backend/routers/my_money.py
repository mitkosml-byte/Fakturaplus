"""„Моите пари“: a private space for each person's own money - for whoever
signs in, the owner too - with the numbers their work already knows.

The wall around it:
- It is the person's, not the company's: kept by their account alone, with
  no company on it, sealed in the database (services/my_money_crypto), and
  it stays with them when they leave a company.
- Nobody else reads it: every call here is about the one who signed in, and
  nothing else in the program touches it - not the owner, the manager or
  the accountant, not the company's AI, its copies, exports or activity
  log, not the program's operator panel. Not even whether it is used.
- Numbers go one way only: from the work into it (the pay day, one's own
  shifts and leave; the pay and food vouchers when the owner allows it),
  never back.
- A PIN of its own, if the person wants one (a phone or tablet shared at
  the till); forgotten, a fresh sign-in takes it off.
- The person can take all of it out, or delete all of it at once."""
import calendar
import hashlib
import hmac
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Header
from server import *
import server

from routers import schedule as schedule_router
from services import cash_flow as cash_flow_service
from services import my_money as mm
from services import my_money_crypto as vault
from services.business_calendar import today_local

router = APIRouter(prefix="/api")

PIN_TRIES = 5
PIN_LOCK = timedelta(minutes=15)
# A sign-in this fresh may take a forgotten PIN off.
FRESH_SIGN_IN = timedelta(minutes=15)
PIN_ITERATIONS = 60_000
ENTRIES_SHOWN = 40


def _pin_hash(pin: str, salt: Optional[bytes] = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PIN_ITERATIONS)
    return f"pbkdf2${salt.hex()}${digest.hex()}"


def _pin_matches(pin: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        return hmac.compare_digest(_pin_hash(pin, bytes.fromhex(salt)).split("$")[2], digest)
    except ValueError:
        return False


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


async def _space(user: User, pin: Optional[str]) -> dict:
    """The person's own record - past their PIN, when they set one."""
    doc = await server.db.my_money.find_one({"user_id": user.user_id}, {"_id": 0}) or {}
    if not doc.get("pin_hash"):
        return doc
    now = datetime.now(timezone.utc)
    locked = doc.get("pin_locked_until")
    if locked and (locked if locked.tzinfo else locked.replace(tzinfo=timezone.utc)) > now:
        raise _refused("pin_locked", "Твърде много грешни опити - опитайте пак след 15 минути")
    if not pin:
        raise _refused("pin_needed", "Въведете ПИН-а си")
    if not _pin_matches(pin, doc["pin_hash"]):
        fails = int(doc.get("pin_fails") or 0) + 1
        change: Dict[str, Any] = {"pin_fails": fails}
        if fails >= PIN_TRIES:
            change = {"pin_fails": 0, "pin_locked_until": now + PIN_LOCK}
        await server.db.my_money.update_one({"user_id": user.user_id}, {"$set": change})
        raise _refused("pin_wrong", "Грешен ПИН")
    if doc.get("pin_fails"):
        await server.db.my_money.update_one({"user_id": user.user_id}, {"$set": {"pin_fails": 0}})
    return doc


async def _plan(user: User, doc: dict) -> Tuple[dict, bool]:
    """The plan as the person keeps it - and whether it could not be opened."""
    if not doc.get("plan"):
        return mm.default_plan(), False
    try:
        plan = await vault.open_sealed(server.db, user.user_id, doc["plan"])
    except vault.Unreadable as error:
        logger.error(f"My money: a plan could not be opened: {error}")
        return mm.default_plan(), True
    return {**mm.default_plan(), **plan}, False


async def _save_plan(user: User, plan: dict) -> None:
    now = datetime.now(timezone.utc)
    await server.db.my_money.update_one(
        {"user_id": user.user_id},
        {"$set": {"plan": await vault.seal(server.db, user.user_id, plan), "updated_at": now},
         "$setOnInsert": {"user_id": user.user_id, "created_at": now}},
        upsert=True,
    )


async def _entries(user: User, start: Optional[date] = None, end: Optional[date] = None) -> List[dict]:
    """The person's entries, opened - newest first."""
    query: Dict[str, Any] = {"user_id": user.user_id}
    if start or end:
        query["date"] = {}
        if start:
            query["date"]["$gte"] = start.isoformat()
        if end:
            query["date"]["$lte"] = end.isoformat()
    rows = await server.db.my_money_entries.find(query, {"_id": 0}).sort([("date", -1), ("created_at", -1)]).to_list(ALL_ROWS)
    out = []
    for row in rows:
        try:
            data = await vault.open_sealed(server.db, user.user_id, row.get("data"))
        except vault.Unreadable as error:
            logger.error(f"My money: an entry could not be opened: {error}")
            continue
        out.append({"id": row["id"], "date": row["date"], **data})
    return out


# ---------------------------------------------------------------- the work

async def _company_pay_day(company: dict, scope: dict) -> Optional[int]:
    """The day the company pays: as the owner set it, else the usual day its
    payroll was recorded on - never a guess."""
    chosen = (company.get("cash_flow") or {}).get("pay_day")
    if isinstance(chosen, int) and 1 <= chosen <= 31:
        return chosen
    since = datetime.now(timezone.utc) - timedelta(days=183)
    recorded = await server.db.payroll_entries.find(
        {**scope, "created_at": {"$gte": since}}, {"_id": 0, "created_at": 1}).to_list(ALL_ROWS)
    days = [d.day for row in recorded if (d := business_day(row.get("created_at"))) is not None]
    return cash_flow_service.usual_pay_day(days)


async def _work(user: User, today: date) -> dict:
    """What the work knows about this person: the pay day, their own shifts
    and leave this month; their pay and food vouchers only when the owner
    allows it."""
    company_id = user.company_id
    if not company_id:
        return {"company": False}
    company = await server.db.companies.find_one({"id": company_id}, {"_id": 0}) or {}
    scope = await company_data_scope(company_id)
    first, last = today.replace(day=1), date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    shifts = await server.db.work_shifts.find({"company_id": company_id, "user_id": user.user_id}, {"_id": 0}).to_list(ALL_ROWS)
    occurrences = await schedule_router._resolve_occurrences(shifts, company_id, first.isoformat(), last.isoformat()) if shifts else []
    paid = [o for o in occurrences if o.get("payable", True)]
    hours, pay, _ = schedule_router.payable_totals(occurrences)
    upcoming = sorted((o for o in paid if o["date"] > today.isoformat()), key=lambda o: (o["date"], o["start_time"]))
    work_shifts = {
        "count": len(paid), "hours": hours,
        "done_hours": round(sum(o["hours"] for o in paid if o["date"] <= today.isoformat()), 2),
        "estimated_pay": pay or None,
        "next": ({"date": upcoming[0]["date"], "start_time": upcoming[0]["start_time"], "end_time": upcoming[0]["end_time"]}
                 if upcoming else None),
    }

    card = await server.db.employees.find_one(
        {"company_id": company_id, "linked_user_id": user.user_id, "active": True}, {"_id": 0})
    leave = None
    sick_days = 0
    if card:
        paid_leave = await server.db.employee_leave.find(
            {"company_id": company_id, "employee_id": card["id"], "leave_type": LeaveType.PAID.value}, {"_id": 0},
        ).to_list(ALL_ROWS)
        balance = employee_leave_balance(card, paid_leave, today.year, today)
        leave = {"remaining": balance["remaining"], "used": balance["used"], "planned": balance["planned"],
                 "entitlement": balance["entitlement"], "carried_over": balance["carried_over"]}
        sick = await server.db.employee_leave.find(
            {"company_id": company_id, "employee_id": card["id"], "leave_type": LeaveType.SICK.value,
             "start_date": {"$lte": last.isoformat()}, "end_date": {"$gte": first.isoformat()}}, {"_id": 0},
        ).to_list(ALL_ROWS)
        for entry in sick:
            start, end = business_day(entry.get("start_date")), business_day(entry.get("end_date"))
            if start and end:
                sick_days += max((min(end, last) - max(start, first)).days + 1, 0)

    visible = bool(company.get("my_money_pay_visible"))
    pay_out = None
    # Their pay as the payroll works it out - by the hour, from this month's
    # hours in the schedule at their rate.
    if visible and card and people_service.has_pay(card):
        rates = await get_payroll_rates_dict(company_id, today.year, today.month)
        figure = await payroll_breakdown_for(company_id, card, today.year, today.month, rates)
        holiday_days = await server.db.employee_holiday_work.count_documents(
            {"company_id": company_id, "employee_id": card["id"], "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}})
        pay_out = {"net": figure["net_amount"], "gross": figure["gross_amount"],
                   "vouchers": figure["food_vouchers"], "holiday_days": holiday_days,
                   "hours": figure.get("hours"), "hourly_rate": figure.get("hourly_rate")}
    return {
        "company": True, "pay_day": await _company_pay_day(company, scope), "shifts": work_shifts,
        "leave": leave, "sick_days": sick_days, "pay": pay_out, "pay_visible": visible,
    }


# ---------------------------------------------------------------- the space

def _clean_plan(plan: dict) -> dict:
    keys = [e["key"] for e in plan.get("envelopes") or []]
    if len(keys) != len(set(keys)):
        raise HTTPException(status_code=400, detail="Два плика с едно и също име")
    yearly = [y["key"] for y in plan.get("yearly") or []]
    if len(yearly) != len(set(yearly)):
        raise HTTPException(status_code=400, detail="Един и същ годишен разход два пъти")
    for goal in plan.get("goals") or []:
        goal["id"] = goal.get("id") or mm.new_goal_id()
    return plan


async def _view(user: User, doc: dict) -> dict:
    today = today_local()
    plan, unreadable = await _plan(user, doc)
    work = await _work(user, today)
    pay_day = plan.get("pay_day") or work.get("pay_day")
    start, end = mm.pay_cycle(today, pay_day)
    before_start, before_end = mm.cycle_before(start, pay_day)
    every = await _entries(user)
    now_entries = [e for e in every if start.isoformat() <= e["date"] <= end.isoformat()]
    previous = [e for e in every if before_start.isoformat() <= e["date"] <= before_end.isoformat()]
    work_income = (work.get("pay") or {}).get("net") or (work.get("shifts") or {}).get("estimated_pay")
    summary = mm.summarize(plan, now_entries, start, end, today, work_income, previous)
    goals = mm.goals_with_progress(plan, every)
    lesson = mm.lesson_now(plan, summary, goals, today, start)
    return {
        "started": bool(doc.get("plan")), "unreadable": unreadable, "pin": bool(doc.get("pin_hash")),
        "today": today.isoformat(),
        "cycle": {"start": start.isoformat(), "end": end.isoformat(), "pay_day": pay_day,
                  "pay_day_from": "own" if plan.get("pay_day") else ("work" if work.get("pay_day") else None)},
        "plan": {k: v for k, v in plan.items() if k != "lessons_seen"},
        "work": work, "summary": summary, "goals": goals,
        "cushion_steps": mm.cushion_steps(plan, summary["base_income"]),
        "yearly": mm.yearly_view(plan, today, server._orthodox_easter(today.year).month),
        "yearly_keys": [{"key": key, "month": month} for key, month in mm.YEARLY_KEYS],
        "lesson": lesson,
        "lessons": [{"key": key, "seen": key in (plan.get("lessons_seen") or [])} for key in mm.LESSONS],
        "entries": now_entries[:ENTRIES_SHOWN],
    }


PinHeader = Header(default=None, alias="X-My-Money-Pin")


@router.get("/my-money")
async def my_money(current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    return await _view(current_user, await _space(current_user, pin))


class EnvelopeIn(BaseModel):
    key: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")
    name: Optional[str] = Field(default=None, max_length=40)
    kind: Literal["daily", "bills"] = "daily"
    limit: float = Field(default=0, ge=0, le=1_000_000)


class YearlyIn(BaseModel):
    key: str = Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")
    name: Optional[str] = Field(default=None, max_length=60)
    amount: float = Field(default=0, ge=0, le=1_000_000)
    month: Optional[int] = Field(default=None, ge=1, le=12)


class GoalIn(BaseModel):
    id: Optional[str] = Field(default=None, max_length=40, pattern=r"^[a-z0-9_-]+$")
    kind: Literal["cushion", "own"] = "own"
    name: Optional[str] = Field(default=None, max_length=60)
    target: float = Field(default=0, ge=0, le=10_000_000)
    monthly: float = Field(default=0, ge=0, le=1_000_000)


class PlanIn(BaseModel):
    income: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    pay_day: Optional[int] = Field(default=None, ge=1, le=31)
    envelopes: Optional[List[EnvelopeIn]] = Field(default=None, max_length=30)
    yearly: Optional[List[YearlyIn]] = Field(default=None, max_length=40)
    goals: Optional[List[GoalIn]] = Field(default=None, max_length=20)


@router.put("/my-money/plan")
async def save_plan(payload: PlanIn, current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    """What the person plans - only what they send changes; null takes their
    own income or pay day off (the work's is used again)."""
    doc = await _space(current_user, pin)
    plan, _ = await _plan(current_user, doc)
    for name, value in payload.model_dump(exclude_unset=True).items():
        plan[name] = value
    await _save_plan(current_user, _clean_plan(plan))
    return await _view(current_user, await _space(current_user, pin))


class EntryIn(BaseModel):
    amount: float = Field(gt=0, le=1_000_000)
    kind: Literal["spend", "income", "save"] = "spend"
    envelope: Optional[str] = Field(default=None, max_length=40)
    goal: Optional[str] = Field(default=None, max_length=40)
    note: Optional[str] = Field(default=None, max_length=120)
    date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.post("/my-money/entries")
async def add_entry(payload: EntryIn, current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    doc = await _space(current_user, pin)
    plan, _ = await _plan(current_user, doc)
    today = today_local()
    day = business_day(payload.date) if payload.date else today
    if day is None or day > today:
        raise HTTPException(status_code=400, detail="Датата е за днес или минал ден")
    envelope = payload.envelope if payload.kind == "spend" else None
    if envelope and envelope not in {e["key"] for e in plan["envelopes"]}:
        raise HTTPException(status_code=400, detail="Няма такъв плик")
    goal = payload.goal if payload.kind == "save" else None
    if goal and goal not in {g["id"] for g in plan["goals"]}:
        raise HTTPException(status_code=400, detail="Няма такава цел")
    data = {"amount": round(payload.amount, 2), "kind": payload.kind, "envelope": envelope, "goal": goal,
            "note": (payload.note or "").strip() or None}
    entry_id = uuid.uuid4().hex
    await server.db.my_money_entries.insert_one({
        "id": entry_id, "user_id": current_user.user_id, "date": day.isoformat(),
        "data": await vault.seal(server.db, current_user.user_id, data), "created_at": datetime.now(timezone.utc),
    })
    if not doc.get("plan"):
        await _save_plan(current_user, plan)  # the first entry starts the space
    return {"id": entry_id, "date": day.isoformat(), **data}


@router.delete("/my-money/entries/{entry_id}")
async def delete_entry(entry_id: str, current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    await _space(current_user, pin)
    gone = await server.db.my_money_entries.delete_one({"id": entry_id, "user_id": current_user.user_id})
    if not gone.deleted_count:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    return {"message": "OK"}


@router.get("/my-money/review")
async def review(current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    """The last full period from pay to pay, beside the one before it."""
    doc = await _space(current_user, pin)
    plan, _ = await _plan(current_user, doc)
    today = today_local()
    work = await _work(current_user, today)
    pay_day = plan.get("pay_day") or work.get("pay_day")
    now_start, _ = mm.pay_cycle(today, pay_day)
    every = await _entries(current_user)
    periods = []
    end_of = now_start
    for _ in range(3):
        start, end = mm.cycle_before(end_of, pay_day)
        periods.append((start, end, [e for e in every if start.isoformat() <= e["date"] <= end.isoformat()]))
        end_of = start
    work_income = (work.get("pay") or {}).get("net") or (work.get("shifts") or {}).get("estimated_pay")
    out = []
    for i, (start, end, entries) in enumerate(periods[:2]):
        summary = mm.summarize(plan, entries, start, end, end, work_income, periods[i + 1][2])
        out.append({"start": start.isoformat(), "end": end.isoformat(), "entries": len(entries),
                    "spent": summary["spent"], "bills": summary["bills"], "saved": summary["saved"],
                    "extra_income": summary["extra_income"], "envelopes": summary["envelopes"]})
    return {"period": out[0], "before": out[1]}


@router.post("/my-money/lessons/{key}/seen")
async def lesson_seen(key: str, current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    if key not in mm.LESSONS:
        raise HTTPException(status_code=404, detail="Няма такъв урок")
    doc = await _space(current_user, pin)
    plan, _ = await _plan(current_user, doc)
    if key not in plan["lessons_seen"]:
        plan["lessons_seen"] = [*plan["lessons_seen"], key]
        await _save_plan(current_user, plan)
    return {"lesson": key, "seen": True}


class PinIn(BaseModel):
    # 4 to 8 digits; null takes the PIN off.
    pin: Optional[str] = Field(default=None, pattern=r"^\d{4,8}$")


@router.put("/my-money/pin")
async def set_pin(payload: PinIn, current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    """A PIN of its own for the space - the current one is needed to change it."""
    await _space(current_user, pin)
    now = datetime.now(timezone.utc)
    if payload.pin:
        change = {"$set": {"pin_hash": _pin_hash(payload.pin), "pin_fails": 0, "updated_at": now},
                  "$unset": {"pin_locked_until": ""},
                  "$setOnInsert": {"user_id": current_user.user_id, "created_at": now}}
    else:
        change = {"$unset": {"pin_hash": "", "pin_fails": "", "pin_locked_until": ""},
                  "$set": {"updated_at": now}, "$setOnInsert": {"user_id": current_user.user_id, "created_at": now}}
    await server.db.my_money.update_one({"user_id": current_user.user_id}, change, upsert=True)
    return {"pin": bool(payload.pin)}


@router.post("/my-money/pin/forgot")
async def forgot_pin(request: Request, current_user: User = Depends(get_current_user)):
    """A forgotten PIN comes off after a fresh sign-in - proof enough that it
    is the person."""
    token = await get_session_token(request)
    session = await server.db.user_sessions.find_one({"session_token": token}, {"_id": 0, "created_at": 1}) or {}
    created = session.get("created_at")
    if created and not created.tzinfo:
        created = created.replace(tzinfo=timezone.utc)
    if not created or datetime.now(timezone.utc) - created > FRESH_SIGN_IN:
        raise _refused("sign_in_again", "Излезте и влезте отново в профила си - после ПИН-ът може да се махне")
    await server.db.my_money.update_one(
        {"user_id": current_user.user_id}, {"$unset": {"pin_hash": "", "pin_fails": "", "pin_locked_until": ""}})
    return {"pin": False}


@router.get("/my-money/export")
async def export(current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    """Everything the person keeps here, to take with them."""
    doc = await _space(current_user, pin)
    plan, _ = await _plan(current_user, doc)
    return {"exported_at": datetime.now(timezone.utc).isoformat(), "plan": plan,
            "entries": list(reversed(await _entries(current_user)))}


@router.delete("/my-money")
async def delete_everything(current_user: User = Depends(get_current_user), pin: Optional[str] = PinHeader):
    """All of it, gone at once."""
    await _space(current_user, pin)
    await forget(current_user.user_id)
    return {"message": "OK"}


async def forget(user_id: str) -> None:
    await server.db.my_money_entries.delete_many({"user_id": user_id})
    await server.db.my_money.delete_many({"user_id": user_id})


class PayVisibility(BaseModel):
    visible: bool


@router.put("/company/my-money-pay")
async def set_pay_visibility(payload: PayVisibility, current_user: User = Depends(get_current_user)):
    """The owner's choice: whether each person sees their own pay, food
    vouchers and holiday work from the payroll in „Моите пари“. The payroll
    is a working estimate - the accountant's is the one that counts - so it
    is off until the owner turns it on."""
    if current_user.role != "owner" or not current_user.company_id:
        raise HTTPException(status_code=403, detail="Само собственикът решава това")
    await server.db.companies.update_one(
        {"id": current_user.company_id}, {"$set": {"my_money_pay_visible": payload.visible, "updated_at": datetime.now(timezone.utc)}})
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="update", entity_type="company",
        entity_id=current_user.company_id, company_id=current_user.company_id,
        details={"my_money_pay_visible": payload.visible},
    )
    return {"visible": payload.visible}
