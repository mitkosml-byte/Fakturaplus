"""Module 1 audit finding - extracted from the former monolithic server.py.
Shares server.py's db/models/helpers/services via `from server import *`;
`db` and `AI_FEATURES_ENABLED` are the two globals tests/startup reassign
after module load, so this file always accesses them as `server.db` /
`server.AI_FEATURES_ENABLED` (qualified), never via the star-import, to
stay correct when server.py's test fixture monkeypatches them. Also
explicitly imports every underscore-prefixed helper in server.py, since
`import *` never pulls those in regardless."""
from fastapi import APIRouter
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
)
import server
from routers.locations import require_location
from services import day_card as dc
from services import people
from pymongo.errors import DuplicateKeyError

router = APIRouter(prefix="/api")

@router.get("/payroll/rates")
async def get_payroll_rates(
    year: Optional[int] = None, month: Optional[int] = None, current_user: User = Depends(get_current_user),
):
    """The rates in effect in a month (this month unless given), with every
    dated version."""
    require_permission(current_user, "manage_payroll")
    company_id, _ = await get_company_scope(current_user)
    if month is not None and not 1 <= month <= 12:
        raise HTTPException(status_code=400, detail="Невалиден месец")
    return await get_payroll_rates_dict(company_id, year, month)

@router.put("/payroll/rates")
async def update_payroll_rates(request: Request, current_user: User = Depends(get_current_user)):
    """Saves the rates from a month on ("effective_from", "YYYY-MM"; this
    month unless given): a payroll of an earlier month keeps the rates of
    its own time. Saving the same month again corrects that version."""
    require_permission(current_user, "manage_payroll")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате фирма")

    body = await request.json()
    try:
        update_data = {k: float(v) for k, v in body.items() if k in DEFAULT_PAYROLL_RATES}
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Невалидна стойност на ставка")
    if any(value < 0 for value in update_data.values()):
        raise HTTPException(status_code=400, detail="Ставките не може да са отрицателни")
    effective_from = str(body.get("effective_from") or today_local().strftime("%Y-%m"))
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", effective_from):
        raise HTTPException(status_code=400, detail="Невалиден месец „в сила от“")

    existing = await server.db.payroll_rates.find_one({"company_id": company_id}, {"_id": 0})
    # Never saved before: the built-in rates stand for every month until now.
    known = payroll_rate_versions(existing) or [{**DEFAULT_PAYROLL_RATES, "effective_from": RATES_FROM_THE_START}]
    versions = [v for v in known if v["effective_from"] != effective_from]
    # A new version starts from the one in effect then, with what was changed.
    base = rates_in_effect(known, effective_from)
    new_version = {**{k: base.get(k, DEFAULT_PAYROLL_RATES[k]) for k in DEFAULT_PAYROLL_RATES}, **update_data,
                   "effective_from": effective_from}
    versions = sorted(versions + [new_version], key=lambda version: version["effective_from"])
    current = rates_in_effect(versions, today_local().strftime("%Y-%m"))
    stored = {**{k: current[k] for k in DEFAULT_PAYROLL_RATES}, "versions": versions}
    if existing:
        await server.db.payroll_rates.update_one({"company_id": company_id}, {"$set": stored})
    else:
        await server.db.payroll_rates.insert_one({"company_id": company_id, **stored})
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="update", entity_type="payroll_rates",
        entity_id=company_id, company_id=company_id, details={"effective_from": effective_from, **update_data},
    )
    return await get_payroll_rates_dict(company_id)


@router.delete("/payroll/rates/{effective_from}")
async def delete_payroll_rates_version(effective_from: str, current_user: User = Depends(get_current_user)):
    """Removes a dated version entered by mistake - never the only one."""
    require_permission(current_user, "manage_payroll")
    company_id, _ = await get_company_scope(current_user)
    existing = await server.db.payroll_rates.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    versions = payroll_rate_versions(existing)
    left = [v for v in versions if v["effective_from"] != effective_from]
    if len(left) == len(versions):
        raise HTTPException(status_code=404, detail="Няма ставки в сила от този месец")
    if not left:
        raise HTTPException(status_code=400, detail="Това са единствените ставки - променете ги, вместо да ги триете")
    current = rates_in_effect(left, today_local().strftime("%Y-%m"))
    await server.db.payroll_rates.update_one(
        {"company_id": company_id}, {"$set": {**{k: current[k] for k in DEFAULT_PAYROLL_RATES}, "versions": left}},
    )
    return await get_payroll_rates_dict(company_id)

