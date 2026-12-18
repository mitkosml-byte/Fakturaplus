"""The business's calendar: every dated thing in one place, each opening
its own screen - nothing entered twice. What it shows is what the program
already keeps, under the rights of whoever looks:

- the calendar's own events, personal and shared (routers/collaboration);
- the business's deadlines, with their repeats (routers/deadlines) - for
  whoever keeps them (the right manage_budget, not a role);
- money due: supplier invoices by their due date, what customers owe, the
  invoices that repeat, the recurring expenses, the payroll's pay day and
  the personal notebook - server.dated_money, the very count the cash flow
  projects; each for whoever may see it on its own screen;
- the VAT by the 14th, for a VAT-registered business;
- leave, sick leave and holiday work - all for whoever keeps the absences,
  one's own for anyone;
- one's own shifts, and for whoever keeps the schedule who is on each day;
- the team's birthdays (services/people) and the public holidays.

An item is a line with its day and, when the viewer may open it, the
screen it lives on."""
from fastapi import APIRouter
from server import *
import server

from routers.deadlines import add_months, deadline_view, keeps_deadlines, step_months
from services import cash_flow as cash_flow_service
from services import day_card as dc
from services import people
from services.month_names import MONTHS_BG, MONTHS_EN

router = APIRouter(prefix="/api")

# A month on the screen with the days around it.
MAX_DAYS = 62
# The order of a day's lines.
_ORDER = {"days": 0, "deadlines": 1, "money": 2, "events": 3, "team": 4}
# A payment's name when it has none of its own, in English.
_LABELS_EN = {
    "Доставчик": "Supplier", "Клиент": "Customer", "Периодичен разход": "Recurring expense",
    "Лично плащане": "Personal payment",
}


def _item(kind: str, group: str, day: date, title: str, key: str, **extra: Any) -> dict:
    item = {
        "id": f"{kind}:{key}:{day.isoformat()}", "kind": kind, "group": group, "date": day.isoformat(),
        "title": title, "time": None, "until": None, "detail": None, "amount": None,
        "overdue": False, "done": False, "route": None, "ref": None,
    }
    item.update(extra)
    return item


def _short(day: date) -> str:
    return day.strftime("%d.%m")


def _label(label: str) -> str:
    return tr(label, _LABELS_EN.get(label, label))


def _days(first: date, last: date) -> List[date]:
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


async def _events(user: User, company_id: str, first: date, last: date) -> List[dict]:
    """The calendar's own events: one's personal ones and the shared."""
    events = await server.db.calendar_events.find(
        {
            "company_id": company_id, "$or": [{"visibility": "shared"}, {"creator_id": user.user_id}],
            "event_date": {"$gte": first.isoformat(), "$lte": last.isoformat()},
        },
        {"_id": 0},
    ).to_list(ALL_ROWS)
    items = []
    for event in events:
        day = business_day(event.get("event_date"))
        if day is not None:
            items.append(_item("event", "events", day, event.get("title") or "", event["id"],
                               time=event.get("event_time"), detail=event.get("description") or None, ref=event))
    return items


def _deadline_dates(deadline: dict, last: date) -> List[date]:
    """The deadline's current date and its repeats up to `last`."""
    try:
        day = date.fromisoformat(deadline["due_date"])
    except (KeyError, TypeError, ValueError):
        return []
    months = step_months(deadline)
    anchor = int(deadline.get("anchor_day") or day.day)
    dates = [day]
    while months and len(dates) < 400:
        following = add_months(dates[-1], months, anchor)
        if following > last:
            break
        dates.append(following)
    return dates


async def _deadlines(scope: dict, first: date, last: date, today: date) -> List[dict]:
    """The business's deadlines: the current date (late, when it passed),
    the repeats after it and the dates already marked done."""
    items = []
    for deadline in await server.db.deadlines.find(scope, {"_id": 0}).to_list(ALL_ROWS):
        route = f"/deadlines?id={deadline['id']}"
        ref = {"category": deadline.get("category") or "other"}
        amount = -float(deadline["amount"]) if deadline.get("amount") else None
        if deadline.get("is_active", True):
            late = deadline_view(deadline, today)["status"] == "overdue"
            for index, day in enumerate(_deadline_dates(deadline, last)):
                if first <= day <= last:
                    items.append(_item("deadline", "deadlines", day, deadline.get("title") or "", deadline["id"],
                                       amount=amount, overdue=index == 0 and late, route=route,
                                       detail=tr("повтаря се", "repeats") if index > 0 else None, ref=ref))
        for done in deadline.get("done_history") or []:
            done_day = business_day(done.get("due_date"))
            if done_day is not None and first <= done_day <= last:
                items.append(_item("deadline", "deadlines", done_day, deadline.get("title") or "", f"{deadline['id']}:done",
                                   done=True, route=route, detail=tr("изпълнен", "done"), ref=ref))
    return items


