"""The business's suppliers, each with a card - as its customers have.

A supplier was only a name on invoices: what the business bought from it,
what is left to pay, at what prices, on which days it delivers and which
recurring expenses come from it were each on a screen of their own. Now
every supplier of the business's invoices has one record, made by itself
the first time its invoices are listed - one per EIK, or per name for one
without - holding what the owner adds (EIK, VAT number, address, phone,
email, IBAN, notes); and its card gathers the rest from where it is kept.

The name stays the one on its invoices (they are matched by it, or by the
EIK), so it is not edited here.

The ordering plan (routers/price_tracking) names each supplier's card,
phone and email, so an order is a tap from the supplier; and the card says
what was ordered from it and still waits for its delivery."""
import asyncio
from collections import Counter

from pymongo.errors import BulkWriteError, DuplicateKeyError

from fastapi import APIRouter
from server import *
from server import _compare_key
import server

from services import deliveries as dl
from services.item_units import eik_key

router = APIRouter(prefix="/api")

_locks: Dict[str, asyncio.Lock] = {}
DETAIL_FIELDS = ("eik", "vat_number", "address", "phone", "email", "iban", "notes")
SUPPLIER_NOT_FOUND = "Доставчикът не е намерен"


class SupplierUpdate(BaseModel):
    eik: Optional[str] = Field(default=None, max_length=20)
    vat_number: Optional[str] = Field(default=None, max_length=20)
    address: Optional[str] = Field(default=None, max_length=300)
    phone: Optional[str] = Field(default=None, max_length=50)
    email: Optional[str] = Field(default=None, max_length=200)
    iban: Optional[str] = Field(default=None, max_length=40)
    notes: Optional[str] = Field(default=None, max_length=1000)


def _may_see(user: User) -> bool:
    return bool({"manage_invoices", "view_statistics"} & set(user.permissions or []))


def _require_see(user: User) -> None:
    if not _may_see(user):
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")


def _theirs(record: dict, name: Optional[str], eik: Optional[str]) -> bool:
    """Whether a name and EIK (of an invoice, a price, a recurring expense)
    are this supplier's: the same EIK when both have one, else the same name."""
    mine, theirs = eik_key(record.get("eik")), eik_key(eik)
    if mine and theirs:
        return mine == theirs
    key = _compare_key(name or "")
    return bool(key) and key == _compare_key(record.get("name") or "")


def _owner_finder(records: List[dict]):
    """Which record an invoice belongs to - by its EIK first, else its name."""
    by_eik = {eik_key(r.get("eik")): r for r in records if eik_key(r.get("eik"))}
    by_name: Dict[str, dict] = {}
    for record in records:
        by_name.setdefault(_compare_key(record.get("name") or ""), record)

    def owner(name: Optional[str], eik: Optional[str]) -> Optional[dict]:
        key = eik_key(eik)
        if key and key in by_eik:
            return by_eik[key]
        record = by_name.get(_compare_key(name or ""))
        if record and key and eik_key(record.get("eik")) and eik_key(record.get("eik")) != key:
            return None  # the same name, another business
        return record
    return owner


async def sync_suppliers(company_id: str, scope: dict) -> List[dict]:
    """Every supplier of the business's invoices has its record - once."""
    lock = _locks.setdefault(company_id, asyncio.Lock())
    async with lock:
        records = await server.db.suppliers.find({"company_id": company_id}, {"_id": 0}).to_list(ALL_ROWS)
        seen: Dict[Tuple[str, str], dict] = {}
        for invoice in await server.db.invoices.find(scope, {"_id": 0, "supplier": 1, "supplier_eik": 1}).to_list(ALL_ROWS):
            name = (invoice.get("supplier") or "").strip()
            key = _compare_key(name)
            if not key:
                continue
            eik = eik_key(invoice.get("supplier_eik"))
            entry = seen.setdefault((key, eik), {"name": name, "eik": eik or None})
            entry["name"] = entry["name"] or name
        made: List[dict] = []
        taken = {eik_key(r.get("eik")) for r in records if eik_key(r.get("eik"))}
        # With its EIK first: a name seen with and without one is one supplier, with it.
        for entry in sorted(seen.values(), key=lambda e: e["eik"] is None):
            same = next((record for record in records + made if _theirs(record, entry["name"], entry["eik"])), None)
            if same is not None:
                # A card without an EIK gets the one its invoices carry.
                if entry["eik"] and not eik_key(same.get("eik")) and entry["eik"] not in taken:
                    same["eik"] = entry["eik"]
                    taken.add(entry["eik"])
                    if same not in made:
                        try:
                            await server.db.suppliers.update_one({"id": same["id"]}, {"$set": {"eik": entry["eik"]}})
                        except DuplicateKeyError:
                            same["eik"] = None  # another card took the EIK meanwhile
                continue
            if entry["eik"]:
                taken.add(entry["eik"])
            record = {
                "id": str(uuid.uuid4()), "company_id": company_id, "name": entry["name"], "eik": entry["eik"],
                **{field: None for field in DETAIL_FIELDS if field != "eik"}, "created_at": datetime.now(timezone.utc),
            }
            made.append(record)
        if made and not await insert_new(made):
            # Another server made some of them meanwhile: theirs stand.
            return await server.db.suppliers.find({"company_id": company_id}, {"_id": 0}).to_list(ALL_ROWS)
        return records + made