TEAM_RIGHTS = {"manage_payroll", "manage_users"}
# Who manages access adds a person and keeps their name, position, birthday
# and whether they still work here; pay, leave days, location, the hire date
# and removing the card stay with payroll.
TEAM_FIELDS = ("name", "position", "birthday", "active")
PERSON_HAS_ACCOUNT_LEFT = (
    "Този човек още влиза в приложението. Първо спрете достъпа му в „Екип“, "
    "после го отбележете като напуснал."
)
PERSON_HAS_ACCOUNT_DELETE = (
    "Този човек има профил в приложението. Махнете достъпа му в „Екип“, после го изтрийте - "
    "или го отбележете като напуснал."
)


HOURLY_RATE_NEEDED = "Посочете ставката на час"
NO_HOURS = "Няма изработени часове за месеца - въведете ги или ги добавете в графика"
# What the way a person is paid is made of.
PAY_TERMS = ("agreement_type", "hourly_rate", "base_salary")


def _hourly_terms(agreement: Any, rate: Optional[float]) -> bool:
    """Whether these are pay by the hour - refused without a rate."""
    if agreement != PayrollAgreementType.HOURLY.value:
        return False
    if not (rate or 0) > 0:
        raise HTTPException(status_code=400, detail=HOURLY_RATE_NEEDED)
    return True


def _require_team_right(current_user: User) -> set:
    """A person of the team is added or changed by who manages access or
    payroll; their pay only by who has payroll."""
    granted = set(current_user.permissions or [])
    if not TEAM_RIGHTS & granted:
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")
    return granted


@router.post("/employees", response_model=Employee)
async def create_employee(employee: EmployeeCreate, current_user: User = Depends(get_current_user)):
    """A person added to the team - the one place people are added. An
    account is never tied by hand: it becomes a person's through the
    invitation sent for them, or by its name (services/people)."""
    granted = _require_team_right(current_user)
    company_id, scope = await get_company_scope(current_user)
    employee.linked_user_id = None
    if "manage_payroll" not in granted:
        employee = EmployeeCreate(name=employee.name, position=employee.position)
    employee.location_id = await require_location(company_id, employee.location_id)
    # By the hour: a rate, no monthly salary; monthly: no rate.
    if _hourly_terms(employee.agreement_type, employee.hourly_rate):
        employee.base_salary = 0
    else:
        employee.hourly_rate = None

    employee_obj = Employee(user_id=current_user.user_id, company_id=company_id, **employee.model_dump())
    await server.db.employees.insert_one(employee_obj.model_dump())
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="create",
        entity_type="employee",
        entity_id=employee_obj.id,
        company_id=company_id,
        details={"name": employee_obj.name, "base_salary": employee_obj.base_salary},
    )
    return employee_obj

@router.get("/employees", response_model=List[EmployeeOut])
async def get_employees(active_only: bool = False, current_user: User = Depends(get_current_user)):
    # The one list of the team (services/people): what Екип, payroll,
    # absences, the schedule and the pay run all pick people from. Every
    # account that works here is in it; salaries only for who has payroll,
    # emails only for who manages access.
    granted = set(current_user.permissions or [])
    if not {"manage_payroll", "manage_budget", "manage_users"} & granted:
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")
    # Uses the same get_company_scope-based scope as update/delete_employee
    # and the payroll endpoints below (not simple_scope_query) - otherwise a
    # legacy pre-company-id employee record would still be reachable by ID
    # through those, but invisible in this very list (Module 1 audit finding).
    company_id, scope = await get_company_scope(current_user)

    query = dict(scope)
    if active_only:
        query["active"] = True

    await people.sync_company(server.db, company_id)
    employees = await server.db.employees.find(query, {"_id": 0}).sort("name", 1).to_list(1000)
    if "manage_payroll" not in granted:
        for e in employees:
            e["base_salary"] = 0
            e["food_vouchers"] = 0
            e["additional_insurance"] = 0
            e["hourly_rate"] = None
    accounts = {m["user_id"]: m for m in await people.members(server.db, company_id)} if company_id else {}
    invited = set(await server.db.invitations.distinct(
        "employee_id", {"company_id": company_id, "status": "pending", "employee_id": {"$ne": None}},
    )) if company_id else set()
    out = []
    for e in employees:
        account = accounts.get(e.get("linked_user_id") or "")
        out.append(EmployeeOut(
            **e,
            key=people.person_key(e),
            has_account=bool(account),
            role=(account or {}).get("role"),
            picture=(account or {}).get("picture"),
            email=(account or {}).get("email") if account and "manage_users" in granted else None,
            invited=e["id"] in invited,
        ))
    return out

async def _signs_in(employee_id: str, company_id: Optional[str], scope: Dict[str, Any]) -> bool:
    """Whether the person is tied to an account that is still in the company."""
    person = await server.db.employees.find_one({"id": employee_id, **scope}, {"_id": 0, "linked_user_id": 1})
    if not person or not person.get("linked_user_id") or not company_id:
        return False
    return person["linked_user_id"] in {m["user_id"] for m in await people.members(server.db, company_id)}


