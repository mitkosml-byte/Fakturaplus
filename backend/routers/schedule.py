"""Module 1 audit finding - extracted from the former monolithic server.py.
Shares server.py's db/models/helpers/services via `from server import *`;
`db` and `AI_FEATURES_ENABLED` are the two globals tests/startup reassign
after module load, so this file always accesses them as `server.db` /
`server.AI_FEATURES_ENABLED` (qualified), never via the star-import, to
stay correct when server.py's test fixture monkeypatches them. Also
explicitly imports every underscore-prefixed helper in server.py, since
`import *` never pulls those in regardless."""
from fastapi import APIRouter, BackgroundTasks, Request
from server import *
from server import (
    _eik_check_digit,
    _compare_key,
    _similarity,
    _scan_packages_catalogue,
    _require_billing_enabled,
    _month_bounds,
    _compute_month_profit,
    _business_digest_period,
    _business_digest_top_expenses,
    _signal_unpaid_invoices,
    _signal_receivables,
    _signal_scan_credits,
    _signal_budget,
    _signal_price_alerts,
    _signal_reorder,
    _signal_forecast,
    _orthodox_easter,
    _holiday_name_for_date,
    _get_employee_for_company,
    _ym_add,
    _ym_diff,
    _team_channel_id,
    _expand_shift_occurrences,
    _shift_hours,
)
import server
import uuid
from typing import Iterable

from routers.payroll import list_leave
from services import error_text, people, push_service
from services import schedule_notices as notices
from services.money import cents, cents_that_add_up

router = APIRouter(prefix="/api")

# Work schedule is deliberately NOT gated behind team_collaboration or
# manage_budget for a caller looking at their OWN shifts - it's their own
# worked time/pay, same principle as every other self-facing field in this
# app (e.g. the business-chat digest never 403s a viewer out of their own
# data). Only creating/editing shifts - anyone else's time and money - and
# viewing the whole team's schedule requires manage_budget, same tier as
# payroll/leave/holiday-work.


def _can_manage_schedule(current_user: User) -> bool:
    return "manage_budget" in set(current_user.permissions or [])


CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
# What an edit may take away by sending it empty.
CLEARABLE = ("hourly_rate", "note", "repeat_until")
BAD_TIME = "Невалиден час - очаква се ЧЧ:ММ, от 00:00 до 23:59"
BAD_DATE = "Невалидна дата"
SAME_START_END = "Началото и краят на смяната са един и същ час"
# A shift for several people or days at once - a week of a large team.
BULK_PEOPLE_MAX = 60
BULK_DATES_MAX = 62


def _check_day(value: Optional[str]) -> None:
    if value is None:
        return
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=BAD_DATE)


def _check_hours(start_time: str, end_time: str) -> None:
    """A clock time from 00:00 to 23:59 each; an end before the start is a
    shift over midnight (22:00-06:00), the same time twice is no shift."""
    if not CLOCK.match(start_time or "") or not CLOCK.match(end_time or ""):
        raise HTTPException(status_code=400, detail=BAD_TIME)
    if start_time == end_time:
        raise HTTPException(status_code=400, detail=SAME_START_END)


def _check_repeat(pattern: str, anchor: str, repeat_until: Optional[str]) -> None:
    if pattern not in WORK_SHIFT_REPEAT_PATTERNS:
        raise HTTPException(status_code=400, detail="Невалиден тип повторение")
    if pattern != "none" and not repeat_until:
        raise HTTPException(status_code=400, detail="Повтарящ се график трябва да има крайна дата")
    if repeat_until and repeat_until < anchor:
        raise HTTPException(status_code=400, detail="Крайната дата е преди началната")


@router.post("/schedule/shifts", response_model=WorkShift)
async def create_shift(payload: WorkShiftCreate, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате активна фирма")

    # Anyone of the team - with an account, or without one (services/people).
    assignee = await people.key_in_company(server.db, company_id, payload.user_id)
    if not assignee:
        raise HTTPException(status_code=404, detail="Потребителят не е намерен в тази фирма")

    _check_day(payload.date)
    _check_day(payload.repeat_until)
    _check_hours(payload.start_time, payload.end_time)
    _check_repeat(payload.repeat_pattern, payload.date, payload.repeat_until)
    if payload.repeat_pattern == "none":
        payload.repeat_until = None

    shift = WorkShift(company_id=company_id, created_by=current_user.user_id, **payload.model_dump())
    await server.db.work_shifts.insert_one(shift.model_dump())
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="create",
        entity_type="work_shift",
        entity_id=shift.id,
        company_id=company_id,
        details={
            "employee_user_id": shift.user_id, "date": shift.date,
            "start_time": shift.start_time, "end_time": shift.end_time,
            "repeat_pattern": shift.repeat_pattern,
        },
    )
    return shift


async def formal_payroll_months(company_id: str, user_id: str, start: str, end: str) -> List[str]:
    """The months between start and end for which this team member (as the
    employee linked to their account) already has a counted payroll entry -
    "MM.YYYY" each. Paying the same month again through the schedule is a
    double payment unless it really is a separate one."""
    employee = await people.person_for_key(server.db, company_id, user_id)
    if not employee:
        return []
    period = Period.parse(start, end)
    months = list(period.months())
    entries = await server.db.payroll_entries.find(
        {"employee_id": employee["id"], "$or": [{"period_year": y, "period_month": m} for y, m in months]},
        {"_id": 0, "period_year": 1, "period_month": 1, "counted_in_expenses": 1},
    ).to_list(100) if months else []
    return sorted({
        f"{int(e['period_month']):02d}.{e['period_year']}" for e in entries if e.get("counted_in_expenses") is not False
    })