async def insert_new(made: List[dict]) -> bool:
    """The new supplier cards - all but one another server has just made
    with the same EIK (one card per EIK). False when some were refused."""
    try:
        await server.db.suppliers.insert_many([dict(record) for record in made], ordered=False)
    except BulkWriteError as error:
        if any(problem.get("code") != 11000 for problem in error.details.get("writeErrors", [])):
            raise
        return False
    return True


async def records_for(company_id: str, scope: dict, names: List[str]) -> Dict[str, dict]:
    """The supplier record of each name, as invoices and prices carry it -
    the records made from the invoices first when one is missing. A name
    with no invoice behind it has none."""
    wanted = sorted({name for name in names if name})
    owner = _owner_finder(await server.db.suppliers.find({"company_id": company_id}, {"_id": 0}).to_list(ALL_ROWS))
    if any(owner(name, None) is None for name in wanted):
        owner = _owner_finder(await sync_suppliers(company_id, scope))
    found = {name: owner(name, None) for name in wanted}
    return {name: record for name, record in found.items() if record}


async def _orders(company_id: str, owner, supplier_id: str) -> dict:
    """What was ordered from this supplier and still waits for its
    delivery, and a delivery of it that came without something ordered -
    as the ordering plan has them (its groups go by the name on the prices)."""
    from routers.price_tracking import reorder_plan
    plan = await reorder_plan(company_id, with_quantities=False)
    waiting: List[dict] = []
    missing: Optional[dict] = None
    for group in plan["suppliers"]:
        if (owner(group["supplier"], None) or {}).get("id") != supplier_id:
            continue
        for item in group["items"]:
            if item.get("status") == "ordered" and item.get("ordered"):
                waiting.append({
                    "item_name": item["item_name"], "ordered_at": item["ordered"]["at"],
                    "ordered_by": item["ordered"].get("by"), "delivery": item["ordered"].get("delivery"),
                })
        if group.get("missing") and (missing is None or group["missing"]["date"] > missing["date"]):
            missing = group["missing"]
    waiting.sort(key=lambda entry: (entry["ordered_at"], entry["item_name"]), reverse=True)
    return {"waiting": waiting, "missing": missing}


def _view(record: dict) -> dict:
    return {key: record.get(key) for key in ("id", "name", *DETAIL_FIELDS)}