async def _money(user: User, company: dict, company_id: str, scope: dict, first: date, last: date, today: date) -> List[dict]:
    """Money due, each kind for whoever may see it on its own screen - the
    same count as the cash flow (server.dated_money)."""
    perms = set(user.permissions or [])
    visibility = get_financial_visibility(user)
    cash = sees_cash_flow(user)
    modules = company_modules(company)
    kinds = set()
    if "manage_invoices" in perms or cash:
        kinds.add(cash_flow_service.INVOICE)
    if "add_revenue" in perms or cash:
        kinds.add(cash_flow_service.RECEIVABLE)
    if modules["billing"] and ("issue_invoices" in perms or cash):
        kinds.add(cash_flow_service.SUBSCRIPTION)
    if "manage_budget" in perms or cash:
        kinds.add(cash_flow_service.RECURRING)
    if modules["payroll"] and visibility.get("payroll"):
        kinds.add(cash_flow_service.PAYROLL)
    if visibility.get("personal_wallet"):
        kinds.add(cash_flow_service.PERSONAL)
    if not kinds:
        return []
    fallback = "/cash-flow" if cash else None
    items = []
    for money in await dated_money(company_id, scope, user, company, today, last, kinds, from_day=first):
        if money.due is None or not (first <= money.due <= last):
            continue
        late = money.due < today and money.kind in (cash_flow_service.INVOICE, cash_flow_service.RECEIVABLE, cash_flow_service.RECURRING)
        amount = round(money.amount, 2)
        name = _label(money.label)
        if money.kind == cash_flow_service.INVOICE:
            items.append(_item("payable", "money", money.due, tr(f"За плащане: {name}", f"To pay: {name}"), money.ref or name,
                               amount=amount, overdue=late,
                               route=f"/invoices?invoiceId={money.ref}" if "manage_invoices" in perms and money.ref else fallback))
        elif money.kind == cash_flow_service.RECEIVABLE:
            items.append(_item("receivable", "money", money.due, tr(f"Да получим от {name}", f"Due from {name}"), money.ref or name,
                               amount=amount, overdue=late, route="/receivables" if "add_revenue" in perms else fallback))
        elif money.kind == cash_flow_service.SUBSCRIPTION:
            items.append(_item("subscription", "money", money.due, tr(f"Повтаряща се фактура: {name}", f"Repeating invoice: {name}"),
                               name, amount=amount, route="/recurring-invoices" if "issue_invoices" in perms else fallback))
        elif money.kind == cash_flow_service.RECURRING:
            items.append(_item("recurring", "money", money.due, name, money.ref or name, amount=amount, overdue=late,
                               detail=tr("периодичен разход", "recurring expense"),
                               route="/budget" if "manage_budget" in perms else fallback))
        elif money.kind == cash_flow_service.PAYROLL:
            items.append(_item("payroll", "money", money.due, tr("Заплати и осигуровки", "Salaries and insurance"), "payroll",
                               amount=amount, route="/pay-run"))
        elif money.kind == cash_flow_service.PERSONAL:
            items.append(_item("personal", "money", money.due, name, money.ref or name, amount=amount,
                               detail=tr("лично плащане", "personal payment"), route="/personal-expenses?tab=wallet"))
    return items


async def _vat(user: User, company: dict, company_id: str, scope: dict, first: date, last: date, today: date) -> List[dict]:
    """The VAT by the 14th: its day for whoever sees the statistics, what is
    due for whoever sees the money ahead."""
    perms = set(user.permissions or [])
    cash = sees_cash_flow(user)
    if not company_vat_registered(company) or not ("view_statistics" in perms or cash):
        return []
    items = []
    for day in _days(first, last):
        if day.day != 14:
            continue
        month = date(day.year, day.month, 1) - timedelta(days=1)
        amount = None
        if cash and month.replace(day=1) <= today:
            totals = await period_totals(company_id, scope, user.user_id, counted_period(Period.month(month.year, month.month)))
            vat = round(vat_due_of(totals), 2)
            amount = -vat if vat > 0 else None
        items.append(_item("vat", "money", day, tr(f"ДДС за {MONTHS_BG[month.month - 1]}", f"VAT for {MONTHS_EN[month.month - 1]}"),
                           f"{month.year}-{month.month:02d}", amount=amount,
                           detail=tr("справка-декларация и плащане до 14-о", "return and payment by the 14th"),
                           route="/cash-flow" if cash else "/stats"))
    return items