async def schedule_paid_months(company_id: str, employee: dict, year: int, month: int) -> bool:
    """Whether this person was already paid through Work Schedule for days
    of this month - under their key (services/people)."""
    if not employee.get("id"):
        return False
    whole = Period.month(year, month)
    return bool(await server.db.schedule_payments.find_one({
        "company_id": company_id, "user_id": people.person_key(employee),
        "period_start": {"$lte": whole.end_text}, "period_end": {"$gte": whole.start_text},
    }, {"_id": 1}))


def payable_totals(occurrences: List[dict]) -> tuple:
    """(hours, pay, leave days left out) - the one rule for what Work
    Schedule pays, shared by the summary, Mark as Paid, Pay-run, Home's
    signal and the chat digest. Before, every one of them also paid the
    planned hours on days the person was on leave. The hours of one paid by
    the hour on the payroll count, their pay does not: the payroll pays it."""
    paid = [o for o in occurrences if o.get("payable", True)]
    # The hours as they are - 5 h 10 min stays 5.1666... h, so the app shows
    # it as 5:10 - and the pay from them rounded once, to the cent.
    hours = round(sum(o["hours"] for o in paid), 9)
    pay = cents(sum(o["hours"] * (o["hourly_rate"] or 0) for o in paid if not o.get("on_payroll")))
    return hours, pay, len(occurrences) - len(paid)


async def _leave_by_key(company_id: Optional[str], keys: set, start: str, end: str) -> Dict[str, List[dict]]:
    """The leave of each person (by their schedule key) that touches the
    window - the same rule as _leave_conflict_for, for many at once."""
    if not company_id or not keys:
        return {}
    persons = await people.persons_for_keys(server.db, company_id, keys)
    key_by_record: Dict[str, List[str]] = {}
    for key, person in persons.items():
        key_by_record.setdefault(person["id"], []).append(key)
    if not key_by_record:
        return {}
    found: Dict[str, List[dict]] = {}
    for entry in await server.db.employee_leave.find(
        {"company_id": company_id, "employee_id": {"$in": list(key_by_record)},
         "start_date": {"$lte": end}, "end_date": {"$gte": start}},
        {"_id": 0},
    ).to_list(5000):
        for key in key_by_record.get(entry["employee_id"], []):
            found.setdefault(key, []).append(entry)
    return found


async def _resolve_occurrences(shifts: List[dict], company_id: Optional[str], start: str, end: str) -> List[dict]:
    # Every account tied to its person before their leave is looked up.
    await people.sync_company(server.db, company_id)
    name_by_id = await people.names_for_keys(server.db, company_id, {s["user_id"] for s in shifts})
    # Who is paid by the hour on the payroll: a shift without its own rate
    # takes their card's, and their hours are paid through the payroll.
    hourly = await people.hourly_cards(server.db, company_id, {s["user_id"] for s in shifts})

    shift_ids = [s["id"] for s in shifts]
    adjustment_rows = await server.db.shift_adjustments.find(
        {"shift_id": {"$in": shift_ids}, "date": {"$gte": start, "$lte": end}}, {"_id": 0}
    ).to_list(5000) if shift_ids else []
    adjustment_by_key = {(a["shift_id"], a["date"]): a for a in adjustment_rows}
    # Everyone's leave in the window, read once - before, two look-ups for
    # every single day of every shift (a week of a team of seven: about a
    # hundred), which made the schedule slow to open.
    leave_by_key = await _leave_by_key(company_id, {s["user_id"] for s in shifts}, start, end)

    occurrences = []
    for shift in shifts:
        dates = _expand_shift_occurrences(shift, start, end)
        for occ_date in dates:
            conflict = next(
                (entry for entry in leave_by_key.get(shift["user_id"], [])
                 if entry["start_date"] <= occ_date <= entry["end_date"]),
                None,
            )
            scheduled_hours = _shift_hours(shift["start_time"], shift["end_time"])
            adjustment = adjustment_by_key.get((shift["id"], occ_date))
            # An adjustment corrects what actually happened on this one
            # date - when present, it's authoritative over the plan
            # (hours AND, if given, rate), without touching any other
            # occurrence of the same recurring series.
            effective_hours = adjustment["actual_hours"] if adjustment else scheduled_hours
            effective_rate = shift.get("hourly_rate")
            if adjustment and adjustment.get("actual_hourly_rate") is not None:
                effective_rate = adjustment["actual_hourly_rate"]
            card = hourly.get(shift["user_id"])
            rate_from_card = False
            if effective_rate is None and card is not None:
                effective_rate = float(card["hourly_rate"])
                rate_from_card = True
            occurrences.append({
                "shift_id": shift["id"],
                "user_id": shift["user_id"],
                "user_name": name_by_id.get(shift["user_id"], "?"),
                "date": occ_date,
                "start_time": shift["start_time"],
                "end_time": shift["end_time"],
                "scheduled_hours": scheduled_hours,
                "hours": effective_hours,
                "hourly_rate": effective_rate,
                # The rate is the person's own, from their card (a payroll
                # figure), and they are paid through the payroll.
                "rate_from_card": rate_from_card,
                "on_payroll": card is not None,
                "note": shift.get("note"),
                "repeat_pattern": shift.get("repeat_pattern", "none"),
                "repeat_until": shift.get("repeat_until"),
                "leave_conflict": conflict is not None,
                # A day of the person's own leave is not paid by the
                # schedule - unless a manager recorded what was actually
                # worked that day, which is authoritative.
                "payable": conflict is None or adjustment is not None,
                "adjusted": adjustment is not None,
                "adjustment_reason": adjustment.get("reason") if adjustment else None,
                "adjusted_by_name": adjustment.get("adjusted_by_name") if adjustment else None,
            })
    occurrences.sort(key=lambda o: (o["date"], o["start_time"]))
    return occurrences