@router.get("/suppliers")
async def list_suppliers(search: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """The suppliers with what was bought from each, when last, and what is
    left to pay - the biggest first."""
    _require_see(current_user)
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        return []
    records = await sync_suppliers(company_id, scope)
    owner = _owner_finder(records)
    today = today_local()
    totals: Dict[str, Dict[str, Any]] = {r["id"]: {"total": 0.0, "count": 0, "last": None, "unpaid": 0.0, "overdue": 0.0} for r in records}
    invoices = await server.db.invoices.find(
        scope, {"_id": 0, "supplier": 1, "supplier_eik": 1, "total_amount": 1, "date": 1, "document_type": 1, "is_paid": 1,
                "payment_method": 1, "payment_due_date": 1, "paid_amount": 1, "credited_amount": 1},
    ).to_list(ALL_ROWS)
    for invoice in invoices:
        record = owner(invoice.get("supplier"), invoice.get("supplier_eik"))
        if not record:
            continue
        entry = totals[record["id"]]
        entry["total"] += float(invoice.get("total_amount") or 0)
        if invoice.get("document_type") != CREDIT_NOTE:
            entry["count"] += 1
        day = business_day(invoice.get("date"))
        if day and (entry["last"] is None or day > entry["last"]):
            entry["last"] = day
        if not invoice.get("is_paid") and invoice.get("payment_method") == "bank_transfer":
            left = invoice_left(invoice)
            if left > 0:
                entry["unpaid"] += left
                due = business_day(invoice.get("payment_due_date"))
                if due and due < today:
                    entry["overdue"] += left
    words = (search or "").strip().lower()
    shown = [r for r in records if not words or words in (r.get("name") or "").lower() or words in (r.get("eik") or "")]
    shown.sort(key=lambda r: -totals[r["id"]]["total"])
    return [
        {
            **_view(record), "total": round(totals[record["id"]]["total"], 2), "invoice_count": totals[record["id"]]["count"],
            "last_date": totals[record["id"]]["last"].isoformat() if totals[record["id"]]["last"] else None,
            "unpaid": round(totals[record["id"]]["unpaid"], 2), "overdue": round(totals[record["id"]]["overdue"], 2),
        }
        for record in shown
    ]


async def _record(company_id: str, scope: dict, supplier_id: str) -> dict:
    record = await server.db.suppliers.find_one({"id": supplier_id, "company_id": company_id}, {"_id": 0})
    if not record:
        raise HTTPException(status_code=404, detail=SUPPLIER_NOT_FOUND)
    return record


@router.get("/suppliers/{supplier_id}/card")
async def get_supplier_card(supplier_id: str, current_user: User = Depends(get_current_user)):
    """One supplier at a glance: bought and left to pay, the invoices open
    and the last ones, the prices of what is bought from it, the days it
    delivers on, the recurring expenses that come from it - and, for whoever
    sees the ordering plan, what was ordered from it and still waits."""
    _require_see(current_user)
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=404, detail=SUPPLIER_NOT_FOUND)
    record = await _record(company_id, scope, supplier_id)
    records = await server.db.suppliers.find({"company_id": company_id}, {"_id": 0}).to_list(ALL_ROWS)
    owner = _owner_finder(records)
    today = today_local()
    invoices = [
        invoice for invoice in await server.db.invoices.find(
            scope, {"_id": 0, "image_base64": 0, "image_base64s": 0, "items": 0},
        ).to_list(ALL_ROWS)
        if (owner(invoice.get("supplier"), invoice.get("supplier_eik")) or {}).get("id") == supplier_id
    ]
    invoices.sort(key=lambda invoice: (business_day(invoice.get("date")) or date.min, str(invoice.get("invoice_number") or "")), reverse=True)
    purchases = [invoice for invoice in invoices if invoice.get("document_type") != CREDIT_NOTE]

    open_invoices = []
    for invoice in invoices:
        if invoice.get("is_paid") or invoice.get("payment_method") != "bank_transfer":
            continue
        left = invoice_left(invoice)
        if left <= 0:
            continue
        due = business_day(invoice.get("payment_due_date"))
        open_invoices.append({
            "id": invoice["id"], "invoice_number": invoice.get("invoice_number"),
            "date": (business_day(invoice.get("date")) or today).isoformat(),
            "due_date": due.isoformat() if due else None, "left": round(left, 2), "overdue": bool(due and due < today),
        })
    open_invoices.sort(key=lambda entry: entry["due_date"] or "9999")

    # What is bought from it: each item's last price and the one before.
    names = {invoice.get("supplier") for invoice in invoices if invoice.get("supplier")}
    prices: Dict[Tuple[str, str], List[dict]] = {}
    for row in await server.db.item_price_history.find(
        {"company_id": company_id, "supplier": {"$in": list(names)}},
        {"_id": 0, "item_name": 1, "unit": 1, "unit_price": 1, "invoice_date": 1},
    ).sort("invoice_date", -1).to_list(ALL_ROWS) if names else []:
        prices.setdefault((row["item_name"], (row.get("unit") or "").strip().lower()), []).append(row)
    items = []
    for (name, _), rows in prices.items():
        last, before = rows[0], next((r for r in rows[1:] if float(r.get("unit_price") or 0) > 0), None)
        last_price = float(last.get("unit_price") or 0)
        change = None
        if before and last_price > 0:
            change = round((last_price / float(before["unit_price"]) - 1) * 100, 1)
        day = business_day(last.get("invoice_date"))
        items.append({
            "item_name": name, "unit": last.get("unit"), "unit_price": round(last_price, 4),
            "date": day.isoformat() if day else None, "change_percent": change,
        })
    items.sort(key=lambda item: item["date"] or "", reverse=True)

    # The days it delivers on, read from its invoices' dates (services/deliveries).
    schedule = dl.detect_schedule([d for d in (business_day(i.get("date")) for i in purchases) if d], today)

    recurring = [
        {"id": item["id"], "description": item.get("description"), "amount": item.get("amount"),
         "day_of_month": item.get("day_of_month"), "interval_months": item.get("interval_months") or 1}
        for item in await server.db.recurring_expenses.find(
            {"company_id": company_id, "is_active": {"$ne": False}}, {"_id": 0},
        ).to_list(ALL_ROWS)
        if (item.get("supplier_name") or item.get("supplier_eik")) and _theirs(record, item.get("supplier_name"), item.get("supplier_eik"))
    ] if "manage_budget" in set(current_user.permissions or []) else []

    days = [business_day(invoice.get("date")) for invoice in purchases]
    known = [d for d in days if d]
    return {
        "supplier": _view(record),
        "totals": {
            "total": round(sum(float(invoice.get("total_amount") or 0) for invoice in invoices), 2),
            "invoice_count": len(purchases),
            "first_date": min(known).isoformat() if known else None,
            "last_date": max(known).isoformat() if known else None,
            "unpaid": round(sum(entry["left"] for entry in open_invoices), 2),
            "overdue": round(sum(entry["left"] for entry in open_invoices if entry["overdue"]), 2),
        },
        "open_invoices": open_invoices,
        "recent_invoices": [
            {"id": invoice["id"], "invoice_number": invoice.get("invoice_number"),
             "date": (business_day(invoice.get("date")) or today).isoformat(), "total_amount": invoice.get("total_amount"),
             "document_type": invoice.get("document_type") or "invoice", "is_paid": bool(invoice.get("is_paid"))}
            for invoice in invoices[:10]
        ],
        "items": items[:15],
        "delivery_weekdays": list(schedule.weekdays) if schedule else [],
        "recurring": recurring,
        "orders": await _orders(company_id, owner, supplier_id) if "view_statistics" in set(current_user.permissions or []) else None,
    }