async def _absences(user: User, company_id: str, scope: dict, first: date, last: date) -> List[dict]:
    """Leave, sick leave and holiday work: everyone's for whoever keeps the
    absences, one's own for anyone else."""
    keeper = "manage_budget" in set(user.permissions or [])
    who: Dict[str, Any] = {}
    if not keeper:
        own = await people.person_for_key(server.db, company_id, user.user_id)
        if not own:
            return []
        who = {"employee_id": own["id"]}
    leaves = await server.db.employee_leave.find(
        {**scope, **who, "start_date": {"$lte": last.isoformat()}, "end_date": {"$gte": first.isoformat()}},
        {"_id": 0, "id": 1, "employee_id": 1, "employee_name": 1, "leave_type": 1, "start_date": 1, "end_date": 1},
    ).to_list(ALL_ROWS)
    worked = await server.db.employee_holiday_work.find(
        {**scope, **who, "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}},
        {"_id": 0, "id": 1, "employee_id": 1, "employee_name": 1, "date": 1, "holiday_name": 1},
    ).to_list(ALL_ROWS)
    # One person, one name: the team's, as in its list.
    ids = list({row["employee_id"] for row in leaves + worked if row.get("employee_id")})
    names = {
        person["id"]: person.get("name") or ""
        for person in await server.db.employees.find({"company_id": company_id, "id": {"$in": ids}}, {"_id": 0, "id": 1, "name": 1}).to_list(ALL_ROWS)
    } if ids else {}
    items = []
    for leave in leaves:
        start, end = business_day(leave.get("start_date")), business_day(leave.get("end_date"))
        if start is None or end is None:
            continue
        name = names.get(leave.get("employee_id")) or leave.get("employee_name") or ""
        sick = leave.get("leave_type") == "sick"
        span = _short(start) if start == end else f"{_short(start)} – {_short(end)}"
        if sick:
            title = tr(f"Болничен: {name}", f"Sick leave: {name}")
        elif leave.get("leave_type") == "unpaid":
            title = tr(f"Неплатена отпуска: {name}", f"Unpaid leave: {name}")
        else:
            title = tr(f"Отпуска: {name}", f"Leave: {name}")
        items.append(_item("sick" if sick else "leave", "team", max(start, first), title, leave["id"],
                           until=min(end, last).isoformat(), detail=span,
                           route=f"/employee-absences?tab={'sick' if sick else 'leave'}" if keeper else None))
    for entry in worked:
        day = business_day(entry.get("date"))
        if day is None:
            continue
        name = names.get(entry.get("employee_id")) or entry.get("employee_name") or ""
        items.append(_item("holiday_work", "team", day, tr(f"Работа на празник: {name}", f"Holiday work: {name}"), entry["id"],
                           route="/employee-absences?tab=holiday" if keeper else None))
    return items


async def _shifts(user: User, company_id: str, first: date, last: date) -> List[dict]:
    """One's own shifts; for whoever keeps the schedule, who else is on each day."""
    from routers.schedule import _can_manage_schedule, _resolve_occurrences
    keeper = _can_manage_schedule(user)
    query: Dict[str, Any] = {
        "company_id": company_id,
        "$or": [{"repeat_until": {"$gte": first.isoformat()}}, {"repeat_until": None, "date": {"$lte": last.isoformat()}}],
    }
    if not keeper:
        query["user_id"] = user.user_id
    shifts = await server.db.work_shifts.find(query, {"_id": 0}).to_list(5000)
    occurrences = await _resolve_occurrences(shifts, company_id, first.isoformat(), last.isoformat()) if shifts else []
    items = []
    others: Dict[str, List[str]] = {}
    for occurrence in occurrences:
        if occurrence.get("leave_conflict"):
            continue
        day = business_day(occurrence.get("date"))
        if day is None:
            continue
        hours = f"{occurrence['start_time']}–{occurrence['end_time']}"
        if occurrence.get("user_id") == user.user_id:
            items.append(_item("shift", "team", day, tr("Вашата смяна", "Your shift"), f"{occurrence.get('shift_id') or hours}",
                               time=occurrence["start_time"], detail=hours, route=f"/work-schedule?date={day.isoformat()}"))
        elif keeper:
            others.setdefault(day.isoformat(), []).append(dc.first_name(occurrence.get("user_name")) or "?")
    for day_text, names in others.items():
        unique = sorted(set(names))
        more = len(unique) - 3
        listed = ", ".join(unique[:3]) + (tr(f" и още {more}", f" and {more} more") if more > 0 else "")
        items.append(_item("shifts", "team", date.fromisoformat(day_text), tr(f"На смяна: {listed}", f"On shift: {listed}"), "team",
                           detail=tr(f"{len(unique)} души", f"{len(unique)} people") if len(unique) > 1 else None,
                           route=f"/work-schedule?date={day_text}"))
    return items


def _birthday_in(birthday: str, year: int) -> Optional[date]:
    """The day a "MM-DD" birthday falls on in a year (29 February on the 28th in a common one)."""
    try:
        month, dom = int(birthday[:2]), int(birthday[3:])
        return date(year, month, dom)
    except (ValueError, IndexError):
        if birthday[:5] == "02-29":
            return date(year, 2, 28)
        return None


async def _birthdays(user: User, company: dict, company_id: str, first: date, last: date) -> List[dict]:
    """The team's birthdays - shown to everyone in it, as on the day card."""
    chat = "/messages" if company_modules(company)["team"] and "team_collaboration" in set(user.permissions or []) else None
    items = []
    for person in await people.birthdays(server.db, company_id):
        for year in range(first.year, last.year + 1):
            day = _birthday_in(person["birthday"], year)
            if day is not None and first <= day <= last:
                name = dc.first_name(person["name"]) or person["name"]
                mine = person["key"] == user.user_id
                items.append(_item("birthday", "team", day,
                                   tr("Вашият рожден ден 🎂", "Your birthday 🎂") if mine else tr(f"Рожден ден: {name}", f"Birthday: {name}"),
                                   person["key"], route=chat))
    return items


async def _holidays(user: User, company_id: str, first: date, last: date) -> List[dict]:
    """Public holidays and the business's own days off or extra working days."""
    closed_weekdays, exceptions = await get_closed_days_lookup(company_id)
    route = "/closed-days" if "manage_company" in set(user.permissions or []) else None
    items = []
    for day in _days(first, last):
        text = day.isoformat()
        name = server._holiday_name_for_date(text)
        closed = is_date_closed(text, closed_weekdays, exceptions)
        if name:
            items.append(_item("holiday", "days", day, tr(name, "Public holiday"), "holiday", route=route,
                               detail=tr("почиваме" if closed else "работим по график", "closed" if closed else "open as scheduled")))
        elif text in exceptions:
            items.append(_item("day_off" if closed else "day_on", "days", day,
                               tr("Почивен ден", "Day off") if closed else tr("Работен ден", "Working day"), "exception", route=route))
    return items


@router.get("/calendar")
async def get_calendar(start: str, end: str, language: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """Everything dated between two days, for whoever looks - see the module."""
    try:
        first, last = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="Невалиден период")
    if last < first or (last - first).days > MAX_DAYS:
        raise HTTPException(status_code=400, detail="Невалиден период")
    company_id, scope = await get_company_scope(current_user)
    perms = set(current_user.permissions or [])
    can = {"events": bool(company_id) and "team_collaboration" in perms, "deadlines": bool(company_id) and keeps_deadlines(current_user)}
    if not company_id:
        return {"start": first.isoformat(), "end": last.isoformat(), "today": today_local().isoformat(), "items": [], "can": can}
    company = await server.db.companies.find_one({"id": company_id}, {"_id": 0}) or {}
    today = today_local()
    words = server._SIGNALS_ENGLISH.set(language == "en")
    try:
        items: List[dict] = []
        if can["events"]:
            items += await _events(current_user, company_id, first, last)
        if can["deadlines"]:
            items += await _deadlines(scope, first, last, today)
        items += await _money(current_user, company, company_id, scope, first, last, today)
        items += await _vat(current_user, company, company_id, scope, first, last, today)
        modules = company_modules(company)
        if modules["team"] or modules["payroll"]:
            items += await _absences(current_user, company_id, scope, first, last)
        if modules["team"]:
            items += await _shifts(current_user, company_id, first, last)
        items += await _birthdays(current_user, company, company_id, first, last)
        items += await _holidays(current_user, company_id, first, last)
    finally:
        server._SIGNALS_ENGLISH.reset(words)
    items.sort(key=lambda item: (item["date"], _ORDER[item["group"]], item.get("time") or "", item["title"]))
    return {"start": first.isoformat(), "end": last.isoformat(), "today": today.isoformat(), "items": items, "can": can}