@router.get("/schedule/shifts")
async def list_shifts(
    start: str, end: str, user_id: Optional[str] = None, current_user: User = Depends(get_current_user)
):
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        return {"occurrences": []}

    query: Dict[str, Any] = {"company_id": company_id}
    if _can_manage_schedule(current_user):
        if user_id:
            query["user_id"] = user_id
    else:
        # Never trusts a caller-supplied user_id here - a plain team
        # member can only ever see their own shifts, regardless of what
        # the query string asks for.
        query["user_id"] = current_user.user_id

    # A recurring shift's own anchor date can be well before `start` (its
    # occurrences still fall inside the window) - so the DB filter can
    # only narrow by "not already fully past repeat_until", the
    # occurrence-level date filtering happens in _resolve_occurrences.
    query["$or"] = [{"repeat_until": {"$gte": start}}, {"repeat_until": None, "date": {"$lte": end}}]

    shifts = await server.db.work_shifts.find(query, {"_id": 0}).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, start, end)
    # A rate from a person's card is a payroll figure: for whoever keeps
    # the payroll.
    if "manage_payroll" not in set(current_user.permissions or []):
        for occurrence in occurrences:
            if occurrence.get("rate_from_card"):
                occurrence["hourly_rate"] = None
    return {"occurrences": occurrences}


class WorkShiftSaved(WorkShift):
    """The shift as saved, and whether its person was told of the change:
    "sent", "no_account" (they have no account to be told in), or None -
    nothing of theirs to tell (a note, a rate) or their own change."""
    notice: Optional[str] = None


# The changes to one's own shifts shown at once, newest first.
NOTICES_SHOWN = 20


async def _account_of(company_id: Optional[str], key: str) -> Optional[str]:
    """The account of the person a shift is for - none for a person of the
    team without one, or one no longer in the company."""
    if not await people.key_in_company(server.db, company_id, key):
        return None
    if not people.person_id_of(key):
        return key
    person = await people.person_for_key(server.db, company_id, key)
    return (person or {}).get("linked_user_id")


async def _push_notice(notice: dict) -> None:
    """The change in a push to the person's devices, in their app's
    language and on their clock; it opens their schedule on that week. Of
    pay, no amount: a locked phone shows a push to whoever looks at it."""
    user = await server.db.users.find_one({"user_id": notice["user_id"]}, {"_id": 0, "language": 1, "time_format": 1}) or {}
    english = server.app_in_english(user)
    if notices.about_pay(notice):
        title = "Pay" if english else "Заплащане"
    else:
        title = "Schedule change" if english else "Промяна в графика"
    await push_service.send_to_user(
        server.db, notice["user_id"],
        title=title,
        body=notices.text(notice, english, user.get("time_format") == "12h", amount=False),
        data={"type": "schedule", "route": notices.route(notice)},
    )


async def _tell_person(company_id: Optional[str], shift: dict, before: dict, after: Optional[dict],
                       current_user: User, background_tasks: BackgroundTasks) -> Optional[str]:
    """A shift of someone's changed (after) or cancelled (no after): they
    are told - a note kept until they have seen it, on their schedule and
    their Home, and a push. Not of their own change, nor of a note or a
    rate changed (notices.WHEN_FIELDS)."""
    if after is not None and not notices.changed(before, after):
        return None
    account = await _account_of(company_id, shift["user_id"])
    if account == current_user.user_id:
        return None
    if not account:
        return "no_account"
    notice = {
        "id": str(uuid.uuid4()), "company_id": company_id, "user_id": account, "shift_id": shift["id"],
        "before": before, "after": after, "by_user_id": current_user.user_id, "by_name": current_user.name,
        "created_at": datetime.now(timezone.utc), "seen_at": None,
    }
    await server.db.schedule_notices.insert_one(dict(notice))
    background_tasks.add_task(_push_notice, notice)
    return "sent"


async def _tell_pay(company_id: str, payment: dict, kind: str, current_user: User,
                    background_tasks: Optional[BackgroundTasks]) -> Optional[str]:
    """A person's pay for a period marked as paid (or the mark taken back):
    they are told, as of a change to their shifts - not of their own, nor
    one with no account to be told in. "sent", "no_account" or None."""
    account = await _account_of(company_id, payment["user_id"])
    if account == current_user.user_id:
        return None
    if not account:
        return "no_account"
    notice = {
        "id": str(uuid.uuid4()), "company_id": company_id, "user_id": account, "kind": kind,
        "payment_id": payment["id"], "period_start": payment["period_start"], "period_end": payment["period_end"],
        "amount": payment.get("amount", 0), "by_user_id": current_user.user_id, "by_name": current_user.name,
        "created_at": datetime.now(timezone.utc), "seen_at": None,
    }
    await server.db.schedule_notices.insert_one(dict(notice))
    if background_tasks is not None:
        background_tasks.add_task(_push_notice, notice)
    else:
        await _push_notice(notice)
    return "sent"


class SchedulePaymentSaved(SchedulePayment):
    """The payment as made, and whether its person was told of it: "sent",
    "no_account" (no account to be told in), or None - one's own."""
    notice: Optional[str] = None