async def _cancel_invitations(company_id: Optional[str], employee_id: str) -> None:
    """A waiting invitation for one who left or was removed opens nothing."""
    if company_id:
        await server.db.invitations.update_many(
            {"company_id": company_id, "employee_id": employee_id, "status": "pending"},
            {"$set": {"status": "cancelled"}},
        )


@router.put("/employees/{employee_id}", response_model=Employee)
async def update_employee(employee_id: str, update: EmployeeUpdate, current_user: User = Depends(get_current_user)):
    granted = _require_team_right(current_user)
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    # An account is tied only through an invitation or its name.
    update_data.pop("linked_user_id", None)
    if "manage_payroll" not in granted and any(field not in TEAM_FIELDS for field in update_data):
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")
    if "birthday" in update_data and update_data["birthday"] and not dc.valid_birthday(update_data["birthday"]):
        raise HTTPException(status_code=400, detail="Невалидна дата - ден и месец")
    company_id, scope = await get_company_scope(current_user)
    leaves = update_data.get("active") is False
    # One who still signs in would vanish from the team while keeping
    # access: access ends first.
    if leaves and await _signs_in(employee_id, company_id, scope):
        raise HTTPException(status_code=409, detail=PERSON_HAS_ACCOUNT_LEFT)
    if "location_id" in update_data:
        # "" takes them off any location.
        update_data["location_id"] = await require_location(company_id, update_data["location_id"])
    if set(PAY_TERMS) & set(update_data):
        # By the hour: a rate, no monthly salary; monthly: no rate.
        current = await server.db.employees.find_one({"id": employee_id, **scope}, {"_id": 0}) or {}
        agreement = update_data.get("agreement_type", current.get("agreement_type") or PayrollAgreementType.GROSS.value)
        if _hourly_terms(agreement, update_data.get("hourly_rate", current.get("hourly_rate"))):
            update_data["base_salary"] = 0
        elif "agreement_type" in update_data or "base_salary" in update_data:
            update_data["hourly_rate"] = None
    result = await server.db.employees.update_one({"id": employee_id, **scope}, {"$set": update_data})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    if leaves:
        await _cancel_invitations(company_id, employee_id)
    employee = await server.db.employees.find_one({"id": employee_id}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="update",
        entity_type="employee",
        entity_id=employee_id,
        company_id=company_id,
        details={"name": employee["name"], "changed_fields": update_data},
    )
    return Employee(**employee)

class JoinAccount(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)


@router.post("/employees/{employee_id}/account")
async def join_employee_account(employee_id: str, payload: JoinAccount, current_user: User = Depends(get_current_user)):
    """A card and an account of the team that are the same person, made one
    (services/people.join_account) - by who manages access."""
    require_permission(current_user, "manage_users")
    company_id, _ = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=400, detail="Нямате активна фирма")
    try:
        joined = await people.join_account(server.db, company_id, employee_id, payload.user_id)
    except people.JoinError as refused:
        raise HTTPException(status_code=409, detail=str(refused))
    if not joined:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="update",
        entity_type="employee",
        entity_id=employee_id,
        company_id=company_id,
        details={"joined_account": payload.user_id},
    )
    return {"ok": True}


@router.delete("/employees/{employee_id}")
async def delete_employee(employee_id: str, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)
    existing = await server.db.employees.find_one({"id": employee_id, **scope}, {"_id": 0, "name": 1, "linked_user_id": 1})
    if not existing:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    # With an account it would come straight back (services/people).
    if await _signs_in(employee_id, company_id, scope):
        raise HTTPException(status_code=409, detail=PERSON_HAS_ACCOUNT_DELETE)
    await server.db.employees.delete_one({"id": employee_id, **scope})
    await _cancel_invitations(company_id, employee_id)
    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="delete",
        entity_type="employee",
        entity_id=employee_id,
        company_id=company_id,
        details={"name": existing["name"]},
    )
    return {"message": "Служителят е изтрит"}

