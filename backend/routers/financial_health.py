"""Финансово здраве: an early warning, as the lights on a car's dashboard -
it comes on when the financial picture starts to stray from ordinary
business logic, and says to look at it in time: a mistake, an omission, a
rule not understood. A colour is never a finding of a breach, and nothing
here says how to make a figure look different: each warning says what it
means, what may cause it and what to check - and, from the orange level,
to go over it with the accountant.

Two kinds of indicators, each with a score of 0-100 and one of five levels
(services/risk_score):

The checks of the records against what the law asks:
- z_report_mismatch: a day whose figures differ from the till's daily
  report it was scanned from - the till reports to the revenue agency, so
  what is entered has to match it.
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
- cash_near_limit: cash payments to suppliers just under that limit, again
  and again - they can read as one payment split up.
- supplier_eik: purchase invoices whose supplier's ЕИК is missing or fails
  its check digit - the VAT credit and the expense need the supplier named
  exactly.

The figures against the business's own history (30-day periods: the last
three against the year before them):
- purchases_to_sales: purchases without VAT against sales without VAT (the
  till and the invoices issued) - the food cost of a restaurant, the cost
  of goods of a shop; and purchases above sales for months on end.
- card_share: the card part of the till's turnover.
- profit_change: the profit of each period (sales without VAT, less the
  purchases, the payroll its viewer may see and the depreciation) against
  the business's own - a sharp move either way is often a record missing.
- material_usage: how much of each item the business buys most is bought
  per 1 000 € of sales - the 90 days against the business's own 90-day
  rates of the year before; a single item straying is a hint, several the
  same way a pattern.
- bank_card_vs_till: the card payments that came into the bank (read from
  the statements imported, by their description) against the till's card
  part, for the 30-day periods the statements cover whole - more in the
  bank than on the till is card payments without a receipt, or tips paid
  by card not documented.
- bank_unexplained: money that came into the bank without a basis on
  record - no invoice paid by it, no customer's payment.
- write_offs: the goods written off (Брак и наличности) against the
  purchases - far from what is usual for waste, or from the business's
  own share since it started keeping them.
- stock_level: the stock last counted against what is bought - how many
  months of purchases sit on the shelves - against the business's earlier
  counts; and a count more than a year old.
- tips_share: the tips entered beside the till, as a share of all the
  takings. Voluntary tips are the staff's money, not the business's sales:
  a share far from what tips usually are - or from the business's own -
  for months on end can leave the takings, the costs and the whole picture
  out of step, and the warning says so and to go over how they are
  recorded with the accountant. It is never a target and never a range to
  keep to - only shown to whoever may see the tips.
"""
import re
from collections import defaultdict
from typing import Sequence

from fastapi import APIRouter
from server import *
import server
from services import revenue_vat
from services import risk_score as risk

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
# A day's figure off its daily report by more than this is a difference.
Z_TOLERANCE = 0.05

STATUS_ORDER = {"ok": 0, "warning": 1, "critical": 2}

# The figures against the business's own history: periods of 30 days, the
# last three (90 days) against the twelve before them.
PERIOD_DAYS = 30
RECENT_PERIODS = 3
HISTORY_PERIODS = 12
# A till period with fewer days entered says too little to judge.
MIN_PERIOD_DAYS = 8
# Voluntary tips are a small part of the takings - a tip is rarely more than
# a tenth of a bill, and not every bill gets one: past TIPS_USUAL the share
# starts to be unusual for tips, by TIPS_FAR it is far from what tips are.
# A judgement of plausibility for the warning, never a target to keep to.
TIPS_USUAL = 0.08
TIPS_FAR = 0.30
# A move away from the business's own share of tips alone is a hint - an
# entry habit changed, say - worth at most a review; the levels above it
# are for a share far from what tips are.
TIPS_OWN_HISTORY_CAP = 55.0
# The card share is an indirect sign - customers' habits change too: at
# most the orange level.
CARD_SHARE_CAP = 75.0
# The profit's normal spread is at least this share of a period's sales.
PROFIT_MIN_SPREAD = 0.05
# The items bought most - and regularly - whose use against sales is read.
MATERIAL_ITEMS = 15
MATERIAL_MIN_PERIODS = 6
# One item straying is at most a review; several the same way, up to orange.
MATERIAL_ITEM_CAP = 55.0
MATERIAL_MANY = 3
MATERIAL_MANY_CAP = 70.0
MATERIAL_SHOWN = 8
# The bank: a card payment's money comes a day or two after the sale; what
# the bank brings past the till's card part by up to BANK_EXCESS_FROM is
# fees and timing, by BANK_EXCESS_FAR far out of step.
SETTLEMENT_LAG_DAYS = 2
BANK_EXCESS_FROM = 0.03
BANK_EXCESS_FAR = 0.30
# Money without a basis on record, by its share of all that came in:
# from BANK_LOOSE_FROM a review; never more than BANK_LOOSE_CAP - a loan or
# an owner's money is no mistake, only one to document.
BANK_LOOSE_DAYS = 180
BANK_LOOSE_FROM = 0.05
BANK_LOOSE_FAR = 0.40
BANK_LOOSE_CAP = 60.0
BANK_SHOWN = 10
# A card payment's settlement, by what the bank writes beside it.
CARD_SETTLEMENT = re.compile(
    r"\b(pos|пос|борика|borica|mypos|sumup|viva|paynetics|worldline|stripe|adyen)\b|картов|плащания с карт|card settlement",
    re.IGNORECASE,
)
# Write-offs: past WRITE_OFF_USUAL of the purchases the share starts to be
# unusual for waste, by WRITE_OFF_FAR far from it; against the business's
# own share alone, at most a review.
WRITE_OFF_USUAL = 0.08
WRITE_OFF_FAR = 0.30
WRITE_OFF_OWN_CAP = 55.0
# Stock: past STOCK_MONTHS_USUAL months of purchases on the shelves it
# starts to be a lot, by STOCK_MONTHS_FAR far too much; a count older than
# STOCK_STALE_DAYS is due again.
STOCK_MONTHS_USUAL = 4.0
STOCK_MONTHS_FAR = 10.0
STOCK_OWN_CAP = 55.0
STOCK_STALE_DAYS = 400
STOCK_STALE_SCORE = 25.0
# Cash payments this close under the limit, more than once in half a year.
NEAR_LIMIT_SHARE = 0.8
NEAR_LIMIT_DAYS = 180