@router.get("/schedule/notices")
async def my_schedule_notices(request: Request, current_user: User = Depends(get_current_user)):
    """The changes to one's own shifts not seen yet, newest first - in the
    app's language and on one's own clock. Anyone's own: no right needed."""
    if not current_user.company_id:
        return {"notices": []}
    english = error_text.wants_english(request.headers.get("x-app-language"))
    twelve = current_user.time_format == "12h"
    rows = await server.db.schedule_notices.find(
        {"company_id": current_user.company_id, "user_id": current_user.user_id, "seen_at": None}, {"_id": 0},
    ).sort("created_at", -1).to_list(NOTICES_SHOWN)
    return {"notices": [
        {"id": row["id"], "kind": notices.kind(row), "text": notices.text(row, english, twelve),
         "by_name": row.get("by_name") or "", "created_at": notices.when_made(row["created_at"]),
         "date": notices.link_date(row)}
        for row in rows
    ]}


class NoticesSeen(BaseModel):
    """The changes read - those shown; one that came after stays to be
    seen. None: all of one's own."""
    ids: Optional[List[str]] = Field(default=None, max_length=NOTICES_SHOWN)


@router.post("/schedule/notices/seen")
async def schedule_notices_seen(body: Optional[NoticesSeen] = None, current_user: User = Depends(get_current_user)):
    """One's own changes seen: off the schedule and Home."""
    if not current_user.company_id:
        return {"seen": 0}
    query: Dict[str, Any] = {"company_id": current_user.company_id, "user_id": current_user.user_id, "seen_at": None}
    if body is not None and body.ids is not None:
        query["id"] = {"$in": body.ids}
    result = await server.db.schedule_notices.update_many(query, {"$set": {"seen_at": datetime.now(timezone.utc)}})
    return {"seen": result.modified_count}


