"""Финансово здраве: the books checked for what the revenue agency's own
analysis and the law look at, so a mistake is found here first - each
check says what it found, the screen says why it matters and what to do.

Read only from what is on record: the till's turnover and its card part,
the purchase invoices and how they were paid, the invoices issued and what
customers paid. The turnover outside the till (pocket_money, "Бакшиш") is
never read here - not as an input and not as a target: these checks are
about the books being right, not about what is kept out of them.

- card_over_till: a day (or a location's part of it) whose card payments
  are more than the till's turnover. Every card payment needs a receipt,
  so it is a typo or card payments without one.
- cash_below_zero: the cash book day by day - from the cash counted by
  hand (Паричен поток), or from the first record at zero: the till's cash
  part and what customers paid in cash in, what suppliers were paid in
  cash out. Wages and money taken to the bank are not known here, so this
  is the most the cash can be: below zero even so, the books miss
  something - takings not entered, or a payment entered as cash that was
  not.
- cash_over_limit: a payment of 10 000 лв. (5 112,92 €) or more made or
  taken in cash - the bill's total counts, so one paid in parts too
  (ЗОПБ чл. 3) - and one supplier paid in cash past the limit on a single
  day across several invoices.
- supplier_eik: purchase invoices whose supplier's ЕИК is missing or fails
  its check digit - the VAT credit and the expense need the supplier named
  exactly.
"""
import re
from collections import defaultdict

from fastapi import APIRouter
from server import *
import server

router = APIRouter(prefix="/api")

# ЗОПБ чл. 3: 10 000 лв. and more only through a bank - in euro at the
# fixed rate of the lev.
CASH_PAYMENT_LIMIT = round(10_000 / 1.95583, 2)
WINDOW_DAYS = 365
MAX_ITEMS = 20
# A card part above the till by less than this is rounding.
CARD_TOLERANCE = 0.01
# The cash book below zero by less than CASH_MARGIN is rounding; by more
# than CASH_CRITICAL, a real gap.
CASH_MARGIN = 50.0
CASH_CRITICAL = 500.0
# Card payments above the till on this many days is no longer a slip.
CARD_DAYS_CRITICAL = 3

STATUS_ORDER = {"ok": 0, "warning": 1, "critical": 2}

# A purchase invoice paid in cash, on the spot or in a payment. Every
# condition here goes beside the company's scope with "$and": the scope is
# an "$or" itself, and one merged into the same dict would replace it -
# and read every company's records.
PAID_IN_CASH: Dict[str, Any] = {"$or": [{"payment_method": "cash"}, {"payments.method": "cash"}]}

# The checks' names in the Home signal.
CHECK_NAMES = {
    "card_over_till": ("плащания с карта над касата", "card payments above the till"),
    "cash_below_zero": ("касата под нулата", "the cash book below zero"),
    "cash_over_limit": ("плащане в брой над лимита", "a cash payment over the limit"),
    "supplier_eik": ("ЕИК на доставчици", "suppliers' company IDs"),
}


def _worst(statuses) -> str:
    return max(statuses, key=lambda status: STATUS_ORDER[status], default="ok")


def _money(value: Any) -> float:
    return round(float(value or 0), 2)


def _card_excess(part: dict) -> float:
    return float(part.get("card_revenue") or 0) - float(part.get("fiscal_revenue") or 0)


async def _card_over_till(scope: dict, since: date) -> dict:
    days = await server.db.daily_revenue.find(
        {"$and": [scope, {"date": {"$gte": since.isoformat()}}]},
        {"_id": 0, "date": 1, "fiscal_revenue": 1, "card_revenue": 1, "by_location": 1},
    ).to_list(ALL_ROWS)
    items = []
    for day in days:
        # A location's part is checked on its own: one location's card
        # payments can hide in the day's total.
        flagged = [(location_id, part) for location_id, part in (day.get("by_location") or {}).items()
                   if _card_excess(part or {}) > CARD_TOLERANCE]
        if not flagged and _card_excess(day) > CARD_TOLERANCE:
            flagged = [(None, day)]
        for location_id, part in flagged:
            items.append({
                "date": day["date"], "location_id": location_id,
                "fiscal": _money(part.get("fiscal_revenue")), "card": _money(part.get("card_revenue")),
                "excess": _money(_card_excess(part)),
            })
    items.sort(key=lambda item: item["date"], reverse=True)
    status = "ok" if not items else "critical" if len(items) >= CARD_DAYS_CRITICAL else "warning"
    return {"key": "card_over_till", "status": status, "count": len(items), "items": items[:MAX_ITEMS]}