@router.post("/payroll/preview")
async def preview_payroll(entry: PayrollEntryCreate, current_user: User = Depends(get_current_user)):
    """Изчислява разбивка без да записва - за преглед преди потвърждение."""
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)
    employee = await server.db.employees.find_one({"id": entry.employee_id, **scope}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")

    rates = await get_payroll_rates_dict(company_id, entry.period_year, entry.period_month)
    # By the hour: the month's hours (the schedule's, unless given) at the rate.
    return await payroll_breakdown_for(
        company_id, employee, entry.period_year, entry.period_month, rates,
        amount=_entry_amount(entry, employee), hours=entry.hours, bonus=entry.bonus_amount,
    )


def _entry_amount(entry: PayrollEntryCreate, employee: dict) -> Optional[float]:
    """The monthly amount given for this entry - the net when agreed in
    hand - or None for the person's own salary."""
    if employee.get("agreement_type") == "net" and entry.net_target is not None:
        return entry.net_target
    return entry.gross_amount

@router.post("/payroll")
async def create_payroll_entry(entry: PayrollEntryCreate, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)
    # The person tied to their account first - their schedule pay is under it.
    await people.sync_company(server.db, company_id)
    employee = await server.db.employees.find_one({"id": entry.employee_id, **scope}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")

    rates = await get_payroll_rates_dict(company_id, entry.period_year, entry.period_month)
    breakdown = await payroll_breakdown_for(
        company_id, employee, entry.period_year, entry.period_month, rates,
        amount=_entry_amount(entry, employee), hours=entry.hours, bonus=entry.bonus_amount,
    )
    if employee.get("agreement_type") == PayrollAgreementType.HOURLY.value and not breakdown.get("hours"):
        raise HTTPException(status_code=400, detail=NO_HOURS)

    existing = await server.db.payroll_entries.find_one({
        "employee_id": entry.employee_id,
        "period_month": entry.period_month,
        "period_year": entry.period_year,
    })
    if existing:
        raise HTTPException(status_code=409, detail="Вече има ведомост за този служител за този месец")

    if company_id and not entry.confirm_double_pay:
        from routers.schedule import schedule_paid_months
        if await schedule_paid_months(company_id, employee, entry.period_year, entry.period_month):
            raise HTTPException(
                status_code=428,
                detail=(
                    f"{employee['name']} вече е платен(а) по график за дни от {entry.period_month:02d}.{entry.period_year}. "
                    "Ведомостта ще се добави към това плащане - потвърдете, само ако наистина са две отделни плащания."
                ),
            )

    doc = {
        "id": str(uuid.uuid4()),
        "user_id": current_user.user_id,
        "company_id": company_id,
        "employee_id": entry.employee_id,
        "employee_name": employee["name"],
        "period_month": entry.period_month,
        "period_year": entry.period_year,
        "bonus_amount": round(entry.bonus_amount, 2),
        "agreement_type": employee.get("agreement_type") or PayrollAgreementType.GROSS.value,
        "notes": entry.notes,
        "image_base64": entry.image_base64,
        "created_at": datetime.now(timezone.utc),
        # Whether this specific record should count toward total business
        # expenses (get_payroll_cost_for_period) - on by default, since
        # that's the real formal payroll cost. Lets the owner/accountant
        # explicitly exclude one entry (e.g. a draft, or one already
        # accounted for elsewhere) without deleting the record itself.
        "counted_in_expenses": True,
        **breakdown,
    }
    try:
        await server.db.payroll_entries.insert_one(doc)
    except DuplicateKeyError:
        # Two saves at once: the unique index lets only one through.
        raise HTTPException(status_code=409, detail="Вече има ведомост за този служител за този месец")

    await audit_service.log_action(
        user_id=current_user.user_id,
        user_name=current_user.name,
        action="create",
        entity_type="payroll",
        entity_id=doc["id"],
        company_id=company_id,
        details={"employee": employee["name"], "period": f"{entry.period_month}/{entry.period_year}", "total_employer_cost": breakdown["total_employer_cost"]}
    )

    doc.pop("_id", None)
    doc.pop("image_base64", None)
    return doc

@router.get("/payroll")
async def get_payroll_entries(
    year: Optional[int] = None,
    month: Optional[int] = None,
    current_user: User = Depends(get_current_user)
):
    require_permission(current_user, "manage_payroll")
    company_id, _ = await get_company_scope(current_user)

    query = simple_scope_query(company_id, current_user.user_id)
    if year:
        query["period_year"] = year
    if month:
        query["period_month"] = month

    entries = await server.db.payroll_entries.find(query, {"_id": 0, "image_base64": 0}).sort([("period_year", -1), ("period_month", -1)]).to_list(ALL_ROWS)
    return entries

@router.put("/payroll/{entry_id}/counted-in-expenses")
async def set_payroll_entry_counted_in_expenses(entry_id: str, request: Request, current_user: User = Depends(get_current_user)):
    """Toggles whether this one payroll entry counts toward total business
    expenses (get_payroll_cost_for_period) - gives the owner/accountant
    explicit control per entry, same reasoning as Work Schedule's own
    pay-as-expense toggle, without needing to delete/recreate the record."""
    require_permission(current_user, "manage_payroll")
    body = await request.json()
    counted = body.get("counted_in_expenses")
    if not isinstance(counted, bool):
        raise HTTPException(status_code=400, detail="counted_in_expenses трябва да е true/false")
    _, scope = await get_company_scope(current_user)
    result = await server.db.payroll_entries.update_one(
        {"id": entry_id, **scope}, {"$set": {"counted_in_expenses": counted}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    return {"counted_in_expenses": counted}

@router.delete("/payroll/{entry_id}")
async def delete_payroll_entry(entry_id: str, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)
    entry: Dict[str, Any] = dict(await server.db.payroll_entries.find_one({"id": entry_id, **scope}, {"_id": 0}) or {})
    result = await server.db.payroll_entries.delete_one({"id": entry_id, **scope})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    # Deleting a payroll entry changes every expense figure: it leaves a
    # trace, with the whole record so it can be put back.
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="delete",
        entity_type="payroll", entity_id=entry_id, company_id=company_id,
        details={
            "employee": entry.get("employee_name"),
            "period": f"{entry.get('period_month')}/{entry.get('period_year')}",
            "total_employer_cost": entry.get("total_employer_cost"),
            "snapshot": entry, "restored": False,
        },
    )
    return {"message": "Записът е изтрит"}

# ===================== PAYROLL PDF IMPORT (ведомост от счетоводителя) =====================

class PayrollImportEntryPreview(BaseModel):
    name: str
    egn: Optional[str] = None
    position: Optional[str] = None
    gross_amount: float
    insurance_base: float
    employee_contributions: float
    employer_contributions: float
    income_tax: float
    other_deductions: float = 0
    net_amount: float
    matched_employee_id: Optional[str] = None
    matched_employee_name: Optional[str] = None
    match_confidence: float = 0
    already_imported: bool = False

class PayrollImportPreviewResponse(BaseModel):
    period_month: int
    period_year: int
    entries: List[PayrollImportEntryPreview]

class PayrollImportCommitEntry(BaseModel):
    employee_id: str
    period_month: int = Field(ge=1, le=12)
    period_year: int
    gross_amount: float = Field(gt=0)
    insurance_base: float = Field(ge=0)
    employee_contributions: float = Field(ge=0)
    employer_contributions: float = Field(ge=0)
    income_tax: float = Field(ge=0)
    other_deductions: float = Field(default=0, ge=0)
    net_amount: float = Field(ge=0)

class PayrollImportCommitRequest(BaseModel):
    entries: List[PayrollImportCommitEntry]

# Below this, a fuzzy name match is treated as "no confident suggestion" -
# the UI still lets the user pick an employee manually, this just controls
# whether a dropdown opens pre-filled or empty.
MIN_PAYROLL_IMPORT_MATCH_CONFIDENCE = 0.5

def _match_payroll_import_entries(
    parsed_entries: List[dict], employees: List[dict], employees_with_existing_entry: set
) -> List[dict]:
    """Fuzzy-matches each parsed ведомост entry to one of the company's own
    Employee records by name - the only identifying field both sides share
    (the PDF's ЕГН is shown back to the user for visual confirmation but
    never persisted; Employee itself carries no такова поле). Same
    _compare_key/_similarity normalization already used for supplier-name
    matching elsewhere, kept here as its own pure function so it's testable
    without a live Anthropic call. employees_with_existing_entry is a set
    of employee_ids that already have a payroll_entries doc for this exact
    period, so a re-import of the same ведомост is flagged before commit
    rather than silently creating a duplicate."""
    previews = []
    for entry in parsed_entries:
        entry_key = _compare_key(entry["name"])
        best_id = None
        best_name = None
        best_score = 0.0
        for emp in employees:
            score = _similarity(entry_key, _compare_key(emp["name"]))
            if score > best_score:
                best_score = score
                best_id = emp["id"]
                best_name = emp["name"]
        matched = best_score >= MIN_PAYROLL_IMPORT_MATCH_CONFIDENCE
        matched_id = best_id if matched else None
        previews.append({
            **entry,
            "matched_employee_id": matched_id,
            "matched_employee_name": best_name if matched else None,
            "match_confidence": round(best_score, 2),
            "already_imported": bool(matched_id and matched_id in employees_with_existing_entry),
        })
    return previews

# Generous for a multi-page, multi-employee ведомост PDF exported straight
# from accounting software - these are small (text + a couple of logos),
# nowhere near a scanned-photo invoice's size.
MAX_PAYROLL_PDF_BYTES = 15 * 1024 * 1024

@router.post("/payroll/import/preview", response_model=PayrollImportPreviewResponse)
@limiter.limit("10/minute")
async def preview_payroll_import(request: Request, file: UploadFile = File(...), current_user: User = Depends(get_current_user)):
    """Parses the accountant's own ведомост PDF (one of the two standard
    layouts - see PAYROLL_IMPORT_SYSTEM_PROMPT) via Claude's native PDF
    understanding, fuzzy-matches each parsed person to a company Employee
    record, and returns a preview for the user to confirm/adjust - nothing
    is written to the database here, exactly like /ocr/scan's own
    preview-before-save contract for invoices."""
    require_permission(current_user, "manage_payroll")
    if not server.AI_FEATURES_ENABLED:
        raise HTTPException(status_code=503, detail="AI разпознаването временно не е налично. Моля, въведете данните ръчно.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Празен файл")
    if len(content) > MAX_PAYROLL_PDF_BYTES:
        raise HTTPException(status_code=413, detail="Файлът е твърде голям (макс. 15MB).")

    company_id, scope = await get_company_scope(current_user)
    pdf_base64 = base64.b64encode(content).decode()

    # One credit for reading the file, given back if nothing comes of it.
    hold = await server.take_ai_credit(company_id, current_user, "payroll_import")
    try:
        return await _read_payroll_pdf(pdf_base64, company_id, scope)
    except BaseException:
        await server.give_ai_credit_back(hold)
        raise


async def _read_payroll_pdf(pdf_base64: str, company_id: Optional[str], scope: Dict[str, Any]) -> PayrollImportPreviewResponse:
    try:
        response = await anthropic_client.messages.parse(  # type: ignore[union-attr]  # guarded by the AI_FEATURES_ENABLED check above; anthropic_client is non-None whenever that is true
            model="claude-opus-5-5",
            max_tokens=8000,
            system=PAYROLL_IMPORT_SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_base64}},  # type: ignore[list-item]  # plain dict matching DocumentBlockParam's shape; the SDK's content union is stricter than a dict literal can satisfy
                    {"type": "text", "text": "Извлечи всички лица от тази ведомост за заплати."}
                ]
            }],
            output_format=ClaudePayrollImportExtraction,
        )
        await log_ai_usage(company_id, "payroll_import", response)
        extracted = response.parsed_output
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Payroll import parse failed: {str(e)}")
        raise HTTPException(status_code=500, detail="Грешка при разпознаване на ведомостта")

    if extracted is None or not extracted.entries:
        raise HTTPException(status_code=422, detail="Не успяхме да разпознаем лица във ведомостта. Моля, проверете файла или въведете данните ръчно.")

    employees = await server.db.employees.find(scope, {"_id": 0, "id": 1, "name": 1}).to_list(1000)
    existing = await server.db.payroll_entries.find(
        {**scope, "period_month": extracted.period_month, "period_year": extracted.period_year},
        {"_id": 0, "employee_id": 1},
    ).to_list(1000)
    employees_with_existing_entry = {e["employee_id"] for e in existing}

    parsed_dicts = [e.model_dump() for e in extracted.entries]
    enriched = _match_payroll_import_entries(parsed_dicts, employees, employees_with_existing_entry)

    return PayrollImportPreviewResponse(
        period_month=extracted.period_month,
        period_year=extracted.period_year,
        entries=[PayrollImportEntryPreview(**e) for e in enriched],
    )