@router.put("/schedule/shifts/{shift_id}", response_model=WorkShiftSaved)
async def update_shift(shift_id: str, update: WorkShiftUpdate, background_tasks: BackgroundTasks,
                       current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    existing = await server.db.work_shifts.find_one({"id": shift_id, "company_id": company_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Смяната не е намерена")

    # What was sent: a rate or a note sent empty (null) is taken away - the
    # shift then takes the person's own rate - the rest only changes.
    sent = update.model_dump(exclude_unset=True)
    update_data = {k: v for k, v in sent.items() if v is not None or k in CLEARABLE}
    repeat_pattern = update_data.get("repeat_pattern", existing.get("repeat_pattern", "none"))
    anchor = update_data.get("date", existing["date"])
    repeat_until = update_data.get("repeat_until", existing.get("repeat_until"))
    if repeat_pattern == "none":
        repeat_until = None
        if existing.get("repeat_until") is not None or "repeat_until" in update_data:
            update_data["repeat_until"] = None
    _check_day(anchor)
    _check_day(repeat_until)
    # The hours checked when they change - a shift kept from before as it was.
    if "start_time" in update_data or "end_time" in update_data:
        _check_hours(update_data.get("start_time", existing["start_time"]), update_data.get("end_time", existing["end_time"]))
    _check_repeat(repeat_pattern, anchor, repeat_until)

    if update_data:
        await server.db.work_shifts.update_one({"id": shift_id}, {"$set": update_data})
        await audit_service.log_action(
            user_id=current_user.user_id,
            user_name=current_user.name,
            action="update",
            entity_type="work_shift",
            entity_id=shift_id,
            company_id=company_id,
            details={"employee_user_id": existing["user_id"], "changed_fields": update_data},
        )
    updated = await server.db.work_shifts.find_one({"id": shift_id}, {"_id": 0})
    notice = await _tell_person(company_id, existing, notices.shape(existing), notices.shape(updated),
                                current_user, background_tasks)
    return WorkShiftSaved(**updated, notice=notice)


@router.delete("/schedule/shifts/{shift_id}")
async def delete_shift(shift_id: str, background_tasks: BackgroundTasks, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    existing = await server.db.work_shifts.find_one({"id": shift_id, "company_id": company_id}, {"_id": 0})
    if not existing:
        raise HTTPException(status_code=404, detail="Смяната не е намерена")
    await server.db.work_shifts.delete_one({"id": shift_id})
    # Its corrected hours go with it - nothing left pointing at no shift.
    await server.db.shift_adjustments.delete_many({"shift_id": shift_id, "company_id": company_id})
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="delete",
        entity_type="work_shift",
        entity_id=shift_id,
        company_id=company_id,
        details={"employee_user_id": existing["user_id"], "date": existing["date"]},
    )
    notice = await _tell_person(company_id, existing, notices.shape(existing), None, current_user, background_tasks)
    return {"message": "Смяната е изтрита", "notice": notice}


class WorkShiftBulkCreate(BaseModel):
    """One shift for one or more people, on one or more days - a week of
    the same hours in one tap."""
    user_ids: List[str] = Field(min_length=1, max_length=BULK_PEOPLE_MAX)
    dates: List[str] = Field(min_length=1, max_length=BULK_DATES_MAX)
    start_time: str
    end_time: str
    hourly_rate: Optional[float] = Field(default=None, ge=0, le=1000)
    note: Optional[str] = None


class ScheduleWeekCopy(BaseModel):
    """A week's shifts copied to another week - the first days of each."""
    from_start: str
    to_start: str
    user_ids: Optional[List[str]] = None


async def _taken_days(company_id: str, keys: Iterable[str], start: str, end: str) -> Dict[str, set]:
    """The days each person already has a shift on, in the window."""
    keys = list(set(keys))
    if not keys:
        return {}
    shifts = await server.db.work_shifts.find(
        {"company_id": company_id, "user_id": {"$in": keys},
         "$or": [{"repeat_until": {"$gte": start}}, {"repeat_until": None, "date": {"$lte": end}}]},
        {"_id": 0},
    ).to_list(5000)
    taken: Dict[str, set] = {}
    for shift in shifts:
        for day in _expand_shift_occurrences(shift, start, end):
            taken.setdefault(shift["user_id"], set()).add(day)
    return taken


async def _same_shift_days(company_id: str, keys: Iterable[str], start: str, end: str) -> set:
    """(person, day, start, end) of every shift in the window - so a tap
    twice makes no second, identical shift."""
    keys = list(set(keys))
    if not keys:
        return set()
    shifts = await server.db.work_shifts.find(
        {"company_id": company_id, "user_id": {"$in": keys},
         "$or": [{"repeat_until": {"$gte": start}}, {"repeat_until": None, "date": {"$lte": end}}]},
        {"_id": 0},
    ).to_list(5000)
    return {
        (shift["user_id"], day, shift["start_time"], shift["end_time"])
        for shift in shifts for day in _expand_shift_occurrences(shift, start, end)
    }


@router.post("/schedule/shifts/bulk")
async def create_shifts_bulk(payload: WorkShiftBulkCreate, current_user: User = Depends(get_current_user)):
    """The same shift for each person on each day given, each a shift of
    its own (changed or removed one by one). One already there with the
    same hours is not made twice."""
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате активна фирма")
    _check_hours(payload.start_time, payload.end_time)
    days = sorted(set(payload.dates))
    for day in days:
        _check_day(day)
    keys = list(dict.fromkeys(payload.user_ids))
    names: Dict[str, str] = {}
    for key in keys:
        member = await people.key_in_company(server.db, company_id, key)
        if not member:
            raise HTTPException(status_code=404, detail="Потребителят не е намерен в тази фирма")
        names[key] = member["name"]

    already = await _same_shift_days(company_id, keys, days[0], days[-1])
    note = (payload.note or "").strip() or None
    created = [
        WorkShift(
            company_id=company_id, created_by=current_user.user_id, user_id=key, date=day,
            start_time=payload.start_time, end_time=payload.end_time,
            hourly_rate=payload.hourly_rate, note=note,
        )
        for key in keys for day in days
        if (key, day, payload.start_time, payload.end_time) not in already
    ]
    if created:
        await server.db.work_shifts.insert_many([shift.model_dump() for shift in created])
        await audit_service.log_action(
            user_id=current_user.user_id,
            user_name=current_user.name,
            action="create",
            entity_type="work_shift",
            entity_id=created[0].id,
            company_id=company_id,
            details={
                "employees": [names[key] for key in keys], "dates": days,
                "start_time": payload.start_time, "end_time": payload.end_time, "count": len(created),
            },
        )
    return {"created": [shift.model_dump() for shift in created], "skipped": len(keys) * len(days) - len(created)}


@router.post("/schedule/copy-week")
async def copy_schedule_week(payload: ScheduleWeekCopy, current_user: User = Depends(get_current_user)):
    """Last week's shifts again, day for day: each a shift of its own in
    the new week. A day the person already has a shift on, or is on leave,
    is left as it is; one no longer in the team is left out."""
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате активна фирма")
    _check_day(payload.from_start)
    _check_day(payload.to_start)
    source_start = date.fromisoformat(payload.from_start)
    target_start = date.fromisoformat(payload.to_start)
    if source_start == target_start:
        raise HTTPException(status_code=400, detail="Седмицата е същата")
    shift_by = target_start - source_start
    source_end = source_start + timedelta(days=6)
    target_end = target_start + timedelta(days=6)

    query: Dict[str, Any] = {
        "company_id": company_id,
        "$or": [{"repeat_until": {"$gte": source_start.isoformat()}},
                {"repeat_until": None, "date": {"$lte": source_end.isoformat()}}],
    }
    if payload.user_ids:
        query["user_id"] = {"$in": payload.user_ids}
    shifts = await server.db.work_shifts.find(query, {"_id": 0}).to_list(5000)
    keys = {shift["user_id"] for shift in shifts}
    in_team = {key for key in keys if await people.key_in_company(server.db, company_id, key)}
    taken = await _taken_days(company_id, in_team, target_start.isoformat(), target_end.isoformat())
    away = await _leave_by_key(company_id, in_team, target_start.isoformat(), target_end.isoformat())

    created: List[WorkShift] = []
    skipped_busy = skipped_leave = 0
    for shift in sorted(shifts, key=lambda s: (s["date"], s["start_time"])):
        if shift["user_id"] not in in_team:
            continue
        for day in _expand_shift_occurrences(shift, source_start.isoformat(), source_end.isoformat()):
            new_day = (date.fromisoformat(day) + shift_by).isoformat()
            if new_day in taken.get(shift["user_id"], set()):
                skipped_busy += 1
                continue
            if any(entry["start_date"] <= new_day <= entry["end_date"] for entry in away.get(shift["user_id"], [])):
                skipped_leave += 1
                continue
            created.append(WorkShift(
                company_id=company_id, created_by=current_user.user_id, user_id=shift["user_id"], date=new_day,
                start_time=shift["start_time"], end_time=shift["end_time"],
                hourly_rate=shift.get("hourly_rate"), note=shift.get("note"),
            ))
    # Two shifts of one person on one day in the old week both come along.
    if created:
        await server.db.work_shifts.insert_many([shift.model_dump() for shift in created])
        await audit_service.log_action(
            user_id=current_user.user_id,
            user_name=current_user.name,
            action="create",
            entity_type="work_shift",
            entity_id=created[0].id,
            company_id=company_id,
            details={"copied_week": f"{payload.from_start} -> {payload.to_start}", "count": len(created)},
        )
    return {"created": len(created), "skipped_busy": skipped_busy, "skipped_leave": skipped_leave}


def _next_occurrence(shift: dict, after: str) -> Optional[str]:
    """The first day of a repeating shift after the given one, if any."""
    start = (date.fromisoformat(after) + timedelta(days=1)).isoformat()
    end = shift.get("repeat_until") or (date.fromisoformat(after) + timedelta(days=WORK_SHIFT_MAX_HORIZON_DAYS)).isoformat()
    if end < start:
        return None
    days = _expand_shift_occurrences(shift, start, end)
    return days[0] if days else None


@router.post("/schedule/shifts/{shift_id}/occurrences/{occ_date}/detach", response_model=WorkShift)
async def detach_shift_occurrence(shift_id: str, occ_date: str, current_user: User = Depends(get_current_user)):
    """One day of a repeating shift made a shift of its own - to change or
    remove that day only. The days before stay the series they were, the
    days after go on as one from the next day; corrected hours stay with
    their days."""
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    shift = await server.db.work_shifts.find_one({"id": shift_id, "company_id": company_id}, {"_id": 0})
    if not shift:
        raise HTTPException(status_code=404, detail="Смяната не е намерена")
    _check_day(occ_date)
    if occ_date not in _expand_shift_occurrences(shift, occ_date, occ_date):
        raise HTTPException(status_code=400, detail="Тази дата не е част от графика на тази смяна")
    if shift.get("repeat_pattern", "none") == "none":
        return WorkShift(**shift)

    following = _next_occurrence(shift, occ_date)
    day_only = WorkShift(
        company_id=company_id or "", created_by=current_user.user_id, user_id=shift["user_id"], date=occ_date,
        start_time=shift["start_time"], end_time=shift["end_time"],
        hourly_rate=shift.get("hourly_rate"), note=shift.get("note"),
    )
    await server.db.work_shifts.insert_one(day_only.model_dump())
    await server.db.shift_adjustments.update_many(
        {"shift_id": shift_id, "date": occ_date}, {"$set": {"shift_id": day_only.id}},
    )
    if occ_date == shift["date"]:
        # The series begins later: the next day is its first.
        if following:
            await server.db.work_shifts.update_one({"id": shift_id}, {"$set": {"date": following}})
        else:
            await server.db.work_shifts.delete_one({"id": shift_id})
    else:
        before = (date.fromisoformat(occ_date) - timedelta(days=1)).isoformat()
        await server.db.work_shifts.update_one({"id": shift_id}, {"$set": {"repeat_until": before}})
        if following:
            rest = WorkShift(**{
                **{k: v for k, v in shift.items() if k not in ("id", "created_at")},
                "date": following, "created_by": current_user.user_id,
            })
            await server.db.work_shifts.insert_one(rest.model_dump())
            await server.db.shift_adjustments.update_many(
                {"shift_id": shift_id, "date": {"$gt": occ_date}}, {"$set": {"shift_id": rest.id}},
            )
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="update",
        entity_type="work_shift",
        entity_id=shift_id,
        company_id=company_id,
        details={"employee_user_id": shift["user_id"], "detached_day": occ_date},
    )
    return day_only


@router.get("/schedule/summary")
async def get_schedule_summary(
    start: str, end: str, user_id: Optional[str] = None, current_user: User = Depends(get_current_user)
):
    """Total scheduled hours + an estimated gross pay (hours * hourly_rate)
    for one team member over a period - a planning estimate from the
    schedule itself, not a substitute for the real payroll calculation in
    routers/payroll.py (which handles taxes/insurance for a formal
    monthly salary, a different computation entirely)."""
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        return {"total_hours": 0, "estimated_pay": 0, "shift_count": 0, "leave_days_excluded": 0, "on_payroll": False}

    target_user_id = current_user.user_id
    if _can_manage_schedule(current_user) and user_id:
        target_user_id = user_id
    elif not _can_manage_schedule(current_user) and user_id and user_id != current_user.user_id:
        raise HTTPException(status_code=403, detail="Нямате права да виждате чужд график")

    shifts = await server.db.work_shifts.find(
        {"company_id": company_id, "user_id": target_user_id}, {"_id": 0}
    ).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, start, end)

    total_hours, estimated_pay, leave_days = payable_totals(occurrences)
    # One paid by the hour on the payroll: their pay is the payroll's - its
    # estimate here only for whoever keeps the payroll (it shows the rate).
    on_payroll = any(o.get("on_payroll") for o in occurrences)
    if on_payroll and "manage_payroll" in set(current_user.permissions or []):
        # Every paid hour at its rate, rounded once - not two sums each
        # rounded and then added.
        estimated_pay = cents(sum(o["hours"] * (o["hourly_rate"] or 0) for o in occurrences if o.get("payable", True)))
    return {
        "total_hours": total_hours, "estimated_pay": estimated_pay,
        "shift_count": len(occurrences) - leave_days, "leave_days_excluded": leave_days,
        "on_payroll": on_payroll,
    }


@router.get("/schedule/leave")
async def get_schedule_leave(start: str, end: str, current_user: User = Depends(get_current_user)):
    """Approved leave for every person of the team, under their schedule
    key (services/people: their account, or their own record) - lets the
    grid show "on leave" blocks directly. Reuses list_leave's own overlap
    query and manage_budget gate directly rather than re-deriving either."""
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        return {"leave": []}

    leave_entries = await list_leave(start_date=start, end_date=end, current_user=current_user)
    if not leave_entries:
        return {"leave": []}

    employee_ids = list({entry.employee_id for entry in leave_entries})
    employees = await server.db.employees.find(
        {"id": {"$in": employee_ids}, "company_id": company_id}, {"_id": 0, "id": 1, "linked_user_id": 1}
    ).to_list(1000)
    key_by_employee = {e["id"]: people.person_key(e) for e in employees}

    result = []
    for entry in leave_entries:
        user_id = key_by_employee.get(entry.employee_id)
        if not user_id:
            continue
        result.append({
            "id": entry.id,
            "user_id": user_id,
            "employee_name": entry.employee_name,
            "leave_type": entry.leave_type,
            "start_date": entry.start_date,
            "end_date": entry.end_date,
            "note": entry.note,
        })
    return {"leave": result}


@router.put("/schedule/shifts/{shift_id}/occurrences/{occ_date}/adjustment", response_model=ShiftAdjustment)
async def adjust_shift_occurrence(
    shift_id: str, occ_date: str, payload: ShiftAdjustmentCreate, current_user: User = Depends(get_current_user)
):
    """Corrects the hours (and optionally the rate) actually worked on ONE
    occurrence of a shift - for a dispute or an inaccuracy, without
    editing the shift's own template (which would change the plan for
    every other occurrence of the same recurring series too). Re-running
    this for the same (shift_id, occ_date) replaces the previous
    correction rather than stacking a second one."""
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    shift = await server.db.work_shifts.find_one({"id": shift_id, "company_id": company_id}, {"_id": 0})
    if not shift:
        raise HTTPException(status_code=404, detail="Смяната не е намерена")

    # The date must be a real occurrence of this shift, not an arbitrary
    # one - same narrow single-day expansion used by the generic listing,
    # just bounded to one date.
    if occ_date not in _expand_shift_occurrences(shift, occ_date, occ_date):
        raise HTTPException(status_code=400, detail="Тази дата не е част от графика на тази смяна")
    if payload.actual_hours <= 0:
        raise HTTPException(status_code=400, detail="Отработените часове трябва да са положително число")
    if not payload.reason.strip():
        raise HTTPException(status_code=400, detail="Моля, посочете причина за корекцията")

    adjustment = ShiftAdjustment(
        company_id=company_id or "",
        shift_id=shift_id,
        user_id=shift["user_id"],
        date=occ_date,
        actual_hours=payload.actual_hours,
        actual_hourly_rate=payload.actual_hourly_rate,
        reason=payload.reason.strip(),
        adjusted_by=current_user.user_id,
        adjusted_by_name=current_user.name,
    )
    await server.db.shift_adjustments.update_one(
        {"shift_id": shift_id, "date": occ_date},
        {"$set": adjustment.model_dump()},
        upsert=True,
    )
    # A correction to someone's pay is exactly the kind of action
    # GET /audit-logs needs to be able to answer "who changed this, to
    # what, and why" for - same reasoning as logging a role/permission
    # change.
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="update",
        entity_type="shift_adjustment",
        entity_id=shift_id,
        company_id=company_id,
        details={
            "date": occ_date, "employee_user_id": adjustment.user_id,
            "actual_hours": payload.actual_hours, "actual_hourly_rate": payload.actual_hourly_rate,
            "reason": adjustment.reason,
        },
    )
    return adjustment