def _cash_payments(invoice: dict) -> List[Tuple[date, float]]:
    """What was paid on a purchase invoice in cash, by day: its payments in
    cash - or, paid on the spot in cash, the whole of it on its own day."""
    payments = invoice.get("payments") or []
    if payments:
        paid = []
        for payment in payments:
            day = business_day(payment.get("date"))
            if payment.get("method") == "cash" and day:
                paid.append((day, float(payment.get("amount") or 0)))
        return paid
    day = business_day(invoice.get("date"))
    if invoice.get("payment_method") == "cash" and day:
        return [(day, float(invoice.get("paid_amount") or 0))]
    return []


async def _customers_cash(scope: dict) -> List[Tuple[date, float]]:
    """What customers paid in cash outside the till: invoices paid in cash
    when issued and not rung up on it, and cash payments of what they owe."""
    paid: List[Tuple[date, float]] = []
    issued = await server.db.billing_documents.find(
        {"$and": [scope, ISSUED_INVOICE_REVENUE, {"doc_type": "invoice", "payment_method": "cash", "receivable_id": None}]},
        {"_id": 0, "issue_date": 1, "total_amount": 1},
    ).to_list(ALL_ROWS)
    for document in issued:
        day = business_day(document.get("issue_date"))
        if day:
            paid.append((day, float(document.get("total_amount") or 0)))
    owed = await server.db.receivables.find(
        {"$and": [scope, {"payments.method": "cash"}]}, {"_id": 0, "payments": 1},
    ).to_list(ALL_ROWS)
    for receivable in owed:
        for payment in receivable.get("payments") or []:
            day = business_day(payment.get("date"))
            if payment.get("method") == "cash" and day:
                paid.append((day, float(payment.get("amount") or 0)))
    return paid


async def _cash_below_zero(company_id: str, scope: dict, since: date, today: date) -> Optional[dict]:
    """None when the business does not keep its till here: with no takings
    on record, every cash purchase would read as a gap."""
    if not await company_logs_till(scope, company_id):
        return None
    movements: Dict[date, float] = defaultdict(float)
    days = await server.db.daily_revenue.find(
        scope, {"_id": 0, "date": 1, "fiscal_revenue": 1, "card_revenue": 1},
    ).to_list(ALL_ROWS)
    for day in days:
        on = business_day(day.get("date"))
        if on:
            movements[on] += max(float(day.get("fiscal_revenue") or 0) - float(day.get("card_revenue") or 0), 0.0)
    for on, amount in await _customers_cash(scope):
        movements[on] += amount
    invoices = await server.db.invoices.find(
        {"$and": [scope, NOT_A_CREDIT_NOTE, PAID_IN_CASH]},
        {"_id": 0, "date": 1, "payment_method": 1, "paid_amount": 1, "payments": 1},
    ).to_list(ALL_ROWS)
    for invoice in invoices:
        for on, amount in _cash_payments(invoice):
            movements[on] -= amount
    if not movements:
        return None

    # From the cash counted by hand (at the end of its day), else from the
    # first record, at zero.
    counted = await server.db.cash_positions.find(
        {"company_id": company_id, "source": {"$ne": "bank_statement"}}, {"_id": 0, "date": 1, "cash": 1},
    ).sort([("date", -1), ("created_at", -1)]).limit(1).to_list(1)
    counted_day = business_day(counted[0].get("date")) if counted else None
    balance = float(counted[0].get("cash") or 0) if counted_day else 0.0
    start = counted_day + timedelta(days=1) if counted_day else min(movements)

    lowest: Optional[Tuple[date, float]] = None
    first_below: Optional[date] = None
    for on in sorted(movements):
        if on < start or on > today:
            continue
        balance += movements[on]
        if on < since:
            continue
        if lowest is None or balance < lowest[1]:
            lowest = (on, balance)
        if first_below is None and balance < -CASH_MARGIN:
            first_below = on
    low = lowest[1] if lowest else 0.0
    status = "critical" if low < -CASH_CRITICAL else "warning" if low < -CASH_MARGIN else "ok"
    return {
        "key": "cash_below_zero", "status": status,
        "lowest": {"date": lowest[0].isoformat(), "balance": _money(low)} if lowest else None,
        "first_below": first_below.isoformat() if first_below else None,
        "balance_now": _money(balance),
        "counted": {"date": counted_day.isoformat(), "cash": _money(counted[0].get("cash"))} if counted_day else None,
        "count": 1 if status != "ok" else 0,
    }