# A purchase invoice paid in cash, on the spot or in a payment. Every
# condition here goes beside the company's scope with "$and": the scope is
# an "$or" itself, and one merged into the same dict would replace it -
# and read every company's records.
PAID_IN_CASH: Dict[str, Any] = {"$or": [{"payment_method": "cash"}, {"payments.method": "cash"}]}

# The indicators' names in the Home signal.
CHECK_NAMES = {
    "z_report_mismatch": ("разлика със Z-отчета", "a difference from the Z report"),
    "card_over_till": ("плащания с карта над касата", "card payments above the till"),
    "cash_below_zero": ("касата под нулата", "the cash book below zero"),
    "cash_over_limit": ("плащане в брой над лимита", "a cash payment over the limit"),
    "cash_near_limit": ("плащания в брой малко под лимита", "cash payments just under the limit"),
    "supplier_eik": ("ЕИК на доставчици", "suppliers' company IDs"),
    "purchases_to_sales": ("покупки спрямо продажбите", "purchases against sales"),
    "card_share": ("дял на плащанията с карта", "the share of card payments"),
    "tips_share": ("дял на бакшиша", "the share of tips"),
    "profit_change": ("резки промени в печалбата", "sharp changes in profit"),
    "bank_card_vs_till": ("картовите постъпления спрямо касата", "card income at the bank against the till"),
    "bank_unexplained": ("постъпления без основание", "money in without a basis"),
    "write_offs": ("брак спрямо покупките", "write-offs against purchases"),
    "stock_level": ("наличности спрямо покупките", "stock against purchases"),
    "material_usage": ("разход на суровини и стоки", "use of materials and goods"),
}
LEVEL_NAMES = (
    ("Нормален риск", "Normal risk"),
    ("Повишено внимание", "Heightened attention"),
    ("Препоръчителен преглед", "A review recommended"),
    ("Висок риск от счетоводна грешка", "High risk of an accounting mistake"),
    ("Критично отклонение", "A critical deviation"),
)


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


async def _z_report_mismatch(scope: dict, since: date) -> Optional[dict]:
    """The days whose figures differ from the daily report they were scanned
    from. None while no report is kept - nothing to compare."""
    days = await server.db.daily_revenue.find(
        {"$and": [scope, {"date": {"$gte": since.isoformat()}}, {"z_reports": {"$exists": True}}]},
        {"_id": 0, "date": 1, "fiscal_revenue": 1, "card_revenue": 1, "by_location": 1, "z_reports": 1},
    ).to_list(ALL_ROWS)
    compared = 0
    items = []
    for day in days:
        parts = day.get("by_location") or {}
        for key, report in (day.get("z_reports") or {}).items():
            part = (day if not parts else None) if key == "_" else parts.get(key)
            if not part or not isinstance(report, dict):
                continue
            compared += 1
            fiscal, card = float(part.get("fiscal_revenue") or 0), float(part.get("card_revenue") or 0)
            z_total, z_card = float(report.get("total") or 0), report.get("card")
            if abs(fiscal - z_total) > Z_TOLERANCE or (z_card is not None and abs(card - float(z_card)) > Z_TOLERANCE):
                items.append({
                    "date": day["date"], "location_id": None if key == "_" else key, "number": report.get("number"),
                    "fiscal": _money(fiscal), "z_total": _money(z_total), "card": _money(card),
                    "z_card": _money(z_card) if z_card is not None else None,
                })
    if not compared:
        return None
    items.sort(key=lambda item: item["date"], reverse=True)
    return {"key": "z_report_mismatch", "status": "ok" if not items else "warning", "count": len(items),
            "items": items[:MAX_ITEMS], "compared": compared}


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