@router.post("/payroll/import/commit")
async def commit_payroll_import(payload: PayrollImportCommitRequest, current_user: User = Depends(get_current_user)):
    """Creates one payroll_entries doc per confirmed entry, carrying the
    accountant's own real breakdown through verbatim (no calculate_payroll
    re-derivation) - the entries list here is exactly what the user
    confirmed/edited on top of the preview, each tied to an employee_id
    they picked explicitly."""
    require_permission(current_user, "manage_payroll")
    company_id, scope = await get_company_scope(current_user)

    imported = 0
    skipped = []
    for entry in payload.entries:
        employee = await server.db.employees.find_one({"id": entry.employee_id, **scope}, {"_id": 0})
        if not employee:
            skipped.append({"employee_id": entry.employee_id, "message": "Служителят не е намерен"})
            continue

        existing = await server.db.payroll_entries.find_one({
            "employee_id": entry.employee_id,
            "period_month": entry.period_month,
            "period_year": entry.period_year,
        })
        if existing:
            skipped.append({"employee_id": entry.employee_id, "message": f"Вече има ведомост за {employee['name']} за {entry.period_month}/{entry.period_year}"})
            continue

        total_employer_cost = round(
            entry.gross_amount + entry.employer_contributions
            + employee.get("food_vouchers", 0) + employee.get("additional_insurance", 0),
            2,
        )
        doc = {
            "id": str(uuid.uuid4()),
            "user_id": current_user.user_id,
            "company_id": company_id,
            "employee_id": entry.employee_id,
            "employee_name": employee["name"],
            "period_month": entry.period_month,
            "period_year": entry.period_year,
            "bonus_amount": 0.0,
            "notes": "Импортирано от ведомост на счетоводителя",
            "image_base64": None,
            "created_at": datetime.now(timezone.utc),
            "counted_in_expenses": True,
            "source": "accountant_import",
            "gross_amount": round(entry.gross_amount, 2),
            "insurance_base": round(entry.insurance_base, 2),
            "employee_contributions": round(entry.employee_contributions, 2),
            "employer_contributions": round(entry.employer_contributions, 2),
            "income_tax": round(entry.income_tax, 2),
            "other_deductions": round(entry.other_deductions, 2),
            "net_amount": round(entry.net_amount, 2),
            "food_vouchers": round(employee.get("food_vouchers", 0), 2),
            "additional_insurance": round(employee.get("additional_insurance", 0), 2),
            "total_employer_cost": total_employer_cost,
        }
        try:
            await server.db.payroll_entries.insert_one(doc)
        except DuplicateKeyError:
            skipped.append({"employee_id": entry.employee_id, "message": f"Вече има ведомост за {employee['name']} за {entry.period_month}/{entry.period_year}"})
            continue
        await audit_service.log_action(
            user_id=current_user.user_id,
            user_name=current_user.name,
            action="create",
            entity_type="payroll",
            entity_id=doc["id"],
            company_id=company_id,
            details={
                "employee": employee["name"],
                "period": f"{entry.period_month}/{entry.period_year}",
                "total_employer_cost": total_employer_cost,
                "source": "accountant_import",
            },
        )
        imported += 1

    return {"imported": imported, "skipped": skipped, "total": len(payload.entries)}