@router.delete("/schedule/shifts/{shift_id}/occurrences/{occ_date}/adjustment")
async def remove_shift_adjustment(shift_id: str, occ_date: str, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    result = await server.db.shift_adjustments.delete_one(
        {"shift_id": shift_id, "date": occ_date, "company_id": company_id}
    )
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Няма корекция за тази дата")
    return {"message": "Корекцията е премахната - часовете се връщат по график"}


@router.post("/schedule/payments", response_model=SchedulePaymentSaved)
async def create_schedule_payment(payload: SchedulePaymentCreate, background_tasks: BackgroundTasks,
                                  current_user: User = Depends(get_current_user)):
    """Marks a period's scheduled (and any corrected) hours for one team
    member as paid - unlike the formal payroll entries, Work Schedule's
    hours*rate estimate is never counted in business expenses on its
    own, only once a manager explicitly confirms it was actually paid.
    Creates a real off-book expense for the computed amount, so it's
    counted in /statistics/summary like any other cost, and records a
    marker so the same days can't be paid twice."""
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате активна фирма")
    if payload.period_end < payload.period_start:
        raise HTTPException(status_code=400, detail="Крайната дата е преди началната")

    member = await people.key_in_company(server.db, company_id, payload.user_id)
    if not member:
        raise HTTPException(status_code=404, detail="Потребителят не е намерен в тази фирма")
    # One paid by the hour on the payroll is paid through it - once.
    if people.paid_by_the_hour(await people.person_for_key(server.db, company_id, payload.user_id)):
        raise HTTPException(status_code=409, detail="Този човек е на час във „Ведомост“ - часовете му се плащат от нея")

    # A period that overlaps an already-paid one is rejected outright -
    # the same days must never be paid (and expensed) twice.
    overlap = await server.db.schedule_payments.find_one({
        "company_id": company_id, "user_id": payload.user_id,
        "period_start": {"$lte": payload.period_end}, "period_end": {"$gte": payload.period_start},
    })
    if overlap:
        raise HTTPException(status_code=409, detail="Част от този период вече е маркирана като платена")

    shifts = await server.db.work_shifts.find(
        {"company_id": company_id, "user_id": payload.user_id}, {"_id": 0}
    ).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, payload.period_start, payload.period_end)
    total_hours, amount, _ = payable_totals(occurrences)
    if total_hours <= 0 or amount <= 0:
        raise HTTPException(status_code=400, detail="Няма отработени часове с положителна сума за този период")

    if not payload.confirm_double_pay:
        covered = await formal_payroll_months(company_id, payload.user_id, payload.period_start, payload.period_end)
        if covered:
            raise HTTPException(
                status_code=428,
                detail=(
                    f"{member['name']} вече има ведомост за {', '.join(covered)}. Плащането по график ще се "
                    "добави към нея - потвърдете, само ако наистина са две отделни плащания."
                ),
            )

    # The wages fall on the days that were worked - one record per day -
    # so every report puts them where they belong (and a period across two
    # months splits between them), counted with payroll, not off-book.
    pay_by_day: Dict[str, float] = {}
    for occ in occurrences:
        if occ.get("payable", True):
            pay_by_day[occ["date"]] = pay_by_day.get(occ["date"], 0.0) + occ["hours"] * (occ["hourly_rate"] or 0)
    payment_id = str(uuid.uuid4())
    # Each day what the running total grows by that day: the days add up to
    # the total paid exactly, none more than a cent from its own exact pay -
    # the same days, to the cent, as the schedule's cells and the message
    # from the person's card show them for the period.
    days = sorted(pay_by_day.items())
    expenses = [
        NonInvoiceExpense(
            user_id=current_user.user_id,
            company_id=company_id,
            description=f"Заплата по график - {member['name']}",
            amount=share,
            date=day,
            kind=SCHEDULE_WAGES,
            schedule_payment_id=payment_id,
        )
        for (day, _), share in zip(days, cents_that_add_up(amount for _, amount in days)) if share > 0
    ]
    # Never needed now: the days add up by how they are split.
    drift = cents(amount - sum(e.amount for e in expenses))
    if expenses and drift:
        expenses[-1].amount = cents(expenses[-1].amount + drift)
    if expenses:
        await server.db.expenses.insert_many([e.model_dump() for e in expenses])

    payment = SchedulePayment(
        id=payment_id,
        company_id=company_id,
        user_id=payload.user_id,
        user_name=member["name"],
        period_start=payload.period_start,
        period_end=payload.period_end,
        total_hours=total_hours,
        amount=amount,
        expense_id=expenses[0].id if expenses else "",
        expense_ids=[e.id for e in expenses],
        paid_by=current_user.user_id,
        paid_by_name=current_user.name,
    )
    await server.db.schedule_payments.insert_one(payment.model_dump())

    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="create",
        entity_type="schedule_payment",
        entity_id=payment.id,
        company_id=company_id,
        details={
            "employee": member["name"], "period": f"{payload.period_start} - {payload.period_end}",
            "amount": amount, "total_hours": total_hours,
        },
    )
    # The person is told - the amount in the app only.
    told = await _tell_pay(company_id, payment.model_dump(), notices.PAID, current_user, background_tasks)
    return SchedulePaymentSaved(**payment.model_dump(), notice=told)