async def _cash_over_limit(scope: dict, since: date, purchases: bool, sales: bool) -> dict:
    items: List[dict] = []
    if purchases:
        invoices = await server.db.invoices.find(
            {"$and": [scope, NOT_A_CREDIT_NOTE, PAID_IN_CASH, {"date": {"$gte": day_start_utc(since)}}]},
            {"_id": 0, "id": 1, "date": 1, "supplier": 1, "invoice_number": 1, "total_amount": 1,
             "payment_method": 1, "paid_amount": 1, "payments": 1},
        ).to_list(ALL_ROWS)
        # One supplier's cash payments by day, of bills under the limit each.
        by_day: Dict[Tuple[str, date], List[Tuple[dict, float]]] = defaultdict(list)
        for invoice in invoices:
            cash = _cash_payments(invoice)
            if not cash:
                continue
            total = float(invoice.get("total_amount") or 0)
            if total >= CASH_PAYMENT_LIMIT - 0.005:
                day = business_day(invoice.get("date"))
                items.append({
                    "kind": "purchase", "status": "critical", "id": invoice.get("id"),
                    "date": day.isoformat() if day else None, "party": invoice.get("supplier") or "",
                    "number": invoice.get("invoice_number"), "total": _money(total),
                    "cash": _money(sum(amount for _, amount in cash)), "invoices": 1,
                })
                continue
            supplier = str(invoice.get("supplier") or "").strip().lower()
            for on, amount in cash:
                by_day[(supplier, on)].append((invoice, amount))
        for (_, on), paid in by_day.items():
            cash_total = sum(amount for _, amount in paid)
            if len({invoice.get("id") for invoice, _ in paid}) >= 2 and cash_total >= CASH_PAYMENT_LIMIT - 0.005:
                last = max((invoice for invoice, _ in paid), key=lambda invoice: float(invoice.get("total_amount") or 0))
                items.append({
                    "kind": "purchase_split", "status": "warning", "id": last.get("id"), "date": on.isoformat(),
                    "party": last.get("supplier") or "", "number": None,
                    "total": _money(sum(float(invoice.get("total_amount") or 0) for invoice, _ in paid)),
                    "cash": _money(cash_total), "invoices": len(paid),
                })
    if sales:
        documents = await server.db.billing_documents.find(
            {"$and": [scope, ISSUED_INVOICES, {"doc_type": "invoice", "issue_date": {"$gte": since.isoformat()},
                                                "total_amount": {"$gte": CASH_PAYMENT_LIMIT - 0.005}}]},
            {"_id": 0, "id": 1, "issue_date": 1, "customer_name": 1, "invoice_number": 1, "total_amount": 1,
             "payment_method": 1, "receivable_id": 1},
        ).to_list(ALL_ROWS)
        owed_ids = [document["receivable_id"] for document in documents if document.get("receivable_id")]
        owed = {
            receivable["id"]: receivable for receivable in await server.db.receivables.find(
                {"$and": [scope, {"id": {"$in": owed_ids}}]}, {"_id": 0, "id": 1, "payments": 1},
            ).to_list(ALL_ROWS)
        } if owed_ids else {}
        for document in documents:
            taken: float
            if document.get("receivable_id"):
                payments = (owed.get(document["receivable_id"]) or {}).get("payments") or []
                taken = sum(float(p.get("amount") or 0) for p in payments if p.get("method") == "cash")
            else:
                taken = float(document.get("total_amount") or 0) if document.get("payment_method") == "cash" else 0.0
            if taken <= 0:
                continue
            items.append({
                "kind": "sale", "status": "critical", "id": document.get("id"), "date": document.get("issue_date"),
                "party": document.get("customer_name") or "", "number": document.get("invoice_number"),
                "total": _money(document.get("total_amount")), "cash": _money(taken), "invoices": 1,
            })
    items.sort(key=lambda item: item["date"] or "", reverse=True)
    status = _worst(item["status"] for item in items)
    return {"key": "cash_over_limit", "status": status, "count": len(items), "items": items[:MAX_ITEMS],
            "limit": CASH_PAYMENT_LIMIT}