@router.get("/holidays")
async def get_holidays(year: int, current_user: User = Depends(get_current_user)):
    """Официалният календар на неработните дни за годината - публична
    информация, не се филтрира по фирма."""
    return get_bulgarian_public_holidays(year)

@router.post("/employees/holiday-work", response_model=EmployeeHolidayWork)
async def create_holiday_work(payload: EmployeeHolidayWorkCreate, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    employee = await _get_employee_for_company(payload.employee_id, company_id, current_user)

    holiday_name = _holiday_name_for_date(payload.date)
    if not holiday_name:
        raise HTTPException(status_code=400, detail="Избраната дата не е официален празник")

    entry = EmployeeHolidayWork(
        company_id=company_id or "",
        user_id=current_user.user_id,
        employee_id=payload.employee_id,
        employee_name=employee["name"],
        date=payload.date,
        holiday_name=holiday_name,
        note=payload.note,
    )
    await server.db.employee_holiday_work.insert_one(entry.model_dump())
    return entry

@router.get("/employees/holiday-work", response_model=List[EmployeeHolidayWork])
async def list_holiday_work(start_date: Optional[str] = None, end_date: Optional[str] = None, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    query = dict(scope)
    if start_date or end_date:
        query["date"] = {}
        if start_date:
            query["date"]["$gte"] = start_date
        if end_date:
            query["date"]["$lte"] = end_date
    entries = await server.db.employee_holiday_work.find(query, {"_id": 0}).sort("date", 1).to_list(10000)
    return [EmployeeHolidayWork(**e) for e in entries]

@router.delete("/employees/holiday-work/{entry_id}")
async def delete_holiday_work(entry_id: str, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    result = await server.db.employee_holiday_work.delete_one({"id": entry_id, **scope})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    return {"message": "Записът е изтрит"}

def _leave_day(value: Optional[str]) -> str:
    """A leave's first or last day, as "YYYY-MM-DD"."""
    try:
        day = business_day(value)
    except ValueError:
        day = None
    if day is None:
        raise HTTPException(status_code=400, detail="Невалидна дата")
    return day.isoformat()


def _leave_period(start: Optional[str], end: Optional[str]) -> Tuple[str, str]:
    first, last = _leave_day(start), _leave_day(end)
    if last < first:
        raise HTTPException(status_code=400, detail="Крайната дата е преди началната")
    return first, last


def _sick_sheet(leave_type: LeaveType, sheet_number: Optional[str], sick_reason: Any, is_continuation: Any) -> Dict[str, Any]:
    """A sick leave's sheet as the employer gets it - its number, the reason
    and whether it continues an earlier sheet. Another kind of leave has no
    sheet. Nothing about health is kept: no diagnosis, no personal number."""
    if leave_type != LeaveType.SICK:
        return {"sheet_number": None, "sick_reason": None, "is_continuation": False}
    number = " ".join(str(sheet_number or "").split()) or None
    return {
        "sheet_number": number,
        "sick_reason": SickReason(sick_reason).value if sick_reason else None,
        "is_continuation": bool(is_continuation),
    }


@router.post("/employees/leave", response_model=EmployeeLeave)
async def create_leave(payload: EmployeeLeaveCreate, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    company_id, _ = await get_company_scope(current_user)
    employee = await _get_employee_for_company(payload.employee_id, company_id, current_user)
    start_date, end_date = _leave_period(payload.start_date, payload.end_date)

    entry = EmployeeLeave(
        company_id=company_id or "",
        user_id=current_user.user_id,
        employee_id=payload.employee_id,
        employee_name=employee["name"],
        leave_type=payload.leave_type,
        start_date=start_date,
        end_date=end_date,
        note=(payload.note or "").strip() or None,
        **_sick_sheet(payload.leave_type, payload.sheet_number, payload.sick_reason, payload.is_continuation),
    )
    await server.db.employee_leave.insert_one(entry.model_dump())
    return entry


@router.put("/employees/leave/{entry_id}", response_model=EmployeeLeave)
async def update_leave(entry_id: str, payload: EmployeeLeaveUpdate, current_user: User = Depends(get_current_user)):
    """A leave entry corrected: its days, kind, note or sick-leave sheet -
    say the sheet's number added once the sheet arrives. What is sent
    changes; a note, number or reason sent empty is cleared."""
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    entry = await server.db.employee_leave.find_one({"id": entry_id, **scope}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    sent = payload.model_dump(exclude_unset=True)
    for kept in ("leave_type", "start_date", "end_date", "is_continuation"):
        if sent.get(kept) is None:
            sent.pop(kept, None)
    updated = {**entry, **sent}
    leave_type = LeaveType(updated["leave_type"])
    start_date, end_date = _leave_period(updated.get("start_date"), updated.get("end_date"))
    changes: Dict[str, Any] = {
        "leave_type": leave_type.value,
        "start_date": start_date,
        "end_date": end_date,
        "note": (updated.get("note") or "").strip() or None,
        **_sick_sheet(leave_type, updated.get("sheet_number"), updated.get("sick_reason"), updated.get("is_continuation")),
    }
    await server.db.employee_leave.update_one({"id": entry_id, **scope}, {"$set": changes})
    return EmployeeLeave(**{**entry, **changes})

@router.get("/employees/leave-balance")
async def get_leave_balance(year: Optional[int] = None, current_user: User = Depends(get_current_user)):
    """Each active employee's paid leave in a year: carried over, the
    year's own days, used, planned and what remains - in working days."""
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    today = today_local()
    year = year or today.year
    employees = await server.db.employees.find({**scope, "active": True}, {"_id": 0}).sort("name", 1).to_list(1000)
    leave = await server.db.employee_leave.find(
        {**scope, "leave_type": LeaveType.PAID.value, "start_date": {"$lte": f"{year}-12-31"}}, {"_id": 0},
    ).to_list(ALL_ROWS)
    by_employee: Dict[str, List[dict]] = {}
    for entry in leave:
        by_employee.setdefault(entry.get("employee_id") or "", []).append(entry)
    return [employee_leave_balance(e, by_employee.get(e["id"], []), year, today) for e in employees]


@router.put("/employees/{employee_id}/leave-settings", response_model=Employee)
async def update_leave_settings(employee_id: str, payload: LeaveSettingsUpdate, current_user: User = Depends(get_current_user)):
    """An employee's paid leave days a year, and the unused days carried
    into a year - by whoever keeps the absences."""
    require_permission(current_user, "manage_budget")
    company_id, scope = await get_company_scope(current_user)
    update: Dict[str, Any] = {}
    if payload.annual_leave_days is not None:
        update["annual_leave_days"] = payload.annual_leave_days
    if payload.carryover_year is not None:
        update["leave_carryover"] = {"year": payload.carryover_year, "days": payload.carryover_days or 0.0}
    if not update:
        raise HTTPException(status_code=400, detail="Няма промени")
    result = await server.db.employees.update_one({"id": employee_id, **scope}, {"$set": update})
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    employee = await server.db.employees.find_one({"id": employee_id, **scope}, {"_id": 0})
    if not employee:
        raise HTTPException(status_code=404, detail="Служителят не е намерен")
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="update", entity_type="employee",
        entity_id=employee_id, company_id=company_id, details={"name": employee.get("name"), "leave": update},
    )
    if "manage_payroll" not in set(current_user.permissions or []):
        employee.update(base_salary=0, food_vouchers=0, additional_insurance=0)
    return Employee(**employee)


@router.get("/employees/leave", response_model=List[EmployeeLeave])
async def list_leave(start_date: Optional[str] = None, end_date: Optional[str] = None, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    query = dict(scope)
    # Overlap match - a leave period only needs to intersect the requested
    # window, not fall entirely inside it (e.g. leave spanning month-end).
    if start_date:
        query["end_date"] = {"$gte": start_date}
    if end_date:
        query["start_date"] = {"$lte": end_date}
    entries = await server.db.employee_leave.find(query, {"_id": 0}).sort("start_date", 1).to_list(10000)
    return [EmployeeLeave(**e) for e in entries]

@router.delete("/employees/leave/{entry_id}")
async def delete_leave(entry_id: str, current_user: User = Depends(get_current_user)):
    require_permission(current_user, "manage_budget")
    _, scope = await get_company_scope(current_user)
    result = await server.db.employee_leave.delete_one({"id": entry_id, **scope})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    return {"message": "Записът е изтрит"}