def _check_score(check: dict) -> float:
    """A check of the records on the 0-100 scale: a slip is worth a
    review, a pattern or a breach of a rule a check with the accountant."""
    key, status, count = check["key"], check["status"], int(check.get("count") or 0)
    if status == "ok":
        return 0.0
    if key in ("card_over_till", "z_report_mismatch"):
        return 45.0 if count == 1 else 58.0 if count == 2 else min(100.0, 80.0 + 4 * (count - CARD_DAYS_CRITICAL))
    if key == "cash_below_zero":
        return 85.0 if status == "critical" else 55.0
    if key == "cash_over_limit":
        return 85.0 if status == "critical" else 55.0
    if key == "supplier_eik":
        return 25.0 if count == 1 else 35.0 if count <= 3 else 45.0
    return 50.0


def _scored(check: dict) -> dict:
    score = _check_score(check)
    return {**check, "kind": "check", "score": round(score), "level": risk.level_of(score)}


def _periods(today: date) -> List[Tuple[date, date]]:
    """The 30-day periods back from today, newest first."""
    periods = []
    end = today
    for _ in range(RECENT_PERIODS + HISTORY_PERIODS):
        start = end - timedelta(days=PERIOD_DAYS - 1)
        periods.append((start, end))
        end = start - timedelta(days=1)
    return periods