def _eik_problem(value: Any) -> Optional[str]:
    """"missing", "invalid" - or None for an ЕИК that passes, and for what
    is not one to check: another country's VAT number, a person's (BG and
    the ЕГН)."""
    text = re.sub(r"\s+", "", str(value or "")).upper()
    if not text:
        return "missing"
    if re.match(r"^[A-Z]{2}", text) and not text.startswith("BG"):
        return None
    digits = text[2:] if text.startswith("BG") else text
    if digits.isdigit() and len(digits) == 10:
        return None
    return None if validate_eik(text)["valid"] else "invalid"


async def _supplier_eik(scope: dict, since: date) -> dict:
    invoices = await server.db.invoices.find(
        {"$and": [scope, {"date": {"$gte": day_start_utc(since)}}]},
        {"_id": 0, "id": 1, "date": 1, "supplier": 1, "supplier_eik": 1},
    ).to_list(ALL_ROWS)
    groups: Dict[Tuple[str, str], dict] = {}
    for invoice in invoices:
        problem = _eik_problem(invoice.get("supplier_eik"))
        if not problem:
            continue
        supplier = str(invoice.get("supplier") or "").strip()
        group = groups.setdefault((supplier.lower(), problem), {
            "supplier": supplier, "problem": problem, "eik": str(invoice.get("supplier_eik") or "").strip() or None,
            "count": 0, "last_date": None, "last_id": None,
        })
        group["count"] += 1
        day = business_day(invoice.get("date"))
        if day and (group["last_date"] is None or day.isoformat() > group["last_date"]):
            group["last_date"], group["last_id"] = day.isoformat(), invoice.get("id")
    items = sorted(groups.values(), key=lambda group: (-group["count"], group["supplier"].lower()))
    return {"key": "supplier_eik", "status": "warning" if items else "ok",
            "count": sum(group["count"] for group in items), "items": items[:MAX_ITEMS]}


async def financial_health_for(company_id: Optional[str], scope: dict, user: User) -> dict:
    """The checks this viewer's rights reach - each needs the figures it is
    read from (the till, the purchases, the invoices issued)."""
    granted = set(user.permissions or [])
    visibility = get_financial_visibility(user)
    today = today_local()
    since = today - timedelta(days=WINDOW_DAYS)
    checks: List[dict] = []
    if "add_revenue" in granted or visibility["statistics"]:
        checks.append(await _card_over_till(scope, since))
    if company_id and visibility["statistics"]:
        book = await _cash_below_zero(company_id, scope, since, today)
        if book:
            checks.append(book)
    purchases, sales = "manage_invoices" in granted, "issue_invoices" in granted
    if purchases or sales:
        checks.append(await _cash_over_limit(scope, since, purchases, sales))
    if purchases:
        checks.append(await _supplier_eik(scope, since))
    return {
        "status": _worst(check["status"] for check in checks), "checks": checks,
        "since": since.isoformat(), "cash_limit": CASH_PAYMENT_LIMIT,
    }


@router.get("/financial-health")
async def get_financial_health(current_user: User = Depends(get_current_user)):
    company_id, scope = await get_company_scope(current_user)
    return await financial_health_for(company_id, scope, current_user)


async def financial_health_signal(company_id, scope, current_user, visibility) -> Optional[dict]:
    """On Home while a check has something to fix - it opens the screen."""
    if not company_id:
        return None
    health = await financial_health_for(company_id, scope, current_user)
    problems = [check for check in health["checks"] if check["status"] != "ok"]
    if not problems:
        return None
    critical = health["status"] == "critical"
    bg = ", ".join(CHECK_NAMES[check["key"]][0] for check in problems)
    en = ", ".join(CHECK_NAMES[check["key"]][1] for check in problems)
    fingerprint = "|".join(
        f"{check['key']}:{check['status']}:{check.get('count')}:{(check.get('lowest') or {}).get('date', '')}"
        for check in problems
    )
    return {
        "key": "financial_health", "severity": "critical" if critical else "warning",
        "priority": 86 if critical else 62, "title": tr("Финансово здраве", "Financial health"),
        "detail": tr(f"За оправяне: {bg}.", f"To fix: {en}."),
        "route": "/financial-health", "fingerprint": f"financial_health|{fingerprint}",
    }