@router.get("/schedule/payments")
async def list_schedule_payments(
    start: str, end: str, user_id: Optional[str] = None, current_user: User = Depends(get_current_user)
):
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        return {"payments": []}

    query: Dict[str, Any] = {"company_id": company_id, "period_start": {"$lte": end}, "period_end": {"$gte": start}}
    # What others were paid is the payroll's, as marking it is; anyone
    # sees their own.
    if "manage_payroll" in set(current_user.permissions or []):
        if user_id:
            query["user_id"] = user_id
    else:
        query["user_id"] = current_user.user_id

    payments = await server.db.schedule_payments.find(query, {"_id": 0}).sort("period_start", 1).to_list(ALL_ROWS)
    return {"payments": payments}


@router.delete("/schedule/payments/{payment_id}")
async def delete_schedule_payment(payment_id: str, background_tasks: BackgroundTasks,
                                  current_user: User = Depends(get_current_user)):
    """Undoes a payment marker AND removes the expense it created - a
    whole reversal, not a partial one, so the two collections never
    drift out of sync."""
    require_permission(current_user, "manage_payroll")
    company_id, _ = await get_company_scope(current_user)
    payment = await server.db.schedule_payments.find_one({"id": payment_id, "company_id": company_id}, {"_id": 0})
    if not payment:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    await server.db.expenses.delete_many({"schedule_payment_id": payment_id, "company_id": company_id})
    if payment.get("expense_id"):  # a payment from before wages were split by day
        await server.db.expenses.delete_one({"id": payment["expense_id"], "company_id": company_id})
    await server.db.schedule_payments.delete_one({"id": payment_id})
    # Told it was paid, the person is told it no longer is - a push of it
    # may have been read already; the note of it, if still unread, goes.
    told = await server.db.schedule_notices.find_one(
        {"company_id": company_id, "payment_id": payment_id, "kind": notices.PAID}, {"_id": 0, "id": 1, "seen_at": 1},
    )
    if told:
        if told.get("seen_at") is None:
            await server.db.schedule_notices.delete_one({"id": told["id"]})
        await _tell_pay(company_id, payment, notices.PAID_UNDONE, current_user, background_tasks)
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="delete",
        entity_type="schedule_payment",
        entity_id=payment_id,
        company_id=company_id,
        details={
            "employee": payment["user_name"], "period": f"{payment['period_start']} - {payment['period_end']}",
            "amount": payment["amount"],
        },
    )
    return {"message": "Плащането е отменено"}