async def _series(scope: dict, periods: List[Tuple[date, date]], purchases: bool) -> List[dict]:
    """Each period's figures: the till's turnover (with and without VAT),
    its card part, the tips beside it, the days entered - and, when asked,
    the purchases and the invoices issued, without VAT."""
    first, last = periods[-1][0], periods[0][1]
    buckets = [{"fiscal": 0.0, "fiscal_net": 0.0, "card": 0.0, "tips": 0.0, "days": 0,
                "purchases": 0.0, "issued": 0.0} for _ in periods]

    def bucket(on: Optional[date]) -> Optional[dict]:
        if on is None or on < first or on > last:
            return None
        return buckets[(last - on).days // PERIOD_DAYS]

    days = await server.db.daily_revenue.find(
        {"$and": [scope, {"date": {"$gte": first.isoformat(), "$lte": last.isoformat()}}]},
        {"_id": 0, "date": 1, "fiscal_revenue": 1, "card_revenue": 1, "pocket_money": 1,
         "vat_rate_percent": 1, "vat_groups": 1},
    ).to_list(ALL_ROWS)
    for day in days:
        held = bucket(business_day(day.get("date")))
        if held is None:
            continue
        fiscal = float(day.get("fiscal_revenue") or 0)
        tips = float(day.get("pocket_money") or 0)
        held["fiscal"] += fiscal
        held["fiscal_net"] += fiscal - revenue_vat.vat_in(day)
        held["card"] += float(day.get("card_revenue") or 0)
        held["tips"] += tips
        if fiscal > 0 or tips > 0:
            held["days"] += 1
    if purchases:
        # Fixed assets are not the period's purchases; a credit note's
        # negative amounts take its invoice's off.
        invoices = await server.db.invoices.find(
            {"$and": [scope, NOT_AN_ASSET, {"date": {"$gte": day_start_utc(first)}}]},
            {"_id": 0, "date": 1, "amount_without_vat": 1, "total_amount": 1, "vat_amount": 1},
        ).to_list(ALL_ROWS)
        for invoice in invoices:
            held = bucket(business_day(invoice.get("date")))
            if held is not None:
                held["purchases"] += invoice_net(invoice)
        documents = await server.db.billing_documents.find(
            {"$and": [scope, ISSUED_INVOICE_REVENUE, {"issue_date": {"$gte": first.isoformat()}}]},
            {"_id": 0, "issue_date": 1, "amount_without_vat": 1},
        ).to_list(ALL_ROWS)
        for document in documents:
            held = bucket(business_day(document.get("issue_date")))
            if held is not None:
                held["issued"] += float(document.get("amount_without_vat") or 0)
    return buckets


def _ratio(top: float, bottom: float) -> Optional[float]:
    return top / bottom if bottom > 0 else None


def _trend(key: str, recent: List[Optional[float]], history: List[Optional[float]], value: Optional[float],
           min_spread: float, one_sided: bool = False) -> Optional[dict]:
    """A figure of the last 90 days against the business's own normal of
    the year before: how far it strays and for how long. None with nothing
    recent to judge; "learning" while the history is too short."""
    known = [share for share in recent if share is not None]
    if value is None or not known:
        return None
    normal = risk.baseline([share for share in history if share is not None], min_spread=min_spread)
    if normal is None:
        return {"key": key, "kind": "trend", "learning": True,
                "periods": sum(1 for share in history if share is not None), "needed": risk.MIN_HISTORY}
    scores = []
    for share in known:
        z = risk.deviation(share, normal)
        scores.append(0.0 if one_sided and z < 0 else risk.deviation_score(z))
    score = risk.lasting(scores)
    return {
        "key": key, "kind": "trend", "score": round(score), "level": risk.level_of(score),
        "value": round(value, 4), "usual": round(normal["median"], 4),
        "direction": "up" if value >= normal["median"] else "down",
        "recent": [round(share, 4) if share is not None else None for share in recent],
    }


def _purchases_to_sales(series: List[dict]) -> Optional[dict]:
    recent, history = series[:RECENT_PERIODS], series[RECENT_PERIODS:]
    ratio_of = lambda part: _ratio(part["purchases"], part["fiscal_net"] + part["issued"])  # noqa: E731
    value = _ratio(sum(p["purchases"] for p in recent), sum(p["fiscal_net"] + p["issued"] for p in recent))
    found = _trend("purchases_to_sales", [ratio_of(p) for p in recent], [ratio_of(p) for p in history],
                   value, min_spread=0.03)
    if found and not found.get("learning"):
        # Buying more than is sold, for two of the last three periods, is out
        # of step whatever the business's history.
        above = sum(1 for share in found["recent"] if share is not None and share > 1.0)
        if above >= 2 and found["score"] < 65:
            found.update(score=65, level=risk.level_of(65))
        found["above_sales"] = above
    return found


def _card_share(series: List[dict]) -> Optional[dict]:
    recent, history = series[:RECENT_PERIODS], series[RECENT_PERIODS:]
    share_of = lambda part: _ratio(part["card"], part["fiscal"]) if part["days"] >= MIN_PERIOD_DAYS else None  # noqa: E731
    value = _ratio(sum(p["card"] for p in recent), sum(p["fiscal"] for p in recent))
    found = _trend("card_share", [share_of(p) for p in recent], [share_of(p) for p in history], value, min_spread=0.03)
    if found and not found.get("learning") and found["score"] > CARD_SHARE_CAP:
        found.update(score=round(CARD_SHARE_CAP), level=risk.level_of(CARD_SHARE_CAP))
    return found


def _tips_plausibility(share: float) -> float:
    return risk.clamp((share - TIPS_USUAL) / (TIPS_FAR - TIPS_USUAL) * 100)


def _tips_share(series: List[dict]) -> Optional[dict]:
    """The tips against all the takings: far from what tips usually are, or
    from the business's own share, for months on end."""
    recent, history = series[:RECENT_PERIODS], series[RECENT_PERIODS:]
    if not any(part["tips"] > 0 for part in recent):
        return None
    share_of = lambda part: (  # noqa: E731
        _ratio(part["tips"], part["fiscal"] + part["tips"]) if part["days"] >= MIN_PERIOD_DAYS else None
    )
    value = _ratio(sum(p["tips"] for p in recent), sum(p["fiscal"] + p["tips"] for p in recent))
    shares = [share_of(p) for p in recent]
    known = [share for share in shares if share is not None]
    if value is None or not known:
        return None
    plausible = risk.lasting([_tips_plausibility(share) for share in known])
    own = _trend("tips_share", shares, [share_of(p) for p in history], value, min_spread=0.01, one_sided=True)
    usual = None
    score = plausible
    if own and not own.get("learning"):
        score = max(score, min(own["score"], TIPS_OWN_HISTORY_CAP))
        usual = own["usual"]
    return {
        "key": "tips_share", "kind": "trend", "score": round(score), "level": risk.level_of(score),
        "value": round(value, 4), "usual": usual, "direction": "up",
        "recent": [round(share, 4) if share is not None else None for share in shares],
    }


async def _profit_change(company_id: str, user: User, periods: List[Tuple[date, date]], series: List[dict],
                         with_payroll: bool) -> Optional[dict]:
    """Each period's profit from the books - sales without VAT, less the
    purchases, the payroll (for whoever may see it) and the depreciation -
    against the business's own."""
    entries = []
    if with_payroll:
        entries = await server.db.payroll_entries.find(
            simple_scope_query(company_id, user.user_id),
            {"_id": 0, "period_month": 1, "period_year": 1, "total_employer_cost": 1, "counted_in_expenses": 1},
        ).to_list(ALL_ROWS)
    profits: List[Optional[float]] = []
    sales_of: List[float] = []
    for (start, end), part in zip(periods, series):
        sales = part["fiscal_net"] + part["issued"]
        sales_of.append(sales)
        if sales <= 0:
            profits.append(None)
            continue
        period = Period.parse(start.isoformat(), end.isoformat())
        payroll = sum(
            float(entry.get("total_employer_cost") or 0) * period.month_share(int(entry["period_year"]), int(entry["period_month"]))
            for entry in entries if entry.get("counted_in_expenses") is not False
        )
        depreciation = await get_depreciation_cost_for_period(company_id, user.user_id, start.isoformat(), end.isoformat())
        profits.append(sales - part["purchases"] - payroll - depreciation)
    recent, history = profits[:RECENT_PERIODS], profits[RECENT_PERIODS:]
    known = [profit for profit in recent if profit is not None]
    if not known:
        return None
    usual_sales = [sales for sales in sales_of[RECENT_PERIODS:] if sales > 0]
    floor = PROFIT_MIN_SPREAD * (sorted(usual_sales)[len(usual_sales) // 2] if usual_sales else 0.0)
    found = _trend("profit_change", recent, history, sum(known) / len(known), min_spread=floor)
    if found and not found.get("learning"):
        found["value"] = round(found["value"], 2)
        found["usual"] = round(found["usual"], 2)
        found["recent"] = [round(profit, 2) if profit is not None else None for profit in recent]
    return found


def _rate(quantities: Sequence[float], sales: Sequence[float]) -> Optional[float]:
    """An amount per 1 000 € of sales over the periods given."""
    total = sum(sales)
    return sum(quantities) / total * 1000 if total > 0 else None


async def _material_usage(company_id: str, periods: List[Tuple[date, date]], series: List[dict]) -> Optional[dict]:
    """How much of each item bought most is bought per 1 000 € of sales:
    the last 90 days against the business's own 90-day rates of the year
    before (a window moved 30 days at a time)."""
    first, last = periods[-1][0], periods[0][1]
    rows = await server.db.item_price_history.find(
        {"company_id": company_id, "invoice_date": {"$gte": day_start_utc(first)}},
        {"_id": 0, "item_name": 1, "quantity": 1, "unit": 1, "unit_price": 1, "invoice_date": 1},
    ).to_list(ALL_ROWS)
    if not rows:
        return None
    count = len(periods)
    bought: Dict[Tuple[str, str], List[float]] = defaultdict(lambda: [0.0] * count)
    value: Dict[Tuple[str, str], float] = defaultdict(float)
    for row in rows:
        on = business_day(row.get("invoice_date"))
        if on is None or on < first or on > last:
            continue
        name = str(row.get("item_name") or "").strip()
        quantity = float(row.get("quantity") or 0)
        if not name or quantity <= 0:
            continue
        base = base_quantity(quantity, name, row.get("unit"))
        key = (name, base[1]) if base else (name, normalize_unit(row.get("unit")))
        bought[key][(last - on).days // PERIOD_DAYS] += base[0] if base else quantity
        value[key] += quantity * float(row.get("unit_price") or 0)
    sales = [part["fiscal_net"] + part["issued"] for part in series]
    regular = [key for key in bought if sum(1 for amount in bought[key][RECENT_PERIODS:] if amount > 0) >= MATERIAL_MIN_PERIODS]
    regular.sort(key=lambda key: -value[key])
    strays = []
    windows = 0
    for key in regular[:MATERIAL_ITEMS]:
        amounts = bought[key]
        recent = _rate(amounts[:RECENT_PERIODS], sales[:RECENT_PERIODS])
        history = [
            _rate(amounts[start:start + RECENT_PERIODS], sales[start:start + RECENT_PERIODS])
            for start in range(RECENT_PERIODS, count - RECENT_PERIODS + 1)
        ]
        normal = risk.baseline([rate for rate in history if rate is not None])
        if normal is None or recent is None:
            continue
        windows = max(windows, normal["periods"])
        z = risk.deviation(recent, normal)
        score = min(risk.deviation_score(z), MATERIAL_ITEM_CAP)
        if score >= risk.LEVEL_FLOORS[1]:
            strays.append({"item": key[0], "unit": unit_label(key[1]), "recent": round(recent, 3),
                           "usual": round(normal["median"], 3), "direction": "up" if z > 0 else "down",
                           "score": round(score)})
    if not regular:
        return None
    if windows == 0:
        return {"key": "material_usage", "kind": "trend", "learning": True, "periods": 0, "needed": risk.MIN_HISTORY}
    strays.sort(key=lambda stray: -stray["score"])
    score = max((stray["score"] for stray in strays), default=0.0)
    for direction in ("up", "down"):
        same_way = [stray for stray in strays if stray["direction"] == direction and stray["score"] >= risk.LEVEL_FLOORS[2]]
        if len(same_way) >= MATERIAL_MANY:
            score = max(score, min(MATERIAL_MANY_CAP, max(stray["score"] for stray in same_way) + 15))
    return {"key": "material_usage", "kind": "check", "status": "ok" if not strays else "warning",
            "score": round(score), "level": risk.level_of(score), "count": len(strays),
            "items": strays[:MATERIAL_SHOWN], "watched": min(len(regular), MATERIAL_ITEMS)}


def is_card_settlement(counterparty: str, description: str) -> bool:
    return bool(CARD_SETTLEMENT.search(f"{counterparty} {description}"))


async def keep_statement_inflows(company_id: Optional[str], transactions: Sequence[Any]) -> None:
    """The money that came in on a statement read - each movement once,
    however often its statement is read - and the days it covers: what the
    bank brought is compared with the till and with what is on record."""
    if not company_id or not transactions:
        return
    now = datetime.now(timezone.utc)
    for movement in transactions:
        if movement.amount <= 0 or not movement.id:
            continue
        await server.db.bank_inflows.update_one({"company_id": company_id, "id": movement.id}, {"$set": {
            "date": movement.date, "amount": round(float(movement.amount), 2), "counterparty": movement.counterparty or "",
            "description": movement.description or "", "reference": movement.reference or "",
            "card": is_card_settlement(movement.counterparty or "", movement.description or ""), "imported_at": now,
        }}, upsert=True)
    first, last = min(t.date for t in transactions), max(t.date for t in transactions)
    await server.db.bank_statement_spans.update_one(
        {"company_id": company_id, "from": first, "to": last}, {"$set": {"imported_at": now}}, upsert=True,
    )


async def _covered_days(company_id: str) -> List[Tuple[date, date]]:
    """The days the statements read cover, merged."""
    spans = await server.db.bank_statement_spans.find({"company_id": company_id}, {"_id": 0, "from": 1, "to": 1}).to_list(ALL_ROWS)
    ranges = sorted((business_day(span.get("from")), business_day(span.get("to"))) for span in spans)
    merged: List[Tuple[date, date]] = []
    for start, end in ranges:
        if start is None or end is None:
            continue
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _whole(covered: List[Tuple[date, date]], start: date, end: date) -> bool:
    return any(first <= start and end <= last for first, last in covered)


async def _bank_card_vs_till(company_id: str, scope: dict, periods: List[Tuple[date, date]]) -> Optional[dict]:
    """The card payments the bank brought against the till's card part - a
    day or two earlier - for each period the statements cover whole."""
    covered = await _covered_days(company_id)
    whole = [(start, end) for start, end in periods if _whole(covered, start, end)]
    if not whole:
        return None
    first, last = whole[-1][0], whole[0][1]
    inflows = await server.db.bank_inflows.find(
        {"company_id": company_id, "card": True, "date": {"$gte": first.isoformat(), "$lte": last.isoformat()}},
        {"_id": 0, "date": 1, "amount": 1},
    ).to_list(ALL_ROWS)
    lag = timedelta(days=SETTLEMENT_LAG_DAYS)
    days = await server.db.daily_revenue.find(
        {"$and": [scope, {"date": {"$gte": (first - lag).isoformat(), "$lte": (last - lag).isoformat()}}]},
        {"_id": 0, "date": 1, "card_revenue": 1},
    ).to_list(ALL_ROWS)
    rows: List[Dict[str, Any]] = []
    scores: List[float] = []
    for start, end in whole:
        settled = sum(float(i.get("amount") or 0) for i in inflows if start.isoformat() <= i["date"] <= end.isoformat())
        card = sum(float(d.get("card_revenue") or 0) for d in days
                   if (start - lag).isoformat() <= d["date"] <= (end - lag).isoformat())
        if settled <= 0 and card <= 0:
            continue
        excess = settled / card - 1 if card > 0 else 1.0
        rows.append({"from": start.isoformat(), "to": end.isoformat(), "bank": _money(settled), "card": _money(card),
                     "excess": round(excess, 4)})
        scores.append(risk.clamp((excess - BANK_EXCESS_FROM) / (BANK_EXCESS_FAR - BANK_EXCESS_FROM) * 100))
    if not rows:
        return None
    score = risk.lasting(scores[:RECENT_PERIODS])
    # The periods out of step - none while the whole is within the normal.
    flagged = sum(1 for period_score in scores if period_score >= risk.LEVEL_FLOORS[1]) if score >= risk.LEVEL_FLOORS[1] else 0
    return {"key": "bank_card_vs_till", "kind": "check", "status": "ok" if not flagged else "warning",
            "score": round(score), "level": risk.level_of(score), "count": flagged, "items": rows}


async def _bank_unexplained(company_id: str, scope: dict, today: date) -> Optional[dict]:
    """Money in the bank without a basis on record: not a card payment, no
    customer's payment recorded from it or of its amount near its day, no
    invoice issued and paid by bank for it."""
    covered = await _covered_days(company_id)
    if not covered:
        return None
    since = (today - timedelta(days=BANK_LOOSE_DAYS)).isoformat()
    inflows = await server.db.bank_inflows.find(
        {"company_id": company_id, "date": {"$gte": since}}, {"_id": 0},
    ).to_list(ALL_ROWS)
    if not inflows:
        return None
    receivables = await server.db.receivables.find(
        {"$and": [scope, {"payments.0": {"$exists": True}}]}, {"_id": 0, "payments": 1},
    ).to_list(ALL_ROWS)
    paid_in = [payment for receivable in receivables for payment in receivable.get("payments") or []
               if payment.get("method") != "cash"]
    recorded = {str(payment.get("bank_transaction")) for payment in paid_in if payment.get("bank_transaction")}
    issued = await server.db.billing_documents.find(
        {"$and": [scope, ISSUED_INVOICES, {"payment_method": "bank_transfer", "issue_date": {"$gte": since}}]},
        {"_id": 0, "issue_date": 1, "total_amount": 1},
    ).to_list(ALL_ROWS)

    def explained(movement: dict) -> bool:
        if movement.get("card") or movement.get("id") in recorded:
            return True
        on = business_day(movement.get("date"))
        amount = float(movement.get("amount") or 0)
        for payment in paid_in:
            paid_on = business_day(payment.get("date"))
            if paid_on and on and abs((paid_on - on).days) <= 3 and abs(float(payment.get("amount") or 0) - amount) <= 0.01:
                return True
        for document in issued:
            issued_on = business_day(document.get("issue_date"))
            if issued_on and on and 0 <= (on - issued_on).days <= 60 and abs(float(document.get("total_amount") or 0) - amount) <= 0.01:
                return True
        return False

    loose = sorted((m for m in inflows if not explained(m)), key=lambda m: -float(m.get("amount") or 0))
    total_in = sum(float(m.get("amount") or 0) for m in inflows)
    loose_sum = sum(float(m.get("amount") or 0) for m in loose)
    share = loose_sum / total_in if total_in > 0 else 0.0
    score = min(BANK_LOOSE_CAP, risk.clamp((share - BANK_LOOSE_FROM) / (BANK_LOOSE_FAR - BANK_LOOSE_FROM) * 100))
    return {
        "key": "bank_unexplained", "kind": "check", "status": "ok" if score < risk.LEVEL_FLOORS[1] else "warning",
        "score": round(score), "level": risk.level_of(score), "count": len(loose), "total": _money(loose_sum),
        "share": round(share, 4),
        "items": [{"date": m.get("date"), "amount": _money(m.get("amount")), "counterparty": m.get("counterparty") or "",
                   "description": m.get("description") or ""} for m in loose[:BANK_SHOWN]],
    }


async def _write_offs(scope: dict, periods: List[Tuple[date, date]], series: List[dict]) -> Optional[dict]:
    """The write-offs against the purchases: far from what is usual for
    waste, or from the business's own share since it started keeping them."""
    first, last = periods[-1][0], periods[0][1]
    kept = await server.db.write_offs.find(scope, {"_id": 0, "date": 1, "value": 1}).sort("date", 1).to_list(ALL_ROWS)
    if not kept:
        return None
    started = business_day(kept[0].get("date"))
    written = [0.0] * len(periods)
    for row in kept:
        on = business_day(row.get("date"))
        if on and first <= on <= last:
            written[(last - on).days // PERIOD_DAYS] += float(row.get("value") or 0)
    purchases = [part["purchases"] for part in series]
    shares = [_ratio(written[i], purchases[i]) for i in range(len(periods))]
    recent = shares[:RECENT_PERIODS]
    known = [share for share in recent if share is not None]
    value = _ratio(sum(written[:RECENT_PERIODS]), sum(purchases[:RECENT_PERIODS]))
    if value is None or not known:
        return None
    score = risk.lasting([risk.clamp((share - WRITE_OFF_USUAL) / (WRITE_OFF_FAR - WRITE_OFF_USUAL) * 100) for share in known])
    # The business's own share, only from when it started keeping them.
    kept_since = [shares[i] for i in range(RECENT_PERIODS, len(periods)) if started and periods[i][0] >= started]
    normal = risk.baseline([share for share in kept_since if share is not None], min_spread=0.01)
    usual = None
    if normal:
        own = risk.lasting([risk.deviation_score(z) if z > 0 else 0.0 for z in (risk.deviation(s, normal) for s in known)])
        score = max(score, min(own, WRITE_OFF_OWN_CAP))
        usual = round(normal["median"], 4)
    return {"key": "write_offs", "kind": "trend", "score": round(score), "level": risk.level_of(score),
            "value": round(value, 4), "usual": usual, "direction": "up",
            "recent": [round(share, 4) if share is not None else None for share in recent],
            "amount": _money(sum(written[:RECENT_PERIODS]))}


async def _purchases_before(scope: dict, day: date) -> float:
    """The purchases without VAT of the 90 days to a day."""
    invoices = await server.db.invoices.find(
        {"$and": [scope, NOT_AN_ASSET, {"date": {"$gte": day_start_utc(day - timedelta(days=89)), "$lte": day_start_utc(day)}}]},
        {"_id": 0, "amount_without_vat": 1, "total_amount": 1, "vat_amount": 1},
    ).to_list(ALL_ROWS)
    return sum(invoice_net(invoice) for invoice in invoices)


async def _stock_level(scope: dict, today: date) -> Optional[dict]:
    """The stock last counted, as months of purchases on the shelves -
    against the business's earlier counts - and a count long ago."""
    counts = await server.db.stock_counts.find(scope, {"_id": 0, "date": 1, "value": 1}).sort("date", 1).to_list(ALL_ROWS)
    if not counts:
        return None
    months: List[Optional[float]] = []
    for count in counts:
        on = business_day(count.get("date"))
        bought = await _purchases_before(scope, on) if on else 0.0
        months.append(float(count.get("value") or 0) / (bought / 3) if bought > 0 else None)
    latest, latest_months = counts[-1], months[-1]
    latest_day = business_day(latest.get("date"))
    stale = bool(latest_day and (today - latest_day).days > STOCK_STALE_DAYS)
    score = STOCK_STALE_SCORE if stale else 0.0
    usual = None
    if latest_months is not None:
        score = max(score, risk.clamp((latest_months - STOCK_MONTHS_USUAL) / (STOCK_MONTHS_FAR - STOCK_MONTHS_USUAL) * 100))
        normal = risk.baseline([m for m in months[:-1] if m is not None], min_spread=0.25)
        if normal:
            z = risk.deviation(latest_months, normal)
            score = max(score, min(risk.deviation_score(z) if z > 0 else 0.0, STOCK_OWN_CAP))
            usual = round(normal["median"], 2)
    return {"key": "stock_level", "kind": "check", "status": "ok" if score < risk.LEVEL_FLOORS[1] else "warning",
            "score": round(score), "level": risk.level_of(score), "count": 1 if score >= risk.LEVEL_FLOORS[1] else 0,
            "months": round(latest_months, 2) if latest_months is not None else None, "usual": usual,
            "date": latest.get("date"), "value": _money(latest.get("value")), "stale": stale, "counts": len(counts)}


async def _cash_near_limit(scope: dict, today: date) -> dict:
    since = today - timedelta(days=NEAR_LIMIT_DAYS)
    floor = round(CASH_PAYMENT_LIMIT * NEAR_LIMIT_SHARE, 2)
    invoices = await server.db.invoices.find(
        {"$and": [scope, NOT_A_CREDIT_NOTE, PAID_IN_CASH, {"date": {"$gte": day_start_utc(since)}}]},
        {"_id": 0, "id": 1, "date": 1, "supplier": 1, "invoice_number": 1, "total_amount": 1,
         "payment_method": 1, "paid_amount": 1, "payments": 1},
    ).to_list(ALL_ROWS)
    items = []
    for invoice in invoices:
        for on, amount in _cash_payments(invoice):
            if floor <= amount < CASH_PAYMENT_LIMIT - 0.005:
                items.append({"id": invoice.get("id"), "date": on.isoformat(), "party": invoice.get("supplier") or "",
                              "number": invoice.get("invoice_number"), "cash": _money(amount)})
    items.sort(key=lambda item: item["date"], reverse=True)
    count = len(items)
    score = 0.0 if count < 2 else 45.0 if count == 2 else 55.0 if count == 3 else 70.0
    return {"key": "cash_near_limit", "kind": "check", "status": "ok" if count < 2 else "warning",
            "score": round(score), "level": risk.level_of(score), "count": count, "items": items[:MAX_ITEMS],
            "from": floor, "limit": CASH_PAYMENT_LIMIT}


async def financial_health_for(company_id: Optional[str], scope: dict, user: User) -> dict:
    """The indicators this viewer's rights reach - each needs the figures it
    is read from (the till, the purchases, the invoices issued, the tips) -
    and the picture's score from them."""
    granted = set(user.permissions or [])
    visibility = get_financial_visibility(user)
    today = today_local()
    since = today - timedelta(days=WINDOW_DAYS)
    indicators: List[dict] = []
    if "add_revenue" in granted or visibility["statistics"]:
        indicators.append(_scored(await _card_over_till(scope, since)))
        z_reports = await _z_report_mismatch(scope, since)
        if z_reports:
            indicators.append(_scored(z_reports))
    if company_id and visibility["statistics"]:
        book = await _cash_below_zero(company_id, scope, since, today)
        if book:
            indicators.append(_scored(book))
    purchases, sales = "manage_invoices" in granted, "issue_invoices" in granted
    if purchases or sales:
        indicators.append(_scored(await _cash_over_limit(scope, since, purchases, sales)))
    if purchases:
        indicators.append(await _cash_near_limit(scope, today))
        indicators.append(_scored(await _supplier_eik(scope, since)))
    if visibility["statistics"]:
        periods = _periods(today)
        series = await _series(scope, periods, purchases=True)
        trends = [_purchases_to_sales(series), _card_share(series)]
        if company_id:
            trends.append(await _material_usage(company_id, periods, series))
            if visibility["profit"]:
                trends.append(await _profit_change(company_id, user, periods, series, visibility["payroll"]))
        if company_id:
            bank = [await _bank_card_vs_till(company_id, scope, periods), await _bank_unexplained(company_id, scope, today)]
            trends.extend(bank)
            if not any(bank) and not await server.db.bank_statement_spans.find_one({"company_id": company_id}):
                # No statement read yet: say what would let the bank be compared.
                trends.append({"key": "bank_card_vs_till", "kind": "trend", "learning": True, "needs": "statement"})
        if purchases:
            trends.append(await _write_offs(scope, periods, series))
            trends.append(await _stock_level(scope, today))
        if visibility["pocket_money"]:
            trends.append(_tips_share(series))
        indicators.extend(trend for trend in trends if trend)
    learning = [indicator for indicator in indicators if indicator.get("learning")]
    scored = [indicator for indicator in indicators if not indicator.get("learning")]
    scored.sort(key=lambda indicator: -indicator["score"])
    score = risk.combine(indicator["score"] for indicator in scored)
    return {
        "score": round(score), "level": risk.level_of(score), "indicators": scored, "learning": learning,
        "since": since.isoformat(), "cash_limit": CASH_PAYMENT_LIMIT,
    }


@router.get("/financial-health")
async def get_financial_health(current_user: User = Depends(get_current_user)):
    company_id, scope = await get_company_scope(current_user)
    return await financial_health_for(company_id, scope, current_user)


async def financial_health_signal(company_id, scope, current_user, visibility) -> Optional[dict]:
    """On Home from the "review recommended" level up - it opens the screen."""
    if not company_id:
        return None
    health = await financial_health_for(company_id, scope, current_user)
    if health["level"] < 2:
        return None
    flagged = [indicator for indicator in health["indicators"] if indicator["level"] >= 2]
    bg = ", ".join(CHECK_NAMES[indicator["key"]][0] for indicator in flagged)
    en = ", ".join(CHECK_NAMES[indicator["key"]][1] for indicator in flagged)
    label = LEVEL_NAMES[health["level"]]
    fingerprint = "|".join(f"{indicator['key']}:{indicator['level']}" for indicator in flagged)
    high = health["level"] >= 3
    return {
        "key": "financial_health", "severity": "critical" if high else "warning",
        "priority": 86 if high else 62, "title": tr("Финансово здраве", "Financial health"),
        "detail": tr(f"{label[0]}: {bg}.", f"{label[1]}: {en}."),
        "route": "/financial-health", "fingerprint": f"financial_health|{fingerprint}",
    }