@router.put("/suppliers/{supplier_id}")
async def update_supplier(supplier_id: str, payload: SupplierUpdate, current_user: User = Depends(get_current_user)):
    """What the owner adds to a supplier - its name stays the one on its invoices."""
    require_permission(current_user, "manage_invoices")
    company_id, scope = await get_company_scope(current_user)
    if not company_id:
        raise HTTPException(status_code=404, detail=SUPPLIER_NOT_FOUND)
    record = await _record(company_id, scope, supplier_id)
    update = {key: ((value or "").strip() or None) for key, value in payload.model_dump(exclude_unset=True).items()}
    if update.get("eik"):
        for other in await server.db.suppliers.find({"company_id": company_id}, {"_id": 0, "id": 1, "name": 1, "eik": 1}).to_list(ALL_ROWS):
            if other["id"] != supplier_id and eik_key(other.get("eik")) == eik_key(update["eik"]):
                raise HTTPException(status_code=409, detail=f"Вече има доставчик с ЕИК {update['eik']}: {other.get('name')}")
    if update:
        try:
            await server.db.suppliers.update_one({"id": supplier_id, "company_id": company_id}, {"$set": update})
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail=f"Вече има доставчик с ЕИК {update.get('eik')}")
        await audit_service.log_action(
            user_id=current_user.user_id, user_name=current_user.name, action="update", entity_type="supplier",
            entity_id=supplier_id, company_id=company_id, details={"name": record.get("name"), "changed_fields": sorted(update)},
        )
    return _view(await _record(company_id, scope, supplier_id))
