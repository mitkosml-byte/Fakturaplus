"""End-to-end API regression suite for Фактура+.

Committed version of the ad-hoc manual test script used throughout
development, converted to real pytest so it runs as part of CI/local
`pytest` instead of only ever being run by hand. Tests share one
in-memory database and largely one owner/staff pair across the whole
module (like the original script), so they run in file order and build
on each other's state - this mirrors real usage (an owner invites staff,
enters revenue, then checks permission gating against that same data)
rather than testing each endpoint in total isolation.
"""
import time
from datetime import datetime

from services.business_calendar import today_local

from .conftest import auth_headers as h


def person_of(client, headers, user_id, **changes):
    """The team's own record of the person with this account (services/
    people) - made by itself; given the changes asked for."""
    people = client.get("/api/employees", headers=headers).json()
    person = next(p for p in people if p["key"] == user_id)
    if changes:
        r = client.put(f"/api/employees/{person['id']}", headers=headers, json=changes)
        assert r.status_code == 200, r.text
        person = r.json()
    return person

TS = int(time.time())
# The month on the business's clock, as the program counts it - not the
# server's UTC clock, still on the last month in the first hours of a new one.
CURRENT_MONTH = today_local().strftime("%Y-%m")

# Shared across test functions within this module, mirroring the shared
# variables the original manual script used (owner_token, invoice_id, ...).
STATE = {}


def test_auth(client):
    owner_email = f"master_owner_{TS}@test.com"
    r = client.post("/api/auth/register", json={"name": "Master Owner", "email": owner_email, "password": "Passw0rd1"})
    assert r.status_code == 200, r.text
    STATE["owner_token"] = r.json()["session_token"]
    STATE["owner_id"] = r.json()["user"]["user_id"]

    r = client.post("/api/auth/login", json={"email": owner_email, "password": "WrongPass1"})
    assert r.status_code == 401 and r.json()["detail"] == "Невалиден имейл или парола"

    r = client.post("/api/auth/login", json={"email": owner_email, "password": "Passw0rd1"})
    assert r.status_code == 200

    r = client.get("/api/auth/me", headers=h(STATE["owner_token"]))
    assert r.status_code == 200 and r.json()["role"] == "owner"


def test_profile_picture_and_directory(client):
    """PUT /auth/me/picture: validates format/size, persists, clearable.
    GET /company/directory: every company member's name+picture - used to
    resolve identity wherever a document only stores a user_id/name
    snapshot (audit log, calendar, chat, invoices' "scanned by")."""
    owner = h(STATE["owner_token"])

    # Malformed/oversized payloads rejected before anything is persisted.
    r = client.put("/api/auth/me/picture", headers=owner, json={"picture": "not-a-data-uri"})
    assert r.status_code == 400
    r = client.put("/api/auth/me/picture", headers=owner, json={"picture": "data:image/png;base64," + ("A" * 800_000)})
    assert r.status_code == 413

    small_picture = "data:image/png;base64," + ("A" * 100)
    r = client.put("/api/auth/me/picture", headers=owner, json={"picture": small_picture})
    assert r.status_code == 200 and r.json()["picture"] == small_picture

    r = client.get("/api/auth/me", headers=owner)
    assert r.json()["picture"] == small_picture

    r = client.get("/api/company/directory", headers=owner)
    assert r.status_code == 200
    me = next(u for u in r.json() if u["user_id"] == STATE["owner_id"])
    assert me["picture"] == small_picture
    assert me["name"]

    # Clearing it (picture: null) removes it again, everywhere it's resolved from.
    r = client.put("/api/auth/me/picture", headers=owner, json={"picture": None})
    assert r.status_code == 200 and r.json()["picture"] is None
    r = client.get("/api/auth/me", headers=owner)
    assert r.json()["picture"] is None
    r = client.get("/api/company/directory", headers=owner)
    me = next(u for u in r.json() if u["user_id"] == STATE["owner_id"])
    assert me["picture"] is None


def test_invoices(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/invoices", headers=owner, json={
        "supplier": "Тест Доставчик ЕООД", "invoice_number": "INV-0001",
        "amount_without_vat": 100, "vat_amount": 20, "total_amount": 120, "date": "2026-09-01",
    })
    assert r.status_code == 200, r.text
    invoice_id = r.json()["id"]

    r = client.get("/api/invoices", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1

    r = client.get("/api/invoices?supplier=Тест", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1

    r = client.get(f"/api/invoices/{invoice_id}", headers=owner)
    assert r.status_code == 200

    r = client.put(f"/api/invoices/{invoice_id}", headers=owner, json={"total_amount": 150})
    assert r.status_code == 200 and r.json()["total_amount"] == 150

    # Re-saving the exact same value must not 404 (modified_count == 0 is
    # not "not found" - see the fix for this bug).
    r = client.put(f"/api/invoices/{invoice_id}", headers=owner, json={"total_amount": 150})
    assert r.status_code == 200

    # Regex-injection defense sanity check (should not error, should not
    # match unrelated data via an unescaped metacharacter).
    r = client.get("/api/invoices?supplier=.*", headers=owner)
    assert r.status_code == 200

    # Negative/zero amounts must be rejected at the API boundary.
    r = client.post("/api/invoices", headers=owner, json={
        "supplier": "X", "invoice_number": "BAD-1",
        "amount_without_vat": 10, "vat_amount": 2, "total_amount": -12, "date": "2026-09-01",
    })
    assert r.status_code == 422

    r = client.delete(f"/api/invoices/{invoice_id}", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/invoices", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 0


def test_invoice_item_quantity_correction(client):
    """Real incident: OCR (or a manual entry) read a 6-pack as "1 бр.", so
    the per-unit price looked 6x higher than it actually is and fired a
    bogus price-change alert. The invoice item's quantity/unit_price must
    be correctable after the fact, and item_price_history (what price
    alerts and reorder-nudges actually read) must follow the correction -
    fixing only the invoice would leave the exact same wrong per-unit
    price poisoning every future comparison, making the NEXT (correctly
    entered) purchase look like the anomaly instead."""
    import asyncio
    import server as server_module

    owner = h(STATE["owner_token"])
    r = client.post("/api/invoices", headers=owner, json={
        "supplier": "Хлебозавод Тест ЕООД", "invoice_number": f"INV-ITEMS-{TS}",
        "amount_without_vat": 70, "vat_amount": 14, "total_amount": 84, "date": "2026-09-15",
        "items": [
            {"name": "хлебче пакет", "quantity": 1, "unit": "бр.", "unit_price": 60},
            {"name": "кроасан", "quantity": 10, "unit": "бр.", "unit_price": 1},
        ],
    })
    assert r.status_code == 200, r.text
    invoice = r.json()
    invoice_id = invoice["id"]
    item_id = next(it["id"] for it in invoice["items"] if it["name"] == "хлебче пакет")
    other_item_id = next(it["id"] for it in invoice["items"] if it["name"] == "кроасан")

    # Correct it: it was actually a 6-pack, so quantity=6 and unit_price=10
    # (same 60 total for that line - nothing about the physical purchase
    # changed, only how it was recorded).
    r = client.put(f"/api/invoices/{invoice_id}", headers=owner, json={
        "items": [{"id": item_id, "quantity": 6, "unit_price": 10}],
    })
    assert r.status_code == 200, r.text
    updated_items = {it["id"]: it for it in r.json()["items"]}
    corrected = updated_items[item_id]
    assert corrected["quantity"] == 6
    assert corrected["unit_price"] == 10
    assert corrected["total_price"] == 60
    assert corrected["vat_amount"] == 12.0
    # The other item on the same invoice, not named in the update, must be
    # untouched.
    assert updated_items[other_item_id]["quantity"] == 10
    assert updated_items[other_item_id]["unit_price"] == 1

    history = asyncio.run(
        server_module.db.item_price_history.find_one(
            {"invoice_id": invoice_id, "item_name": "хлебче пакет"}, {"_id": 0}
        )
    )
    assert history is not None
    assert history["quantity"] == 6
    assert history["unit_price"] == 10

    # Cleanup - this shares STATE["owner_token"]'s company with every other
    # test in this module, several of which assert exact totals (ROI,
    # statistics) computed over all of that company's invoices.
    r = client.delete(f"/api/invoices/{invoice_id}", headers=owner)
    assert r.status_code == 200


def test_daily_revenue(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/daily-revenue", headers=owner, json={
        "date": "2026-09-10", "fiscal_revenue": 100, "pocket_money": 20, "vat_rate_percent": 20,
    })
    assert r.status_code == 200

    # Second save for the same date edits in place - REPLACED, not summed.
    r = client.post("/api/daily-revenue", headers=owner, json={
        "date": "2026-09-10", "fiscal_revenue": 100, "pocket_money": 15, "vat_rate_percent": 20,
    })
    assert r.status_code == 200
    assert r.json()["pocket_money"] == 15

    r = client.get("/api/daily-revenue/by-date/2026-09-10", headers=owner)
    assert r.status_code == 200 and r.json()["pocket_money"] == 15

    r = client.get("/api/daily-revenue/today", headers=owner)
    assert r.status_code == 200


def test_customers_and_receivables(client):
    """Module 7 Finding #2: the mirror image of payables (what the
    business owes suppliers, already covered by test_invoices'
    payment_status filters) - what customers owe the business."""
    owner = h(STATE["owner_token"])

    r = client.post("/api/customers", headers=owner, json={"name": "Иван Иванов", "phone": "0888123456"})
    assert r.status_code == 200, r.text
    customer_id = r.json()["id"]

    r = client.get("/api/customers?search=Иван", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1

    r = client.put(f"/api/customers/{customer_id}", headers=owner, json={"email": "ivan@test.com"})
    assert r.status_code == 200 and r.json()["email"] == "ivan@test.com"

    # A receivable doesn't require a Customer record - customer_name alone
    # is enough (the "lightweight, never a CRM" boundary from the audit).
    r = client.post("/api/receivables", headers=owner, json={
        "customer_name": "Петър Петров (без запис)", "amount": 150, "due_date": "2020-01-01",
    })
    assert r.status_code == 200, r.text
    overdue_id = r.json()["id"]

    r = client.post("/api/receivables", headers=owner, json={
        "customer_id": customer_id, "customer_name": "Иван Иванов", "amount": 80, "due_date": "2099-01-01",
    })
    assert r.status_code == 200
    not_due_id = r.json()["id"]

    # Validation: amount must be positive.
    r = client.post("/api/receivables", headers=owner, json={"customer_name": "x", "amount": 0})
    assert r.status_code == 422

    r = client.get("/api/receivables?status=overdue", headers=owner)
    assert r.status_code == 200
    overdue_ids = {x["id"] for x in r.json()}
    assert overdue_id in overdue_ids and not_due_id not in overdue_ids

    r = client.get("/api/receivables/summary", headers=owner)
    assert r.status_code == 200
    summary = r.json()
    assert summary["total_owed"] == 230 and summary["unpaid_count"] == 2
    assert summary["total_overdue"] == 150 and summary["overdue_count"] == 1

    # Marking paid stamps paid_at/paid_amount and drops it out of the
    # overdue/unpaid totals.
    r = client.put(f"/api/receivables/{overdue_id}", headers=owner, json={"is_paid": True})
    assert r.status_code == 200
    assert r.json()["is_paid"] is True and r.json()["paid_amount"] == 150 and r.json()["paid_at"] is not None

    r = client.get("/api/receivables/summary", headers=owner)
    assert r.json()["total_owed"] == 80 and r.json()["overdue_count"] == 0

    r = client.delete(f"/api/receivables/{not_due_id}", headers=owner)
    assert r.status_code == 200
    r = client.delete(f"/api/customers/{customer_id}", headers=owner)
    assert r.status_code == 200

    # A staff member without add_revenue must be refused - created
    # directly against the DB (same shortcut other tests in this module
    # use for an extra user) rather than through the rate-limited
    # register/invite/accept flow, which is already exercised elsewhere.
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    no_revenue_staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    no_revenue_staff_token = uuid_module.uuid4().hex

    async def _make_no_revenue_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": no_revenue_staff_id, "email": f"{no_revenue_staff_id}@test.com", "name": "No Revenue Staff",
            # A non-empty list that excludes add_revenue - an EMPTY list is
            # treated by sanitize_user as "never configured" and silently
            # backfilled to the role's default set, which would defeat
            # this exact check.
            "role": "staff", "company_id": me["company_id"], "permissions": ["view_statistics"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": no_revenue_staff_id, "session_token": no_revenue_staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_no_revenue_staff())
    r = client.post("/api/customers", headers=h(no_revenue_staff_token), json={"name": "x"})
    assert r.status_code == 403


def test_billing_documents(client):
    """Module 7 Finding #3 (decided): a non-fiscal bill/quote - a quote
    never touches receivables, a bill automatically creates one (Module
    11's "full non-fiscal loop")."""
    owner = h(STATE["owner_token"])

    # A quote is just a document - no money owed yet, no receivable.
    r = client.post("/api/billing-documents", headers=owner, json={
        "doc_type": "quote", "customer_name": "Оферта Клиент",
        "items": [{"name": "Монтаж", "quantity": 2, "unit": "час", "unit_price": 30}],
    })
    assert r.status_code == 200, r.text
    quote = r.json()
    assert quote["total_amount"] == 60
    assert quote["receivable_id"] is None

    # A bill IS money owed - must auto-create a matching receivable.
    r = client.post("/api/billing-documents", headers=owner, json={
        "doc_type": "bill", "customer_name": "Сметка Клиент",
        "items": [{"name": "Труд", "quantity": 1, "unit": "бр.", "unit_price": 100}],
        "notes": "Поправка на инсталация",
    })
    assert r.status_code == 200, r.text
    bill = r.json()
    assert bill["total_amount"] == 100
    assert bill["receivable_id"] is not None

    r = client.get("/api/receivables?status=unpaid", headers=owner)
    assert r.status_code == 200
    matching = [x for x in r.json() if x["id"] == bill["receivable_id"]]
    assert len(matching) == 1 and matching[0]["amount"] == 100 and matching[0]["customer_name"] == "Сметка Клиент"

    # Empty items list must be rejected, not silently accepted as a 0-total doc.
    r = client.post("/api/billing-documents", headers=owner, json={"customer_name": "x", "items": []})
    assert r.status_code == 422

    # PDF export must actually return a PDF.
    r = client.get(f"/api/billing-documents/{bill['id']}/pdf", headers=owner)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")

    r = client.get("/api/billing-documents", headers=owner)
    assert r.status_code == 200 and len(r.json()) >= 2

    r = client.delete(f"/api/billing-documents/{quote['id']}", headers=owner)
    assert r.status_code == 200
    r = client.get(f"/api/billing-documents/{quote['id']}", headers=owner)
    assert r.status_code == 404


def test_expenses(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/expenses", headers=owner, json={"description": "Гориво", "amount": 50, "date": "2026-09-10"})
    assert r.status_code == 200
    exp1_id = r.json()["id"]

    r = client.post("/api/expenses", headers=owner, json={"description": "Канцеларски материали", "amount": 30, "date": "2026-09-10"})
    assert r.status_code == 200

    r = client.get("/api/expenses", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 2

    r = client.delete(f"/api/expenses/{exp1_id}", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/expenses", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1


def test_personal_expenses(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/personal-expenses", headers=owner, json={
        "amount": 200, "description": "Лична инвестиция", "expense_type": "investment", "category": "other",
        "period_month": 9, "period_year": 2026,
    })
    assert r.status_code == 200
    pe_id = r.json()["id"]

    r = client.get("/api/personal-expenses", headers=owner)
    assert r.status_code == 200 and len(r.json()["personal_expenses"]) == 1

    r = client.delete(f"/api/personal-expenses/{pe_id}", headers=owner)
    assert r.status_code == 200


def test_budget(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/budget", headers=owner, json={"month": CURRENT_MONTH, "expense_limit": 500, "alert_threshold": 80})
    assert r.status_code == 200

    # Re-saving for the same month overwrites, it doesn't duplicate.
    r = client.post("/api/budget", headers=owner, json={"month": CURRENT_MONTH, "expense_limit": 1000, "alert_threshold": 90})
    assert r.status_code == 200

    r = client.get("/api/budget", headers=owner)
    budgets = r.json()["budgets"]
    assert len(budgets) == 1 and budgets[0]["expense_limit"] == 1000

    r = client.get("/api/budget/status", headers=owner)
    assert r.status_code == 200 and r.json()["has_budget"] is True

    r = client.post("/api/recurring-expenses", headers=owner, json={
        "description": "Наем", "amount": 500, "day_of_month": 1,
    })
    assert r.status_code == 200
    recurring_id = r.json()["id"]

    r = client.get("/api/recurring-expenses", headers=owner)
    assert r.status_code == 200 and len(r.json()["recurring_expenses"]) == 1

    r = client.delete(f"/api/recurring-expenses/{recurring_id}", headers=owner)
    assert r.status_code == 200


def test_statistics(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/statistics/summary", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/statistics/chart-data?period=month", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/statistics/suppliers", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/statistics/items", headers=owner)
    assert r.status_code == 200


def test_roi_and_forecast(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/roi/analysis", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/roi/trend", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/forecast/expenses", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/forecast/revenue", headers=owner)
    assert r.status_code == 200


def test_employees_and_payroll(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/employees", headers=owner, json={
        "name": "Иван Иванов", "position": "Продавач", "base_salary": 1000, "agreement_type": "gross",
    })
    assert r.status_code == 200
    emp_id = r.json()["id"]

    r = client.get("/api/payroll/rates", headers=owner)
    assert r.status_code == 200

    r = client.post("/api/payroll/preview", headers=owner, json={
        "employee_id": emp_id, "period_month": 9, "period_year": 2026, "gross_amount": 1000,
    })
    assert r.status_code == 200 and "net_amount" in r.json()

    r = client.post("/api/payroll", headers=owner, json={
        "employee_id": emp_id, "period_month": 9, "period_year": 2026, "gross_amount": 1000,
    })
    assert r.status_code == 200
    payroll_id = r.json().get("id")

    r = client.get("/api/payroll", headers=owner)
    assert r.status_code == 200 and len(r.json()) >= 1

    if payroll_id:
        r = client.delete(f"/api/payroll/{payroll_id}", headers=owner)
        assert r.status_code == 200

    r = client.delete(f"/api/employees/{emp_id}", headers=owner)
    assert r.status_code == 200


def test_payroll_import_entry_matching():
    """_match_payroll_import_entries is the pure-function core of the
    accountant-ведомост PDF import (routers/payroll.py) - unit-testable
    without a live Anthropic call, unlike the preview endpoint itself.
    Must: (1) fuzzy-match a parsed name to the right Employee despite
    punctuation/casing differences, (2) leave a genuinely unmatched name
    unmatched rather than forcing a weak guess, and (3) flag an employee
    who already has a payroll_entries doc for this exact period."""
    from routers.payroll import _match_payroll_import_entries

    employees = [
        {"id": "e1", "name": "Виолета Петрова Новакова"},
        {"id": "e2", "name": "Галина Христова Златева"},
    ]
    parsed = [
        {"name": "виолета петрова новакова"},  # same name, different case - must still match e1
        {"name": "Съвсем Друго Име Непознато"},  # no real employee is this - must stay unmatched
    ]
    result = _match_payroll_import_entries(parsed, employees, employees_with_existing_entry={"e1"})

    violeta = result[0]
    assert violeta["matched_employee_id"] == "e1"
    assert violeta["matched_employee_name"] == "Виолета Петрова Новакова"
    assert violeta["already_imported"] is True

    unknown = result[1]
    assert unknown["matched_employee_id"] is None
    assert unknown["matched_employee_name"] is None
    assert unknown["already_imported"] is False


def test_payroll_import_commit(client):
    """The accountant-ведомост PDF import's commit step: creates a
    payroll_entries doc carrying the REAL numbers from the PDF through
    verbatim (not recomputed via calculate_payroll's own approximation),
    tagged source=accountant_import, and must refuse to silently duplicate
    an entry already imported for the same employee+period."""
    owner = h(STATE["owner_token"])
    r = client.post("/api/employees", headers=owner, json={
        "name": "Ведомост Тестов", "position": "Готвач", "base_salary": 900, "agreement_type": "gross",
    })
    assert r.status_code == 200
    emp_id = r.json()["id"]

    entry = {
        "employee_id": emp_id, "period_month": 9, "period_year": 2026,
        "gross_amount": 409.50, "insurance_base": 409.50,
        "employee_contributions": 56.44, "employer_contributions": 77.48,
        "income_tax": 35.31, "other_deductions": 0, "net_amount": 317.76,
    }
    r = client.post("/api/payroll/import/commit", headers=owner, json={"entries": [entry]})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["imported"] == 1 and result["skipped"] == []

    r = client.get("/api/payroll?year=2026&month=9", headers=owner)
    assert r.status_code == 200
    created = next(e for e in r.json() if e["employee_id"] == emp_id)
    assert created["source"] == "accountant_import"
    assert created["net_amount"] == 317.76
    assert created["income_tax"] == 35.31
    # total_employer_cost = gross + employer_contributions (+ food vouchers/
    # additional insurance, both 0 for this employee) - the REAL gross/
    # employer figures from the ведомост, not an estimate.
    assert created["total_employer_cost"] == round(409.50 + 77.48, 2)

    # Re-importing the same employee+period must be skipped, never silently
    # duplicated.
    r = client.post("/api/payroll/import/commit", headers=owner, json={"entries": [entry]})
    assert r.status_code == 200
    result = r.json()
    assert result["imported"] == 0 and len(result["skipped"]) == 1

    r = client.delete(f"/api/payroll/{created['id']}", headers=owner)
    assert r.status_code == 200
    r = client.delete(f"/api/employees/{emp_id}", headers=owner)
    assert r.status_code == 200


def test_payroll_import_preview_size_gate(client):
    """Regression check: no AI key locally, so this only confirms an
    oversized PDF is rejected cleanly instead of crashing - mirrors
    test_ocr_size_gate's own reasoning for the same local-env constraint."""
    owner = h(STATE["owner_token"])
    huge_file = ("ведомост.pdf", b"%PDF-1.4 " + b"A" * 15_000_001, "application/pdf")
    r = client.post("/api/payroll/import/preview", headers=owner, files={"file": huge_file})
    assert r.status_code in (413, 503)


def test_payroll_import_commit_reflects_in_statistics_summary(client):
    """The whole point of importing the accountant's real ведомост is that
    it counts toward business expenses exactly like a manually-entered
    payroll entry does (get_payroll_cost_for_period, surfaced as
    total_payroll_cost in /statistics/summary) - same assertion pattern as
    test_payroll_counted_in_expenses_toggle, but for the accountant_import
    path specifically, since that's the one a user can't otherwise verify
    without a live Anthropic call."""
    owner = h(STATE["owner_token"])

    r = client.post("/api/employees", headers=owner, json={"name": "Import Stats Test Employee", "base_salary": 500})
    assert r.status_code == 200, r.text
    employee_id = r.json()["id"]

    r = client.get("/api/statistics/summary?start_date=2026-08-01&end_date=2026-08-31", headers=owner)
    assert r.status_code == 200
    baseline_payroll_cost = r.json()["total_payroll_cost"]

    entry = {
        "employee_id": employee_id, "period_month": 8, "period_year": 2026,
        "gross_amount": 500, "insurance_base": 500,
        "employee_contributions": 68.9, "employer_contributions": 94.6,
        "income_tax": 43.11, "other_deductions": 0, "net_amount": 387.99,
    }
    r = client.post("/api/payroll/import/commit", headers=owner, json={"entries": [entry]})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    r = client.get("/api/payroll?year=2026&month=8", headers=owner)
    entry_id = next(e for e in r.json() if e["employee_id"] == employee_id)["id"]
    expected_employer_cost = round(500 + 94.6, 2)

    r = client.get("/api/statistics/summary?start_date=2026-08-01&end_date=2026-08-31", headers=owner)
    assert r.status_code == 200
    assert round(r.json()["total_payroll_cost"], 2) == round(baseline_payroll_cost + expected_employer_cost, 2)

    r = client.delete(f"/api/payroll/{entry_id}", headers=owner)
    assert r.status_code == 200
    r = client.delete(f"/api/employees/{employee_id}", headers=owner)
    assert r.status_code == 200


def test_fixed_assets(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/assets", headers=owner, json={
        "name": "Лаптоп Dell", "category": "cat_iv", "acquisition_date": "2026-01-15",
        "in_service_date": "2026-01-15", "acquisition_value": 2000,
    })
    assert r.status_code == 200
    asset_id = r.json()["id"]

    r = client.get("/api/assets", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1

    r = client.get("/api/assets/categories", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/assets/summary", headers=owner)
    assert r.status_code == 200

    r = client.delete(f"/api/assets/{asset_id}", headers=owner)
    assert r.status_code == 200


def test_items_price_tracking(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/items/price-alert-settings", headers=owner)
    assert r.status_code == 200

    r = client.put("/api/items/price-alert-settings", headers=owner, json={"threshold_percent": 15, "enabled": True})
    assert r.status_code == 200

    r = client.get("/api/items/price-alerts", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/items/merge-mappings", headers=owner)
    assert r.status_code == 200

    r = client.post("/api/items/ai-merge", headers=owner)
    assert r.status_code == 200


def test_notifications_and_company(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/notifications/settings", headers=owner)
    assert r.status_code == 200

    r = client.put("/api/notifications/settings", headers=owner, json={"daily_push_enabled": True, "daily_push_hour": 9})
    assert r.status_code == 200

    r = client.get("/api/company", headers=owner)
    assert r.status_code == 200


def test_utils(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/utils/validate-eik?eik=131059528", headers=owner)
    assert r.status_code == 200


def test_roles_invitations_permissions(client):
    owner = h(STATE["owner_token"])
    staff_email = f"master_staff_{TS}@test.com"
    r = client.post("/api/auth/register", json={"name": "Master Staff", "email": staff_email, "password": "Passw0rd1"})
    assert r.status_code == 200
    staff_token = r.json()["session_token"]
    staff_id = r.json()["user"]["user_id"]
    staff = h(staff_token)

    r = client.post("/api/invitations", headers=owner, json={"email": staff_email, "role": "accountant"})
    assert r.status_code == 200
    code = r.json()["invitation"]["code"]

    r = client.get("/api/invitations", headers=owner)
    assert r.status_code == 200 and len(r.json()) == 1

    r = client.post("/api/invitations/accept", headers=staff, json={"code": code})
    assert r.status_code == 200

    r = client.get("/api/auth/users", headers=owner)
    users = r.json()
    accountant_entry = next((u for u in users if u["user_id"] == staff_id), None)
    assert accountant_entry is not None
    assert accountant_entry["role"] == "accountant"
    assert "manage_budget" in accountant_entry.get("permissions", [])

    # Permission gating: accountant lacks add_revenue -> forbidden.
    r = client.post("/api/daily-revenue", headers=staff, json={"date": "2026-09-11", "fiscal_revenue": 10, "pocket_money": 0, "vat_rate_percent": 20})
    assert r.status_code == 403

    # accountant lacks view_off_book_expenses -> GET /expenses forbidden.
    r = client.get("/api/expenses", headers=staff)
    assert r.status_code == 403

    # accountant lacks view_pocket_money -> redacted (0), not blocked.
    r = client.get("/api/daily-revenue/by-date/2026-09-10", headers=staff)
    assert r.status_code == 200 and r.json()["pocket_money"] == 0
    r = client.get("/api/daily-revenue/by-date/2026-09-10", headers=owner)
    assert r.status_code == 200 and r.json()["pocket_money"] == 15

    r = client.get("/api/daily-revenue", headers=staff)
    staff_revenues = r.json()
    assert r.status_code == 200 and all(rv["pocket_money"] == 0 for rv in staff_revenues)
    r = client.get("/api/daily-revenue", headers=owner)
    owner_revenues = r.json()
    assert r.status_code == 200 and any(rv["pocket_money"] == 15 for rv in owner_revenues)

    # "Advanced statistics" is its own permission, not implied by
    # view_off_book_expenses or anything else an accountant gets by
    # default - staff registered with no role at all must be refused.
    plain_staff_email = f"master_plainstaff_{TS}@test.com"
    r = client.post("/api/auth/register", json={"name": "Plain Staff", "email": plain_staff_email, "password": "Passw0rd1"})
    assert r.status_code == 200
    plain_staff = h(r.json()["session_token"])
    r = client.post("/api/invitations", headers=owner, json={"email": plain_staff_email, "role": "staff"})
    assert r.status_code == 200
    plain_code = r.json()["invitation"]["code"]
    r = client.post("/api/invitations/accept", headers=plain_staff, json={"code": plain_code})
    assert r.status_code == 200
    r = client.get("/api/statistics/suppliers", headers=plain_staff)
    assert r.status_code == 403
    r = client.get("/api/items/price-alerts", headers=plain_staff)
    assert r.status_code == 200  # deliberately NOT gated - used by the invoice-detail badge flow

    r = client.get("/api/forecast/expenses", headers=plain_staff)
    assert r.status_code == 403  # plain staff lacks view_statistics
    r = client.get("/api/forecast/revenue", headers=plain_staff)
    assert r.status_code == 403

    r = client.get("/api/invoices", headers=plain_staff)
    assert r.status_code == 403  # staff now defaults to NO permissions at all - manage_invoices must be granted explicitly

    # The incident this regression guards against: a zero-permission staff
    # member could still see Home's real "Общо приходи"/"Общо разходи"
    # cards, because /statistics/summary never checked view_statistics at
    # all - only the four individually-gated sensitive sub-fields were ever
    # redacted. Home always calls this endpoint (unlike Stats, it's never
    # hidden), so it must degrade to nulls rather than 403 - every
    # company-wide aggregate must come back None for a viewer lacking
    # view_statistics, and financial_visibility.statistics must say so.
    r = client.get("/api/statistics/summary", headers=plain_staff)
    assert r.status_code == 200
    plain_summary = r.json()
    assert plain_summary["financial_visibility"]["statistics"] is False
    for field in (
        "total_invoice_amount", "total_invoice_vat", "total_fiscal_revenue",
        "fiscal_vat", "vat_to_pay", "total_payroll_cost", "total_depreciation_expense",
        "total_income", "total_expense", "profit", "invoice_count",
        "total_cash_revenue", "total_card_revenue", "total_unpaid_amount",
        "unpaid_invoice_count", "total_overdue_amount", "overdue_invoice_count",
    ):
        assert plain_summary[field] is None, f"{field} should be redacted for a viewer lacking view_statistics"

    # Stats' own chart-data endpoint, unlike Home's summary, has no reason
    # to ever be reached without view_statistics (the tab itself is hidden
    # for such a viewer) - it 403s outright, same precedent as
    # /statistics/suppliers above.
    r = client.get("/api/statistics/chart-data?period=month", headers=plain_staff)
    assert r.status_code == 403

    r = client.post("/api/items/ai-merge", headers=plain_staff)
    assert r.status_code == 403  # plain staff lacks view_statistics

    r = client.get("/api/recurring-expenses", headers=plain_staff)
    assert r.status_code == 403  # plain staff lacks manage_budget
    r = client.post("/api/recurring-expenses", headers=plain_staff, json={
        "description": "Наем", "amount": 500, "day_of_month": 1,
    })
    assert r.status_code == 403
    r = client.delete("/api/recurring-expenses/nonexistent-id", headers=plain_staff)
    assert r.status_code == 403

    r = client.put("/api/items/price-alert-settings", headers=plain_staff, json={"threshold_percent": 20})
    assert r.status_code == 403  # plain staff lacks view_statistics

    r = client.get("/api/items/merge-mappings", headers=plain_staff)
    assert r.status_code == 403
    r = client.delete("/api/items/merge-mappings/nonexistent", headers=plain_staff)
    assert r.status_code == 403

    # Financial-visibility redaction on /roi/analysis, /roi/trend and
    # /forecast/expenses: view_personal_investments/view_statistics gate the
    # endpoint itself, but pocket_money/off_book_expenses/profit stay
    # independently gated by their own view_* permission, same convention
    # as get_summary - zeroed out of every aggregate, not just blanked.
    r = client.post("/api/personal-expenses", headers=owner, json={
        "amount": 50, "description": "За тест на видимост", "expense_type": "investment", "category": "other",
        "period_month": 9, "period_year": 2026,
    })
    assert r.status_code == 200
    visibility_pe_id = r.json()["id"]

    r = client.put(f"/api/auth/role/{staff_id}", headers=owner, json={
        "role": "accountant",
        "permissions": [
            "view_audit_log", "manage_budget", "export_data", "view_statistics", "manage_invoices",
            "view_profit", "team_collaboration", "view_personal_investments",
        ],
    })
    assert r.status_code == 200

    r = client.get("/api/roi/analysis?month=9&year=2026", headers=owner)
    assert r.status_code == 200
    owner_roi = r.json()
    # The one profit (P1-1): the till's 100 without its VAT (83.33) + pocket money 15.
    assert owner_roi["total_revenue"] == round(100 / 1.2 + 15, 2)
    assert owner_roi["total_business_expense"] == 30  # off-book expense, no invoice left
    assert owner_roi["total_profit"] == round(100 / 1.2 + 15 - 30, 2)

    r = client.get("/api/roi/analysis?month=9&year=2026", headers=staff)
    assert r.status_code == 200
    staff_roi = r.json()
    # No view_pocket_money/view_off_book_expenses: both folded in as zero,
    # not just blanked, so revenue/expense/profit stay internally coherent
    # for exactly what this viewer may see - not the owner's real numbers.
    assert staff_roi["total_revenue"] == round(100 / 1.2, 2)
    assert staff_roi["total_business_expense"] == 0
    assert staff_roi["total_profit"] == round(100 / 1.2, 2)  # has view_profit, so still shown
    assert staff_roi["total_profit"] != owner_roi["total_profit"]

    # months is generously large (not 2) so the Sept 2026 fixture data stays
    # inside the trailing window regardless of which real-world date this
    # suite happens to run on - trend[0] isn't necessarily Sept 2026 once
    # "now" has moved past it, so the entry is found by month/year instead
    # of assumed position.
    r = client.get("/api/roi/trend?months=36", headers=staff)
    assert r.status_code == 200
    sept_entry = next(e for e in r.json()["trend"] if e["month"] == 9 and e["year"] == 2026)
    assert sept_entry["profit"] == round(100 / 1.2, 2)   # the one profit: without the till's VAT

    # Now strip view_profit too - profit/ROI must disappear from every
    # field AND from the ai_insights prose (no leaking the same figures via
    # text once the structured fields are null).
    r = client.put(f"/api/auth/role/{staff_id}", headers=owner, json={
        "role": "accountant",
        "permissions": [
            "view_audit_log", "manage_budget", "export_data", "view_statistics", "manage_invoices",
            "team_collaboration", "view_personal_investments",
        ],
    })
    assert r.status_code == 200

    r = client.get("/api/roi/analysis?month=9&year=2026", headers=staff)
    assert r.status_code == 200
    no_profit_roi = r.json()
    assert no_profit_roi["total_profit"] is None
    assert no_profit_roi["roi_percent"] is None
    assert no_profit_roi["is_profitable"] is None
    assert no_profit_roi["investment_covered"] is None
    assert no_profit_roi["ai_insights"] == ["🔒 Нямате право да виждате печалбата за избрания период"]

    r = client.get("/api/roi/trend?months=36", headers=staff)
    assert r.status_code == 200
    no_profit_sept = next(e for e in r.json()["trend"] if e["month"] == 9 and e["year"] == 2026)
    assert no_profit_sept["profit"] is None
    assert no_profit_sept["roi_percent"] is None

    # The VAT-ledger Excel export holds declared sales only: no pocket
    # money for anyone, the owner included - it goes to the accountant.
    from io import BytesIO
    from openpyxl import load_workbook  # type: ignore[import-untyped]
    for viewer in (owner, staff):
        r = client.get("/api/export/vat-ledger/excel?start_date=2026-09-01&end_date=2026-09-30", headers=viewer)
        assert r.status_code == 200
        ws = load_workbook(BytesIO(r.content))["Дневник продажби"]
        headers = [c.value for c in ws[4]]
        assert headers[-1] == "Общо" and not any("джоб" in str(h).lower() for h in headers)
        assert ws.cell(row=5, column=len(headers)).value == 100  # the till's declared sales only

    # Off-book expense (30) must not leak into the expense-forecast
    # aggregate for a viewer without view_off_book_expenses either.
    september = "start_date=2026-09-01&end_date=2026-09-30"
    r = client.get(f"/api/forecast/expenses?{september}", headers=owner)
    assert r.status_code == 200
    owner_hist = {e["month"]: e["amount"] for e in r.json()["historical"]}
    r = client.get(f"/api/forecast/expenses?{september}", headers=staff)
    assert r.status_code == 200
    staff_hist = {e["month"]: e["amount"] for e in r.json()["historical"]}
    assert owner_hist.get("2026-09", 0) - staff_hist.get("2026-09", 0) == 30

    # Revenue forecast must include pocket_money ("Джобче" - non-fiscal cash
    # revenue) for a viewer who can see it, same as get_summary's
    # total_income - and redact it the same way for one who can't.
    r = client.get(f"/api/forecast/revenue?{september}", headers=owner)
    assert r.status_code == 200
    owner_rev_hist = {e["month"]: e["amount"] for e in r.json()["historical"]}
    # fiscal_revenue (100, without its VAT - Home's income, P1-1) + pocket_money (15)
    assert owner_rev_hist.get("2026-09", 0) == round(100 / 1.2 + 15, 2)
    r = client.get(f"/api/forecast/revenue?{september}", headers=staff)
    assert r.status_code == 200
    staff_rev_hist = {e["month"]: e["amount"] for e in r.json()["historical"]}
    assert staff_rev_hist.get("2026-09", 0) == round(100 / 1.2, 2)  # pocket_money redacted

    r = client.delete(f"/api/personal-expenses/{visibility_pe_id}", headers=owner)
    assert r.status_code == 200

    # No separate "view invoices" permission exists - unticking
    # manage_invoices for a member must revoke read access too, not just
    # the write endpoints that already required it.
    r = client.put(f"/api/auth/role/{staff_id}", headers=owner, json={
        "role": "accountant",
        "permissions": [
            "view_audit_log", "manage_budget", "export_data", "view_statistics",
            "team_collaboration", "view_personal_investments",
        ],  # manage_invoices deliberately left out
    })
    assert r.status_code == 200
    r = client.get("/api/invoices", headers=staff)
    assert r.status_code == 403
    r = client.get("/api/invoices/nonexistent-id", headers=staff)
    assert r.status_code == 403

    # OCR scanning only ever feeds a draft into POST /invoices, so it's
    # gated the same way - no burning the company's shared scan credits on
    # a result this viewer could never save.
    r = client.post("/api/ocr/scan", headers=staff, json={"image_base64": "x"})
    assert r.status_code == 403

    # Owner removes the accountant - permissions must reset, not stay elevated.
    r = client.delete(f"/api/auth/users/{staff_id}", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/auth/me", headers=staff)
    me = r.json()
    assert r.status_code == 200 and me.get("role") in ("owner", "staff")


def test_backup_restore(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/backup/status", headers=owner)
    assert r.status_code == 200

    r = client.post("/api/backup/create", headers=owner)
    assert r.status_code == 200 and "invoices" in r.json()["collections"]
    backup_payload = r.json()

    r = client.get("/api/backup/list", headers=owner)
    assert r.status_code == 200

    r = client.post("/api/backup/restore", headers=owner, json=backup_payload)
    assert r.status_code == 200
    # Everything in it is already here: a restore adds nothing twice.
    assert r.json()["restored"]["total"] == 0


def test_exports(client):
    owner = h(STATE["owner_token"])
    r = client.get("/api/export/invoices/excel", headers=owner)
    assert r.status_code == 200 and "spreadsheet" in r.headers.get("content-type", "")

    r = client.get("/api/export/invoices/pdf", headers=owner)
    assert r.status_code == 200 and "pdf" in r.headers.get("content-type", "")

    r = client.get("/api/export/statistics/pdf", headers=owner)
    assert r.status_code == 200

    r = client.get("/api/export/vat-ledger/excel", headers=owner)
    assert r.status_code == 200

    # Exactly one of start_date/end_date, found by mypy while typing this
    # endpoint's Optional params: used to crash with a 500 (None + str)
    # instead of a clean validation error.
    r = client.get("/api/export/vat-ledger/excel?start_date=2026-09-01", headers=owner)
    assert r.status_code == 400
    r = client.get("/api/export/vat-ledger/excel?end_date=2026-09-30", headers=owner)
    assert r.status_code == 400


def test_ocr_size_gate(client):
    """Regression check: no AI key locally, so this only confirms an
    oversized image is rejected cleanly instead of crashing."""
    owner = h(STATE["owner_token"])
    huge_b64 = "A" * 15_000_000
    r = client.post("/api/ocr/scan", headers=owner, json={"image_base64": huge_b64})
    assert r.status_code in (413, 503)


def test_feedback_box(client):
    owner = h(STATE["owner_token"])
    r = client.post("/api/feedback", headers=owner, json={"message": "Много добро приложение, но искам PDF за дневника.", "is_anonymous": False})
    assert r.status_code == 200

    r = client.post("/api/feedback", headers=owner, json={"message": "Анонимен коментар за тест.", "is_anonymous": True})
    assert r.status_code == 200

    r = client.post("/api/feedback", headers=owner, json={"message": "a", "is_anonymous": False})
    assert r.status_code == 422

    r = client.get("/api/feedback", headers=owner)
    assert r.status_code == 403  # non-admin owner blocked from the feedback inbox


def test_scan_credits(client):
    """Fakturaplus's whole monetization surface - see ScanCreditService's
    module docstring. Uses its own fresh owner/company so the balance
    assertions below aren't order-dependent on what other tests in this
    module may or may not have scanned.

    The owner is created directly against the DB (same shortcut
    test_cross_tenant_isolation and test_csrf_protection use), not via the
    rate-limited POST /auth/register - this test still goes through
    register() once below for the staff invite/accept flow, which is the
    one part of this test actually worth exercising as real HTTP calls;
    the owner's own identity isn't."""
    import asyncio
    import uuid
    from datetime import timedelta, timezone
    import server

    owner_email = f"master_credits_owner_{TS}@test.com"
    owner_id = f"user_{uuid.uuid4().hex[:12]}"
    owner_token = uuid.uuid4().hex

    async def _make_owner():
        company = server.Company(name="Credits Owner Co", eik=f"TEST{uuid.uuid4().hex[:9].upper()}")
        await server.db.companies.insert_one(company.model_dump())
        await server.db.users.insert_one({
            "user_id": owner_id, "email": owner_email, "name": "Credits Owner",
            "role": "owner", "company_id": company.id, "permissions": list(server.ROLE_PERMISSIONS["owner"]),
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server.datetime.now(timezone.utc),
        })
        await server.db.user_sessions.insert_one({
            "user_id": owner_id, "session_token": owner_token,
            "expires_at": server.datetime.now(timezone.utc) + timedelta(days=7),
            "created_at": server.datetime.now(timezone.utc),
        })

    asyncio.run(_make_owner())
    owner = h(owner_token)

    # Fresh company starts with the full free monthly quota and nothing purchased.
    r = client.get("/api/scan-credits", headers=owner)
    assert r.status_code == 200, r.text
    balance = r.json()
    assert balance["free_remaining"] == 10
    assert balance["free_quota"] == 10
    assert balance["purchased_balance"] == 0
    assert balance["total_remaining"] == 10
    assert balance["auto_reload_enabled"] is False

    # Fixed catalogue, matches the pricing conversation this was built from.
    r = client.get("/api/scan-credits/packages", headers=owner)
    assert r.status_code == 200
    packages = {p["id"]: p for p in r.json()}
    assert packages["small"]["total_scans"] == 10 and packages["small"]["price_eur"] == 2.50
    assert packages["medium"]["total_scans"] == 50 and packages["medium"]["price_eur"] == 11.00
    assert packages["large"]["total_scans"] == 150 and packages["large"]["price_eur"] == 30.00
    assert packages["business"]["total_scans"] == 400 and packages["business"]["price_eur"] == 72.00

    # No Stripe keys configured in the test environment -> a clear 503
    # instead of a crash, same disabled-until-configured pattern as the AI
    # features. Never a silent "pretend it worked".
    r = client.post("/api/scan-credits/purchase/package", headers=owner, json={"package_id": "small"})
    assert r.status_code == 503

    r = client.post("/api/scan-credits/auto-reload", headers=owner, json={"enabled": True, "package_id": "small"})
    assert r.status_code == 503

    r = client.post("/api/webhooks/stripe", json={})
    assert r.status_code == 503

    # manage_billing is owner-only, never configurable onto staff - see
    # ROLE_PERMISSIONS/ROLE_CONFIGURABLE_PERMISSIONS.
    staff_email = f"master_credits_staff_{TS}@test.com"
    r = client.post("/api/auth/register", json={"name": "Credits Staff", "email": staff_email, "password": "Passw0rd1"})
    assert r.status_code == 200
    staff = h(r.json()["session_token"])
    staff_id = r.json()["user"]["user_id"]
    r = client.post("/api/invitations", headers=owner, json={"email": staff_email, "role": "staff"})
    assert r.status_code == 200
    code = r.json()["invitation"]["code"]
    r = client.post("/api/invitations/accept", headers=staff, json={"code": code})
    assert r.status_code == 200

    r = client.post("/api/scan-credits/purchase/package", headers=staff, json={"package_id": "small"})
    assert r.status_code == 403
    r = client.post("/api/scan-credits/auto-reload", headers=staff, json={"enabled": False})
    assert r.status_code == 403

    # Viewing the balance/history/packages used to be open to any
    # teammate regardless of permission ("shared company-wide") - plain
    # staff (no permissions at all, the default now - see
    # ROLE_PERMISSIONS["staff"]) could open the full scan-credits screen,
    # including real transaction history, with no operational reason to
    # ever touch it. Now gated behind manage_invoices, same permission
    # already required to spend a scan credit in the first place (and the
    # same one gating the Scan/Invoices tabs this screen's menu entry sits
    # behind).
    r = client.get("/api/scan-credits", headers=staff)
    assert r.status_code == 403
    r = client.get("/api/scan-credits/forecast", headers=staff)
    assert r.status_code == 403
    r = client.get("/api/scan-credits/packages", headers=staff)
    assert r.status_code == 403
    r = client.get("/api/scan-credits/history", headers=staff)
    assert r.status_code == 403

    r = client.put(f"/api/auth/role/{staff_id}", headers=owner, json={
        "role": "staff", "permissions": ["manage_invoices"],
    })
    assert r.status_code == 200
    r = client.get("/api/scan-credits", headers=staff)
    assert r.status_code == 200
    r = client.get("/api/scan-credits/packages", headers=staff)
    assert r.status_code == 200
    r = client.get("/api/scan-credits/history", headers=staff)
    assert r.status_code == 200

    # Custom-quantity validation at the API boundary.
    r = client.post("/api/scan-credits/purchase/custom", headers=owner, json={"quantity": 0})
    assert r.status_code == 422
    r = client.post("/api/scan-credits/purchase/custom", headers=owner, json={"quantity": 1001})
    assert r.status_code == 422

    # --- Direct service-level tests: the part that actually protects money ---
    svc = server.scan_credit_service
    company_id = balance_company_id = None
    # Pull this fresh user's company_id the same way the endpoints do.
    me = client.get("/api/auth/me", headers=owner).json()
    company_id = me["company_id"]

    async def _run():
        # Stepped custom pricing matches the package brackets, and never
        # costs less than the biggest package the amount holds.
        price = server.scan_credit_service_module.custom_price_eur
        assert price(10) == 2.50
        assert price(11) == 2.50  # 11 x 0.22 would be 2.42, under the 10-credit package
        assert price(50) == round(50 * (11.00 / 50), 2)
        assert price(51) == 11.00  # 51 x 0.20 would be 10.20, under the 50-credit package
        assert price(1000) == round(1000 * (72.00 / 400), 2)

        # Spend down the free quota one at a time; the 11th spend with
        # nothing purchased must fail closed, never go negative.
        for _ in range(10):
            spent = await svc.spend_scan(company_id, owner_id, "Credits Owner")
            assert spent is True
        assert await svc.has_scans_remaining(company_id, owner_id) is False
        spent = await svc.spend_scan(company_id, owner_id, "Credits Owner")
        assert spent is False
        summary = await svc.get_balance_summary(company_id, owner_id)
        assert summary["free_remaining"] == 0 and summary["purchased_balance"] == 0

        # Credits only ever arrive via credit_purchase (the webhook path) -
        # never from spend_scan or any client-facing endpoint directly.
        await svc.credit_purchase(company_id, owner_id, "Credits Owner", scans=50, description="Пакет „Среден“", price_eur=11.0, payment_reference="pi_test_1")
        summary = await svc.get_balance_summary(company_id, owner_id)
        assert summary["purchased_balance"] == 50 and summary["total_remaining"] == 50

        # Free is exhausted, so the next spend must draw from purchased.
        spent = await svc.spend_scan(company_id, owner_id, "Credits Owner")
        assert spent is True
        summary = await svc.get_balance_summary(company_id, owner_id)
        assert summary["purchased_balance"] == 49

        # Webhook idempotency: the same Stripe event id is only ever
        # processed once, no matter how many times it's redelivered.
        assert await svc.mark_webhook_event_processed("evt_test_1") is True
        assert await svc.mark_webhook_event_processed("evt_test_1") is False
        assert await svc.mark_webhook_event_processed("evt_test_2") is True

        # History reflects both the spends and the purchase, newest first.
        history = await svc.get_history(company_id, owner_id)
        assert history[0]["type"] == "scan_used"
        assert any(tx["type"] == "purchase" and tx["delta"] == 50 for tx in history)

    asyncio.run(_run())

    r = client.get("/api/scan-credits/history", headers=owner)
    assert r.status_code == 200 and len(r.json()) >= 2

    r = client.get("/api/scan-credits/history/export", headers=owner)
    assert r.status_code == 200 and "spreadsheet" in r.headers.get("content-type", "")


def test_cross_tenant_isolation(client):
    """Second, independent audit pass: IDOR / company-scoping, not
    roles/permissions. Two completely separate, freshly-created companies -
    company Y's owner must never be able to read, modify, or delete
    company X's records by guessing/reusing an id, nor act on company X's
    user account, even though every call here is a legitimately
    authenticated request with a real session.

    Tenants are created directly against the DB (not via the rate-limited
    POST /auth/register, which the rest of this module's tests already
    use up to its 5/minute cap) - same shortcut test_scan_credits already
    uses for its own setup."""
    import asyncio
    import uuid
    from datetime import timedelta, timezone
    import server

    async def _make_tenant(label: str) -> tuple:
        company = server.Company(name=f"{label} Co", eik=f"TEST{uuid.uuid4().hex[:9].upper()}")
        await server.db.companies.insert_one(company.model_dump())
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        await server.db.users.insert_one({
            "user_id": user_id,
            "email": f"{label.lower()}_{TS}@test.com",
            "name": f"{label} Owner",
            "picture": None,
            "role": "owner",
            "permissions": server.resolve_permissions("owner", None),
            "company_id": company.id,
            "password_hash": None,
            "auth_provider": "email",
            "created_at": datetime.now(timezone.utc),
        })
        token = uuid.uuid4().hex
        await server.db.user_sessions.insert_one({
            "user_id": user_id,
            "session_token": token,
            "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
            "created_at": datetime.now(timezone.utc),
        })
        return user_id, token

    x_user_id, x_token = asyncio.run(_make_tenant("TenantX"))
    _, y_token = asyncio.run(_make_tenant("TenantY"))
    x = h(x_token)
    y = h(y_token)

    # Company X creates one record in each collection that has a
    # by-id GET/PUT/DELETE endpoint.
    r = client.post("/api/invoices", headers=x, json={
        "supplier": "X Supplier", "invoice_number": "X-1",
        "amount_without_vat": 100, "vat_amount": 20, "total_amount": 120, "date": "2026-09-01",
    })
    assert r.status_code == 200
    x_invoice_id = r.json()["id"]

    r = client.post("/api/daily-revenue", headers=x, json={"date": "2026-09-05", "fiscal_revenue": 50, "pocket_money": 5, "vat_rate_percent": 20})
    assert r.status_code == 200

    r = client.post("/api/expenses", headers=x, json={"description": "X разход", "amount": 10, "date": "2026-09-05"})
    assert r.status_code == 200
    x_expense_id = r.json()["id"]

    r = client.post("/api/employees", headers=x, json={
        "name": "X Служител", "position": "Продавач", "base_salary": 900, "agreement_type": "gross",
    })
    assert r.status_code == 200
    x_employee_id = r.json()["id"]

    r = client.post("/api/assets", headers=x, json={
        "name": "X Актив", "category": "cat_iv", "acquisition_date": "2026-01-15",
        "in_service_date": "2026-01-15", "acquisition_value": 1000,
    })
    assert r.status_code == 200
    x_asset_id = r.json()["id"]

    r = client.post("/api/calendar/events", headers=x, json={
        "title": "X Event", "event_date": "2026-09-10", "visibility": "shared",
    })
    assert r.status_code == 200
    x_event_id = r.json()["id"]

    # Company Y must not see company X's record in its own list endpoints.
    r = client.get("/api/invoices", headers=y)
    assert r.status_code == 200 and all(inv["id"] != x_invoice_id for inv in r.json())
    r = client.get("/api/employees", headers=y)
    assert r.status_code == 200 and all(e["id"] != x_employee_id for e in r.json())
    r = client.get("/api/assets", headers=y)
    assert r.status_code == 200 and all(a["id"] != x_asset_id for a in r.json())

    # Company Y must get a plain 404 (not the record, not a 403 that would
    # at least confirm existence) when addressing company X's id directly.
    r = client.get(f"/api/invoices/{x_invoice_id}", headers=y)
    assert r.status_code == 404
    r = client.put(f"/api/invoices/{x_invoice_id}", headers=y, json={"total_amount": 1})
    assert r.status_code == 404
    r = client.delete(f"/api/invoices/{x_invoice_id}", headers=y)
    assert r.status_code == 404

    r = client.delete(f"/api/expenses/{x_expense_id}", headers=y)
    assert r.status_code == 404

    r = client.put(f"/api/employees/{x_employee_id}", headers=y, json={"base_salary": 1})
    assert r.status_code == 404
    r = client.delete(f"/api/employees/{x_employee_id}", headers=y)
    assert r.status_code == 404

    r = client.put(f"/api/assets/{x_asset_id}", headers=y, json={"name": "hijacked"})
    assert r.status_code == 404
    r = client.delete(f"/api/assets/{x_asset_id}", headers=y)
    assert r.status_code == 404

    r = client.put(f"/api/calendar/events/{x_event_id}", headers=y, json={"title": "hijacked"})
    assert r.status_code == 404
    r = client.delete(f"/api/calendar/events/{x_event_id}", headers=y)
    assert r.status_code == 404

    # Company Y's owner must not be able to touch company X's user account
    # either - changing their role or kicking them out of THEIR company.
    r = client.put(f"/api/auth/role/{x_user_id}", headers=y, json={"role": "staff"})
    assert r.status_code == 403
    r = client.delete(f"/api/auth/users/{x_user_id}", headers=y)
    assert r.status_code == 403

    # And confirm the two companies' financial pictures never mix.
    r = client.get("/api/statistics/summary?start_date=2026-09-01&end_date=2026-09-30", headers=y)
    assert r.status_code == 200 and r.json()["total_fiscal_revenue"] == 0

    r = client.get("/api/statistics/summary?start_date=2026-09-01&end_date=2026-09-30", headers=x)
    assert r.status_code == 200 and r.json()["total_fiscal_revenue"] == 50


def test_set_session_cookies_shape():
    """Pure unit check of the cookie-setting helper itself, independent of
    any endpoint or rate limit: session_token stays httponly (never
    readable by page JS), csrf_token is deliberately NOT httponly (the
    frontend must be able to read and echo it back), and both carry
    secure + samesite=none, required for the cross-origin frontend/
    backend split this app runs under."""
    from fastapi import Response
    import server

    resp = Response()
    csrf_value = server.set_session_cookies(resp, "fake-session-token")
    set_cookie_headers = [v.decode() for k, v in resp.headers.raw if k == b"set-cookie"]
    assert len(set_cookie_headers) == 2

    session_header = next(h for h in set_cookie_headers if h.startswith("session_token="))
    csrf_header = next(h for h in set_cookie_headers if h.startswith(f"{server.CSRF_COOKIE_NAME}="))
    assert "httponly" in session_header.lower()
    assert "httponly" not in csrf_header.lower()
    assert "secure" in session_header.lower() and "secure" in csrf_header.lower()
    assert "samesite=none" in session_header.lower() and "samesite=none" in csrf_header.lower()
    assert csrf_value in csrf_header


def test_csrf_protection(client):
    """A request authenticated purely by a session cookie, with no
    Authorization header - exactly what a forged cross-site request looks
    like - must carry a matching X-CSRF-Token header or be rejected.
    Every other test in this module authenticates via the Authorization
    header instead (see `h()`), which the middleware always lets through
    untouched; this is the one test exercising the cookie-only path the
    double-submit check actually exists to cover.

    The session here is created directly against the DB, like
    test_cross_tenant_isolation's tenants, rather than through the
    rate-limited POST /auth/register this module's other tests have
    already used up to its 5/minute cap - and the cookies are passed
    explicitly per request rather than relying on the TestClient cookie
    jar, which (correctly, like a real browser) won't store a Secure
    cookie over the plain-http test transport anyway."""
    import uuid
    import server
    from datetime import timedelta, timezone

    user_id = f"csrf_user_{uuid.uuid4().hex[:12]}"
    session_token = uuid.uuid4().hex
    csrf_token = uuid.uuid4().hex

    async def _setup():
        company = server.Company(name="CSRF Test Co", eik=f"TEST{uuid.uuid4().hex[:9].upper()}")
        await server.db.companies.insert_one(company.model_dump())
        await server.db.users.insert_one({
            "user_id": user_id, "email": f"{user_id}@test.com", "name": "CSRF Tester",
            "role": "owner", "company_id": company.id, "permissions": list(server.ROLE_PERMISSIONS["owner"]),
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server.datetime.now(timezone.utc),
        })
        await server.db.user_sessions.insert_one({
            "user_id": user_id, "session_token": session_token,
            "expires_at": server.datetime.now(timezone.utc) + timedelta(days=7),
            "created_at": server.datetime.now(timezone.utc),
        })

    import asyncio
    asyncio.run(_setup())

    cookies_only = {"session_token": session_token}
    cookies_and_csrf = {"session_token": session_token, "csrf_token": csrf_token}

    # Cookie-only (no Authorization, no CSRF header) - must be rejected.
    r = client.post(
        "/api/calendar/events", json={"title": "x", "event_date": "2026-01-01"},
        cookies=cookies_only,
    )
    assert r.status_code == 403

    # Cookie-only, but with the matching X-CSRF-Token header - must succeed.
    r = client.post(
        "/api/calendar/events", json={"title": "x", "event_date": "2026-01-01"},
        cookies=cookies_and_csrf, headers={"X-CSRF-Token": csrf_token},
    )
    assert r.status_code == 200, r.text

    # Cookie-only, with a non-matching CSRF header - must still be rejected.
    r = client.post(
        "/api/calendar/events", json={"title": "y", "event_date": "2026-01-02"},
        cookies=cookies_and_csrf, headers={"X-CSRF-Token": "not-the-right-value"},
    )
    assert r.status_code == 403

    # GET is a safe method - never gated, cookie-only or not.
    r = client.get("/api/calendar/events", cookies=cookies_only)
    assert r.status_code == 200

    # The Authorization-header path (every other test in this file) is
    # never gated by this check, even without any CSRF header or cookie.
    r = client.post(
        "/api/calendar/events", headers=h(STATE["owner_token"]),
        json={"title": "z", "event_date": "2026-01-03"},
    )
    assert r.status_code == 200, r.text


def test_ask_my_numbers(client):
    """Module 4 Finding #3: the plain-language 'ask your own numbers' chat
    surface. AI_FEATURES_ENABLED is forced False for the whole test session
    (see conftest), so a well-formed request can never reach a real
    Anthropic call here - the point of this test is that the digest
    computation (the actual company-scoped, permission-redacted logic this
    endpoint adds) runs cleanly before that gate, and that validation/
    permission checks happen in the right order ahead of it."""
    owner = h(STATE["owner_token"])

    # Empty/missing question - rejected before anything else.
    r = client.post("/api/ai/ask-my-numbers", headers=owner, json={"question": "   "})
    assert r.status_code == 400

    r = client.post("/api/ai/ask-my-numbers", headers=owner, json={"question": "x" * 501})
    assert r.status_code == 400

    # Well-formed question from a permitted user reaches the AI-disabled
    # gate (503), proving the digest built without error along the way.
    r = client.post("/api/ai/ask-my-numbers", headers=owner, json={"question": "Какви са най-големите ми разходи?"})
    assert r.status_code == 503, r.text

    # A staff member without view_statistics must be refused before the
    # digest is even built - same direct-DB staff shortcut as
    # test_customers_and_receivables, with a non-empty permissions list
    # that simply excludes view_statistics (an empty list would be
    # silently backfilled to the role's default set by sanitize_user).
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    no_stats_staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    no_stats_staff_token = uuid_module.uuid4().hex

    async def _make_no_stats_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": no_stats_staff_id, "email": f"{no_stats_staff_id}@test.com", "name": "No Stats Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": ["add_revenue"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": no_stats_staff_id, "session_token": no_stats_staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_no_stats_staff())
    r = client.post(
        "/api/ai/ask-my-numbers", headers=h(no_stats_staff_token), json={"question": "Как съм този месец?"}
    )
    assert r.status_code == 403

    # history is new (conversation continuity fix - a follow-up question
    # used to be sent with zero context from earlier turns in the same
    # chat). A well-formed history must not change anything about the
    # validation/permission order above - still reaches the same
    # AI-disabled 503 gate - and a malformed entry must be a clean 422,
    # not a 500, same as any other bad request body.
    r = client.post("/api/ai/ask-my-numbers", headers=owner, json={
        "question": "Ами миналата седмица?",
        "history": [
            {"role": "user", "text": "Какви са най-големите ми разходи?"},
            {"role": "assistant", "text": "Най-големият ти разход е..."},
        ],
    })
    assert r.status_code == 503, r.text

    r = client.post("/api/ai/ask-my-numbers", headers=owner, json={
        "question": "x",
        "history": [{"role": "not_a_real_role", "text": "y"}],
    })
    assert r.status_code == 422


def test_business_digest_receivables():
    """_business_digest_receivables (ask-my-numbers' digest) duplicates
    GET /receivables/summary's exact aggregation (see
    test_customers_and_receivables) in a separate code path, since
    ai_insights.py can't import a router-level function from
    receivables.py without a circular import - a direct unit test here
    catches the two drifting apart without needing a live AI call."""
    import asyncio
    import uuid as uuid_module
    import server as server_module

    async def _run():
        company_id = f"company_{uuid_module.uuid4().hex[:12]}"
        scope = {"company_id": company_id}
        await server_module.db.receivables.insert_many([
            {"id": "r1", "company_id": company_id, "user_id": "u1", "customer_name": "A", "amount": 150, "due_date": "2020-01-01", "is_paid": False},
            {"id": "r2", "company_id": company_id, "user_id": "u1", "customer_name": "B", "amount": 80, "due_date": "2099-01-01", "is_paid": False},
            {"id": "r3", "company_id": company_id, "user_id": "u1", "customer_name": "C", "amount": 999, "due_date": "2020-01-01", "is_paid": True},
        ])
        return await server_module._business_digest_receivables(scope)

    result = asyncio.run(_run())
    assert result["total_owed"] == 230
    assert result["unpaid_count"] == 2
    assert result["total_overdue"] == 150


def test_business_chat_digest_permission_matrix():
    """The comprehensive ask-my-numbers digest (build_business_chat_digest)
    must gate roi/assets/payroll/budget/receivables to None for a viewer
    missing the matching permission - exactly like the single-purpose
    endpoint each one duplicates - while vat_due_this_month, forecast,
    scan_credits, price_alerts_unread_count and reorder_nudges stay
    present for everyone, since none of those carries sensitive financial
    data. Calls build_business_chat_digest directly (asyncio.run) with two
    plain in-memory User objects rather than over HTTP, since AI_FEATURES_
    ENABLED is off in tests and the 503 gate would otherwise prevent the
    digest from ever being built (see ask_my_numbers's own 503 test)."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timezone as tz
    from routers.ai_insights import build_business_chat_digest

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    full_user_id = f"user_{uuid_module.uuid4().hex[:12]}"
    restricted_user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    full_permissions = [
        "view_statistics", "add_revenue", "manage_budget", "view_personal_investments",
        "view_pocket_money", "view_off_book_expenses", "view_profit", "view_personal_wallet",
        # The payroll is for whoever keeps it (since payroll split off the budget).
        "manage_payroll",
    ]
    restricted_permissions = ["view_statistics"]  # none of the gated extras

    async def _setup_and_run():
        for uid, perms in ((full_user_id, full_permissions), (restricted_user_id, restricted_permissions)):
            await server_module.db.users.insert_one({
                "user_id": uid, "email": f"{uid}@test.com", "name": "Digest Test User",
                "role": "staff", "company_id": company_id, "permissions": perms,
                "auth_provider": "email", "has_password": True,
                "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
                "created_at": server_module.datetime.now(tz.utc),
            })
        full_user = server_module.User(
            user_id=full_user_id, email=f"{full_user_id}@test.com", name="Full",
            role="staff", company_id=company_id, permissions=full_permissions,
        )
        restricted_user = server_module.User(
            user_id=restricted_user_id, email=f"{restricted_user_id}@test.com", name="Restricted",
            role="staff", company_id=company_id, permissions=restricted_permissions,
        )
        full_digest = await build_business_chat_digest(full_user)
        restricted_digest = await build_business_chat_digest(restricted_user)
        return full_digest, restricted_digest

    full_digest, restricted_digest = asyncio.run(_setup_and_run())

    # Gated fields: present for the full-permission viewer...
    assert full_digest["roi"] is not None
    assert full_digest["assets"] is not None
    assert full_digest["payroll"] is not None
    assert full_digest["receivables"] is not None
    assert full_digest["schedule"] is not None
    assert full_digest["personal_wallet"] is not None

    # ...and None for the restricted viewer, never a 403/omission for the
    # whole digest (most of it is still valid for them).
    assert restricted_digest["roi"] is None
    assert restricted_digest["assets"] is None
    assert restricted_digest["payroll"] is None
    assert restricted_digest["receivables"] is None
    assert restricted_digest["budget"] is None
    assert restricted_digest["schedule"] is None
    assert restricted_digest["personal_wallet"] is None

    # Role-invariant fields stay present regardless of permission set.
    for digest in (full_digest, restricted_digest):
        assert "vat_due_this_month" in digest
        assert digest["forecast"] is not None
        assert "scan_credits" in digest and digest["scan_credits"] is not None
        assert "price_alerts_unread_count" in digest
        assert "reorder_nudges" in digest
        assert "item_purchases" in digest
        assert isinstance(digest["item_purchases"], list)


def test_item_purchases_in_chat_digest():
    """The reported bug: asking ask-my-numbers "what quantities of pitas
    did I order last month" got told the data simply doesn't exist, even
    though item_price_history (via the already-built /statistics/items/
    merged endpoint) had it the whole time - build_business_chat_digest
    never surfaced a per-item quantity breakdown at all, only overdue-only
    reorder nudges. item_purchases must: (1) carry NO date restriction - a
    purchase from many months ago still counts, unlike the digest's
    this_month/last_month period fields - and (2) still merge an
    OCR-variant name into the same canonical item via item_merge_mappings,
    exactly like /statistics/items/merged itself does."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timezone as tz
    from routers.ai_insights import build_business_chat_digest

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    now = server_module.datetime.now(tz.utc)
    long_ago = now - server_module.timedelta(days=200)  # well outside this/last calendar month

    async def _run():
        await server_module.db.users.insert_one({
            "user_id": user_id, "email": f"{user_id}@test.com", "name": "Item Purchases Test User",
            "role": "staff", "company_id": company_id, "permissions": ["view_statistics"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": now,
        })
        # Same item, bought now AND 200 days ago - item_purchases must sum
        # both (30 total, 2 purchases), proving it is unrestricted by date,
        # unlike this_month/last_month elsewhere in the digest.
        await server_module.db.item_price_history.insert_many([
            {
                "company_id": company_id, "supplier": "Хлебозавод", "item_name": "мляко",
                "unit_price": 1, "quantity": 10, "unit": "л",
                "invoice_id": "x1", "invoice_number": "INV1", "invoice_date": now,
            },
            {
                "company_id": company_id, "supplier": "Хлебозавод", "item_name": "мляко",
                "unit_price": 1, "quantity": 20, "unit": "л",
                "invoice_id": "x2", "invoice_number": "INV2", "invoice_date": long_ago,
            },
        ])
        # A different item, under an OCR-variant name, also spanning old
        # and recent purchases - must still merge into one canonical entry
        # via item_merge_mappings.
        await server_module.db.item_price_history.insert_many([
            {
                "company_id": company_id, "supplier": "Хлебозавод", "item_name": "хляб",
                "unit_price": 1, "quantity": 8, "unit": "бр",
                "invoice_id": "x3", "invoice_number": "INV3", "invoice_date": long_ago,
            },
            {
                "company_id": company_id, "supplier": "Хлебозавод", "item_name": "hlyab",
                "unit_price": 1, "quantity": 4, "unit": "бр",
                "invoice_id": "x4", "invoice_number": "INV4", "invoice_date": now,
            },
        ])
        await server_module.db.item_merge_mappings.insert_one({
            "company_id": company_id, "canonical_name": "хляб",
            "display_name": "Хляб", "variants": ["hlyab"],
        })

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Item Purchases",
            role="staff", company_id=company_id, permissions=["view_statistics"],
        )
        return await build_business_chat_digest(user)

    digest = asyncio.run(_run())
    items = {it["name"]: it for it in digest["item_purchases"]}

    assert "мляко" in items
    assert items["мляко"]["quantity"] == 30
    assert items["мляко"]["purchases_count"] == 2
    assert items["мляко"]["unit"] == "л"

    assert "Хляб" in items
    assert items["Хляб"]["quantity"] == 12
    assert items["Хляб"]["purchases_count"] == 2

    # Ranked by money spent (a quantity ranking adds litres to pieces)
    assert items["мляко"]["total_spent"] == 30
    assert items["Хляб"]["total_spent"] == 12
    assert [it["name"] for it in digest["item_purchases"]] == ["мляко", "Хляб"]


def test_proactive_signals(client):
    """Module 11 Finding #1: one ranked signal list over every other
    signal this audit built. Never an all-or-nothing 403 - each signal is
    permission-gated individually inside get_proactive_signals - and
    whatever it does return must be sorted most-urgent first."""
    owner = h(STATE["owner_token"])
    r = client.get("/api/proactive/signals", headers=owner)
    assert r.status_code == 200, r.text
    signals = r.json()["signals"]
    priorities = [s["priority"] for s in signals]
    assert priorities == sorted(priorities, reverse=True)
    for s in signals:
        assert set(s.keys()) >= {"key", "severity", "priority", "title", "detail", "route"}

    # A staff member with no revenue/budget/stats-adjacent permission at
    # all still gets 200 (never all-or-nothing) - just a narrower list,
    # since unpaid-invoices (the one signal with no extra permission gate)
    # can still apply regardless.
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    bare_staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    bare_staff_token = uuid_module.uuid4().hex

    async def _make_bare_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": bare_staff_id, "email": f"{bare_staff_id}@test.com", "name": "Bare Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": ["view_personal_wallet"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": bare_staff_id, "session_token": bare_staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_bare_staff())
    r = client.get("/api/proactive/signals", headers=h(bare_staff_token))
    assert r.status_code == 200, r.text
    bare_signal_keys = {s["key"] for s in r.json()["signals"]}
    assert not bare_signal_keys & {"budget", "receivables", "price_alerts", "reorder", "forecast_revenue", "forecast_expense", "scan_credits"}
    # manage_budget-gated signals (added for Work Schedule/leave) stay out
    # of a bare staff member's list too.
    assert not bare_signal_keys & {"schedule_unpaid", "team_on_leave"}


def test_proactive_signals_schedule_and_leave(client):
    """Work Schedule and leave were built after the Proactive Second Brain
    engine and were invisible to it - a mounting pile of unpaid schedule
    hours, or someone on leave today, never showed up anywhere a manager
    would look. Confirms both new signals actually fire, and that marking
    the schedule paid makes schedule_unpaid disappear again."""
    owner = h(STATE["owner_token"])

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex

    async def _make_signal_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Signal Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_signal_staff())

    r = client.get("/api/proactive/signals", headers=owner)
    baseline_keys = {s["key"] for s in r.json()["signals"]}
    assert "schedule_unpaid" not in baseline_keys
    assert "team_on_leave" not in baseline_keys

    # A shift THIS real month (the signal always looks at "now", unlike
    # most other schedule tests which use a fixed future month) with
    # nothing yet marked paid.
    # The business's own day and month, as the signals judge them.
    today = server_module.now_local()
    month_date = today.strftime("%Y-%m-%d")
    # The shift is on another day of the month than the leave below: a
    # day of the person's leave is never paid by the schedule.
    shift_date = today.replace(day=2 if today.day == 1 else 1).strftime("%Y-%m-%d")
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": shift_date, "start_time": "09:00", "end_time": "17:00", "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text

    employee_id = person_of(client, owner, staff_id, base_salary=1200)["id"]
    r = client.post("/api/employees/leave", headers=owner, json={
        "employee_id": employee_id, "leave_type": "sick", "start_date": month_date, "end_date": month_date,
    })
    assert r.status_code == 200, r.text

    r = client.get("/api/proactive/signals", headers=owner)
    assert r.status_code == 200, r.text
    signals_by_key = {s["key"]: s for s in r.json()["signals"]}
    assert "schedule_unpaid" in signals_by_key
    assert "80" in signals_by_key["schedule_unpaid"]["detail"] or "80.00" in signals_by_key["schedule_unpaid"]["detail"]
    assert "team_on_leave" in signals_by_key
    assert "Signal Staff" in signals_by_key["team_on_leave"]["detail"]

    # Not visible to the scheduled staff member themselves - these are
    # manage_budget-gated, same as every other manager-facing signal.
    r = client.get("/api/proactive/signals", headers=h(staff_token))
    staff_keys = {s["key"] for s in r.json()["signals"]}
    assert not staff_keys & {"schedule_unpaid", "team_on_leave"}

    month_start = today.replace(day=1).strftime("%Y-%m-%d")
    next_month = (today.replace(day=28) + timedelta(days=7)).replace(day=1)
    month_end = (next_month - timedelta(days=1)).strftime("%Y-%m-%d")
    r = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": staff_id, "period_start": month_start, "period_end": month_end,
    })
    assert r.status_code == 200, r.text

    r = client.get("/api/proactive/signals", headers=owner)
    assert "schedule_unpaid" not in {s["key"] for s in r.json()["signals"]}


def test_reorder_nudges_weighted_by_business_impact():
    """Regression for the "defaults to whichever item has the largest raw
    day gap" bug: a cheap, barely-tracked item purchased every 10 days and
    now 40 days overdue used to always outrank an expensive item on the
    same 10-day cadence that's merely 20 days overdue, even though the
    second is both more overdue RELATIVE to its own cadence (2x vs 4x
    matters less in isolation - see below) and worth far more to flag.
    get_reorder_nudges must rank by overdue-ratio * avg_order_value, so
    the economically significant item comes first and carries a non-zero
    avg_order_value the UI/AI digest can show as context."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz
    from routers.price_tracking import get_reorder_nudges

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    async def _run():
        await server_module.db.users.insert_one({
            "user_id": user_id, "email": f"{user_id}@test.com", "name": "Reorder Test User",
            "role": "staff", "company_id": company_id, "permissions": ["view_statistics"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        now = server_module.datetime.now(tz.utc)

        def _history(item_name, days_ago_list, unit_price, quantity):
            return [
                {
                    "company_id": company_id, "supplier": "Доставчик Х", "item_name": item_name,
                    "unit_price": unit_price, "quantity": quantity, "unit": "бр",
                    "invoice_id": "x", "invoice_number": "INV", "invoice_date": now - timedelta(days=d),
                }
                for d in days_ago_list
            ]

        # Expensive item: 10-day cadence, 20 days overdue (2x), 500 per order.
        await server_module.db.item_price_history.insert_many(
            _history("скъпа стока", [20, 30, 40, 50, 60], unit_price=100, quantity=5)
        )
        # Cheap item: same 10-day cadence, 40 days overdue (4x - larger RAW
        # gap than the expensive item above), 5 per order.
        await server_module.db.item_price_history.insert_many(
            _history("евтина стока", [40, 50, 60, 70, 80], unit_price=1, quantity=5)
        )

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Reorder Test User",
            role="staff", company_id=company_id, permissions=["view_statistics"],
        )
        return await get_reorder_nudges(current_user=user)

    result = asyncio.run(_run())
    nudges = result["nudges"]
    names = [n["item_name"] for n in nudges]
    assert "скъпа стока" in names and "евтина стока" in names
    assert names.index("скъпа стока") < names.index("евтина стока")
    expensive = next(n for n in nudges if n["item_name"] == "скъпа стока")
    assert expensive["avg_order_value"] == 500.0


def test_reorder_nudges_respects_ai_merge_mapping():
    """Real incident this guards against: an item scanned under a slightly
    different OCR-variant name (later merged via AI-merge for the
    Statistics view, same as any other item) kept showing a "time to
    reorder" nudge for weeks, unchanged, even though the business kept
    buying and scanning that exact item - just under its newer/merged
    name. get_reorder_nudges used to group purely by raw item_name (and
    supplier), never applying item_merge_mappings the way
    get_merged_item_statistics already does, so the pre-merge name's last
    purchase date could never advance again.

    Purchases alternate between an old name/supplier and a variant name/
    supplier on an unbroken 5-day cadence throughout - without the merge
    mapping, the old name alone (4 purchases, last one 20 days ago) reads
    as 4x overdue (and the new name alone, only 3 purchases, never reaches
    the minimum sample size to establish its own cadence) - exactly the
    "stuck" stale nudge reported. With the mapping in place, the two
    collapse into one unbroken, perfectly regular cadence whose last
    purchase was 5 days ago - not overdue at all."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz
    from routers.price_tracking import get_reorder_nudges

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    async def _run(with_mapping: bool):
        # get_company_scope resolves company_id by looking the user up in
        # db.users (not from the in-memory User object below), same as the
        # business-impact test above.
        await server_module.db.users.update_one(
            {"user_id": user_id},
            {"$set": {
                "user_id": user_id, "email": f"{user_id}@test.com", "name": "Reorder Merge Test User",
                "role": "staff", "company_id": company_id, "permissions": ["view_statistics"],
                "auth_provider": "email", "has_password": True,
                "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
                "created_at": server_module.datetime.now(tz.utc),
            }},
            upsert=True,
        )
        await server_module.db.item_price_history.delete_many({"company_id": company_id})
        await server_module.db.item_merge_mappings.delete_many({"company_id": company_id})
        now = server_module.datetime.now(tz.utc)

        def _history(item_name, supplier, days_ago_list):
            return [
                {
                    "company_id": company_id, "supplier": supplier, "item_name": item_name,
                    "unit_price": 10, "quantity": 2, "unit": "бр",
                    "invoice_id": "x", "invoice_number": "INV", "invoice_date": now - timedelta(days=d),
                }
                for d in days_ago_list
            ]

        # Old name/supplier: a clean 5-day cadence, last bought 20 days ago.
        await server_module.db.item_price_history.insert_many(
            _history("филе капка", "Месокомбинат Стар", [35, 30, 25, 20])
        )
        # OCR-variant name (and a different supplier) for the exact same
        # product, continuing the identical cadence uninterrupted.
        await server_module.db.item_price_history.insert_many(
            _history("fileto kapka", "Месокомбинат Нов", [15, 10, 5])
        )

        if with_mapping:
            await server_module.db.item_merge_mappings.insert_one({
                "company_id": company_id, "canonical_name": "филе капка",
                "display_name": "Филе капка", "variants": ["fileto kapka"],
            })

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Reorder Merge Test User",
            role="staff", company_id=company_id, permissions=["view_statistics"],
        )
        return await get_reorder_nudges(current_user=user)

    # Without the mapping: the old name alone still reads as overdue - the
    # bug, reproduced.
    stale = asyncio.run(_run(with_mapping=False))
    names = [n["item_name"] for n in stale["nudges"]]
    assert "филе капка" in names

    # With the mapping: merged into one continuous, current cadence - fixed.
    fixed = asyncio.run(_run(with_mapping=True))
    names = [n["item_name"] for n in fixed["nudges"]]
    assert "Филе капка" not in names and "филе капка" not in names


def test_reorder_recommendations_trend_adjusted_quantity():
    """get_reorder_recommendations (the standing ordering-assistant list,
    unlike get_reorder_nudges which only ever surfaces overdue items) must
    scale its suggested quantity by the company's own revenue trend -
    generic for any item/any business, not a per-item special case.

    Item: 5 purchases of 10 units each, a clean 5-day cadence, last bought
    3 days ago (well inside the cadence - NOT overdue, so it must be
    absent from get_reorder_nudges but present here). Over the item's own
    20-day observed window: baseline rate = 50 units / 20 days = 2.5/day.

    Revenue over that same 20-day window is set to exactly halve from the
    earlier 10 days (100 €/day) to the recent 10 days (50 €/day) -
    trend_ratio must read 0.5, and the recommended quantity must be the
    baseline rate * trend_ratio * cadence = 2.5 * 0.5 * 5 = 6.25 -> 6, not
    the naive (trend-blind) 2.5 * 5 = 12.5 -> 13."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz
    from routers.price_tracking import get_reorder_nudges, get_reorder_recommendations

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    async def _run():
        await server_module.db.users.update_one(
            {"user_id": user_id},
            {"$set": {
                "user_id": user_id, "email": f"{user_id}@test.com", "name": "Reorder Recs Test User",
                "role": "staff", "company_id": company_id, "permissions": ["view_statistics"],
                "auth_provider": "email", "has_password": True,
                "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
                "created_at": server_module.datetime.now(tz.utc),
            }},
            upsert=True,
        )
        await server_module.db.item_price_history.delete_many({"company_id": company_id})
        await server_module.db.item_merge_mappings.delete_many({"company_id": company_id})
        await server_module.db.daily_revenue.delete_many({"user_id": user_id})
        now = server_module.datetime.now(tz.utc)

        await server_module.db.item_price_history.insert_many([
            {
                "company_id": company_id, "supplier": "Хлебозавод", "item_name": "хлебче",
                "unit_price": 1, "quantity": 10, "unit": "бр",
                "invoice_id": "x", "invoice_number": "INV", "invoice_date": now - timedelta(days=d),
            }
            for d in [23, 18, 13, 8, 3]
        ])

        # Recent 10 days: 50 €/day. Earlier 10 days (11-20 days ago): 100
        # €/day. trend_ratio must come out to exactly 50/100 = 0.5.
        revenue_docs = [
            {
                "user_id": user_id, "date": (server_module.today_local() - timedelta(days=d)).isoformat(),
                "fiscal_revenue": 50 if d <= 10 else 100, "pocket_money": 0, "card_revenue": 0,
            }
            for d in range(1, 21)
        ]
        await server_module.db.daily_revenue.insert_many(revenue_docs)

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Reorder Recs Test User",
            role="staff", company_id=company_id, permissions=["view_statistics"],
        )
        nudges = await get_reorder_nudges(current_user=user)
        recommendations = await get_reorder_recommendations(current_user=user)
        return nudges, recommendations

    nudges, recommendations = asyncio.run(_run())

    # Not overdue (3 days since last, cadence is 5) - absent from the
    # alert-only nudges list.
    assert "хлебче" not in [n["item_name"] for n in nudges["nudges"]]

    item = next(i for i in recommendations["items"] if i["item_name"] == "хлебче")
    assert item["median_days_between"] == 5
    assert item["trend_ratio"] == 0.5
    assert item["recommended_quantity"] == 6


def test_weak_weekday_suggestion():
    """Cross-data-source insight #2: a weekday open every week that
    consistently earns far less than the rest of the week should surface
    as a suggestion, found purely from daily_revenue bucketed by weekday -
    no item or schedule data involved, generic for any business.

    Monday set to 50 €/day, every other weekday to 150 €/day, over 8
    weeks (56 days, every weekday gets exactly 8 data points). Overall
    average across the 7 weekdays is (50 + 150*6) / 7 ≈ 135.7 €, so
    Monday's 50 € is ~63% below it - comfortably past the 30% gate."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz
    from routers.statistics import get_weekday_revenue_pattern

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    async def _run():
        await server_module.db.users.update_one(
            {"user_id": user_id},
            {"$set": {
                "user_id": user_id, "email": f"{user_id}@test.com", "name": "Weekday Test User",
                "role": "owner", "company_id": company_id, "permissions": ["view_statistics"],
                "auth_provider": "email", "has_password": True,
                "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
                "created_at": server_module.datetime.now(tz.utc),
            }},
            upsert=True,
        )
        await server_module.db.daily_revenue.delete_many({"user_id": user_id})
        today = today_local()

        docs = []
        for i in range(56):
            d = today - timedelta(days=i)
            amount = 50 if d.weekday() == 0 else 150  # Monday = 0
            docs.append({
                "user_id": user_id, "date": d.strftime("%Y-%m-%d"),
                "fiscal_revenue": amount, "pocket_money": 0, "card_revenue": 0,
            })
        await server_module.db.daily_revenue.insert_many(docs)

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Weekday Test User",
            role="owner", company_id=company_id, permissions=["view_statistics"],
        )
        return await get_weekday_revenue_pattern(current_user=user)

    result = asyncio.run(_run())
    suggestion = result["weak_day_suggestion"]
    assert suggestion is not None
    assert suggestion["weekday"] == 0  # Monday
    assert suggestion["avg_revenue"] == 50.0
    assert suggestion["percent_below_average"] >= 30


def test_staffing_rebalance_suggestion():
    """Cross-data-source insight #1: a weekday that's fully staffed but
    earns far less per scheduled labor-hour than another equally-staffed
    weekday should surface a rebalance suggestion - revenue-by-weekday
    (daily_revenue) divided by scheduled-hours-by-weekday (Work Schedule's
    own occurrence resolution), neither of which says anything about this
    on its own.

    All 7 weekdays get an identical 8-hour/day weekly shift. Revenue is
    150 €/day everywhere except Wednesday (50 €/day, understaffed... no,
    OVERstaffed relative to its tiny revenue) and Friday (300 €/day,
    same staffing but working much harder per hour). Efficiency
    (revenue/hours): Wed = 50/8 = 6.25, Fri = 300/8 = 37.5, everywhere
    else = 150/8 = 18.75. Average of the 7 ≈ 19.64 - Wed is ~32% of that
    (overstaffed), Fri is ~191% (understaffed)."""
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz
    from routers.statistics import get_staffing_efficiency

    company_id = f"company_{uuid_module.uuid4().hex[:12]}"
    user_id = f"user_{uuid_module.uuid4().hex[:12]}"

    async def _run():
        await server_module.db.users.update_one(
            {"user_id": user_id},
            {"$set": {
                "user_id": user_id, "email": f"{user_id}@test.com", "name": "Staffing Test User",
                "role": "owner", "company_id": company_id, "permissions": ["view_statistics", "manage_budget"],
                "auth_provider": "email", "has_password": True,
                "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
                "created_at": server_module.datetime.now(tz.utc),
            }},
            upsert=True,
        )
        await server_module.db.daily_revenue.delete_many({"user_id": user_id})
        await server_module.db.work_shifts.delete_many({"company_id": company_id})
        today = today_local()

        revenue_by_weekday = {2: 50, 4: 300}  # Wednesday, Friday
        docs = []
        for i in range(56):
            d = today - timedelta(days=i)
            amount = revenue_by_weekday.get(d.weekday(), 150)
            docs.append({
                "user_id": user_id, "date": d.strftime("%Y-%m-%d"),
                "fiscal_revenue": amount, "pocket_money": 0, "card_revenue": 0,
            })
        await server_module.db.daily_revenue.insert_many(docs)

        base = today - timedelta(days=56)
        shifts = []
        for wd in range(7):
            anchor = base + timedelta(days=(wd - base.weekday()) % 7)
            shifts.append({
                "id": f"shift_{wd}_{uuid_module.uuid4().hex[:8]}", "company_id": company_id,
                "user_id": user_id, "created_by": user_id, "date": anchor.isoformat(),
                "start_time": "09:00", "end_time": "17:00",  # 8 hours
                "repeat_pattern": "weekly", "repeat_until": today.isoformat(),
                "hourly_rate": 10, "note": None,
                "created_at": server_module.datetime.now(tz.utc),
            })
        await server_module.db.work_shifts.insert_many(shifts)

        user = server_module.User(
            user_id=user_id, email=f"{user_id}@test.com", name="Staffing Test User",
            role="owner", company_id=company_id, permissions=["view_statistics", "manage_budget"],
        )
        return await get_staffing_efficiency(current_user=user)

    result = asyncio.run(_run())
    suggestion = result["rebalance_suggestion"]
    assert suggestion is not None
    assert suggestion["overstaffed_weekday"] == 2  # Wednesday
    assert suggestion["understaffed_weekday"] == 4  # Friday
    assert suggestion["suggested_hours_to_move"] == 2.0


def test_work_schedule_monthly_recurrence_expansion():
    """Direct unit test for _expand_shift_occurrences' monthly branch - the
    trickiest one (month-length edge cases), isolated from any DB call.
    Anchored on the 30th: every later occurrence lands on the 28th (same
    min(day, 28) simplification RecurringExpense's day_of_month already
    uses), not on a day that doesn't exist in February."""
    import server as server_module

    shift = {"date": "2026-01-30", "repeat_pattern": "monthly", "repeat_until": "2026-04-30"}
    dates = server_module._expand_shift_occurrences(shift, "2026-01-01", "2026-12-31")
    assert dates == ["2026-01-30", "2026-02-28", "2026-03-28", "2026-04-28"]

    # A query window narrower than the series only returns what falls
    # inside it - the series itself isn't truncated by this call.
    narrow = server_module._expand_shift_occurrences(shift, "2026-02-01", "2026-03-31")
    assert narrow == ["2026-02-28", "2026-03-28"]

    # Overnight shift - end_time before start_time means it crosses
    # midnight, not a negative/zero-length mistake.
    assert server_module._shift_hours("22:00", "06:00") == 8.0
    assert server_module._shift_hours("09:00", "17:30") == 8.5


def test_work_schedule(client):
    """Work schedule (new feature): manage_budget creates/edits shifts for
    any team member; a plain staff member - even scheduled themselves -
    only ever sees their OWN occurrences, no matter what user_id they
    query with. A leave conflict is only ever flagged once an Employee
    payroll record is explicitly linked to that teammate's account
    (linked_user_id) - before that link exists, the flag is simply never
    set, never a crash or a false negative/positive."""
    owner = h(STATE["owner_token"])

    staff_email = f"master_schedstaff_{TS}@test.com"
    r = client.post("/api/auth/register", json={"name": "Sched Staff", "email": staff_email, "password": "Passw0rd1"})
    assert r.status_code == 200
    staff_token = r.json()["session_token"]
    staff_id = r.json()["user"]["user_id"]
    staff = h(staff_token)

    r = client.post("/api/invitations", headers=owner, json={"email": staff_email, "role": "staff"})
    assert r.status_code == 200
    code = r.json()["invitation"]["code"]
    r = client.post("/api/invitations/accept", headers=staff, json={"code": code})
    assert r.status_code == 200

    # Manager creates a recurring weekly shift for the staff member.
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2026-09-07", "start_time": "09:00", "end_time": "17:00",
        "repeat_pattern": "weekly", "repeat_until": "2026-09-28", "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text
    shift_id = r.json()["id"]

    # Expands to 4 weekly occurrences within September.
    r = client.get("/api/schedule/shifts?start=2026-09-01&end=2026-09-30", headers=owner)
    assert r.status_code == 200, r.text
    occ = r.json()["occurrences"]
    assert len(occ) == 4
    assert all(o["hours"] == 8 for o in occ)
    assert all(o["user_name"] == "Sched Staff" for o in occ)
    assert all(o["leave_conflict"] is False for o in occ)

    # Plain staff lacks manage_budget -> can't create a shift at all.
    r = client.post("/api/schedule/shifts", headers=staff, json={
        "user_id": staff_id, "date": "2026-09-07", "start_time": "09:00", "end_time": "17:00",
    })
    assert r.status_code == 403

    # Plain staff CAN see their own occurrences - no manage_budget needed
    # to view your own schedule, same as every other self-facing field.
    r = client.get("/api/schedule/shifts?start=2026-09-01&end=2026-09-30", headers=staff)
    assert r.status_code == 200
    assert len(r.json()["occurrences"]) == 4

    # Asking for someone else's schedule as plain staff is silently
    # narrowed to their own - never a 403, never someone else's real data.
    r = client.get(f"/api/schedule/shifts?start=2026-09-01&end=2026-09-30&user_id={STATE['owner_id']}", headers=staff)
    assert r.status_code == 200
    assert all(o["user_id"] == staff_id for o in r.json()["occurrences"])

    # Hourly summary: 4 shifts * 8h * 10 €/h.
    r = client.get("/api/schedule/summary?start=2026-09-01&end=2026-09-30", headers=staff)
    assert r.status_code == 200
    summary = r.json()
    assert summary["total_hours"] == 32
    assert summary["estimated_pay"] == 320
    assert summary["shift_count"] == 4

    # The staff member's own record in the team (made by itself for their
    # account), then leave overlapping one of the already-scheduled
    # occurrences - that SAME occurrence must now flag a conflict.
    employee_id = person_of(client, owner, staff_id, base_salary=1500)["id"]

    r = client.post("/api/employees/leave", headers=owner, json={
        "employee_id": employee_id, "leave_type": "paid", "start_date": "2026-09-14", "end_date": "2026-09-14",
    })
    assert r.status_code == 200, r.text

    r = client.get("/api/schedule/shifts?start=2026-09-01&end=2026-09-30", headers=owner)
    conflicts = [o for o in r.json()["occurrences"] if o["leave_conflict"]]
    assert len(conflicts) == 1
    assert conflicts[0]["date"] == "2026-09-14"

    # A one-off overnight shift (end before start = crosses midnight).
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2026-10-01", "start_time": "22:00", "end_time": "06:00",
    })
    assert r.status_code == 200
    r = client.get("/api/schedule/shifts?start=2026-10-01&end=2026-10-01", headers=owner)
    assert r.json()["occurrences"][0]["hours"] == 8

    # Editing/deleting still requires manage_budget, regardless of whose shift it is.
    r = client.put(f"/api/schedule/shifts/{shift_id}", headers=staff, json={"hourly_rate": 999})
    assert r.status_code == 403
    r = client.delete(f"/api/schedule/shifts/{shift_id}", headers=owner)
    assert r.status_code == 200
    r = client.delete(f"/api/schedule/shifts/{shift_id}", headers=owner)
    assert r.status_code == 404

    # A recurring shift with no end date is rejected outright.
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2026-09-07", "start_time": "09:00", "end_time": "17:00",
        "repeat_pattern": "weekly",
    })
    assert r.status_code == 400


def test_shift_adjustments(client):
    """A manager corrects what actually happened on ONE occurrence of a
    shift - for a dispute or inaccuracy - without touching the shift's
    own template or any other occurrence of its recurring series. The
    corrected hours/rate become authoritative for that date everywhere
    (listing, summary), and deleting the correction reverts it back to
    the scheduled value."""
    # Direct DB insert rather than /api/auth/register - that endpoint is
    # rate-limited (5/minute) and this session-scoped client shares one
    # slowapi bucket across the WHOLE test session, which test_work_schedule
    # above already spends a slot of (same pattern test_ask_my_numbers'
    # no_stats_staff fixture already uses for the same reason).
    owner = h(STATE["owner_token"])
    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex

    async def _make_adj_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Adj Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_adj_staff())
    staff = h(staff_token)

    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2026-11-02", "start_time": "09:00", "end_time": "17:00",
        "repeat_pattern": "weekly", "repeat_until": "2026-11-23", "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text
    shift_id = r.json()["id"]

    # Scheduled (unadjusted): 4 weeks * 8h * 10 € = 320 €.
    r = client.get(f"/api/schedule/summary?start=2026-11-01&end=2026-11-30&user_id={staff_id}", headers=owner)
    assert r.json() == {"total_hours": 32, "estimated_pay": 320, "shift_count": 4, "leave_days_excluded": 0, "on_payroll": False}

    # Staff can't correct their own hours - that's management's call.
    r = client.put(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-09/adjustment", headers=staff, json={
        "actual_hours": 6, "reason": "left early",
    })
    assert r.status_code == 403

    # Manager corrects one occurrence (left 2h early that day).
    r = client.put(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-09/adjustment", headers=owner, json={
        "actual_hours": 6, "reason": "Напусна 2 часа по-рано поради неотложен личен ангажимент",
    })
    assert r.status_code == 200, r.text
    assert r.json()["actual_hours"] == 6

    r = client.get("/api/schedule/shifts?start=2026-11-01&end=2026-11-30", headers=owner)
    occ = r.json()["occurrences"]
    adjusted = next(o for o in occ if o["date"] == "2026-11-09")
    assert adjusted["hours"] == 6
    assert adjusted["scheduled_hours"] == 8
    assert adjusted["adjusted"] is True
    assert adjusted["adjustment_reason"]
    others = [o for o in occ if o["date"] != "2026-11-09"]
    assert all(o["hours"] == 8 and o["adjusted"] is False for o in others)

    # Summary reflects the correction: 3*8 + 6 = 30h, pay = 300 €.
    r = client.get(f"/api/schedule/summary?start=2026-11-01&end=2026-11-30&user_id={staff_id}", headers=owner)
    assert r.json() == {"total_hours": 30, "estimated_pay": 300, "shift_count": 4, "leave_days_excluded": 0, "on_payroll": False}

    # Staff sees the correction - and why - on their OWN schedule. No secret corrections.
    r = client.get("/api/schedule/shifts?start=2026-11-01&end=2026-11-30", headers=staff)
    staff_adjusted = next(o for o in r.json()["occurrences"] if o["date"] == "2026-11-09")
    assert staff_adjusted["adjusted"] is True

    # A date that isn't actually part of this shift's series is rejected.
    r = client.put(f"/api/schedule/shifts/{shift_id}/occurrences/2026-12-25/adjustment", headers=owner, json={
        "actual_hours": 5, "reason": "x",
    })
    assert r.status_code == 400

    # A blank reason is rejected - this exists for disputes, so it must say why.
    r = client.put(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-16/adjustment", headers=owner, json={
        "actual_hours": 5, "reason": "   ",
    })
    assert r.status_code == 400

    # Overriding the rate too, for just this one occurrence.
    r = client.put(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-16/adjustment", headers=owner, json={
        "actual_hours": 8, "actual_hourly_rate": 15, "reason": "Extra отговорност този ден",
    })
    assert r.status_code == 200

    # 8(2nd)+6(9th)+8(16th)+8(23rd)=30h; pay=80+60+120+80=340 (16th at 15 €/h).
    r = client.get(f"/api/schedule/summary?start=2026-11-01&end=2026-11-30&user_id={staff_id}", headers=owner)
    summary = r.json()
    assert summary["total_hours"] == 30
    assert summary["estimated_pay"] == 340

    # Deleting the correction reverts that date back to the scheduled value.
    r = client.delete(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-09/adjustment", headers=owner)
    assert r.status_code == 200
    r = client.get("/api/schedule/shifts?start=2026-11-01&end=2026-11-30", headers=owner)
    reverted = next(o for o in r.json()["occurrences"] if o["date"] == "2026-11-09")
    assert reverted["hours"] == 8
    assert reverted["adjusted"] is False

    r = client.delete(f"/api/schedule/shifts/{shift_id}/occurrences/2026-11-09/adjustment", headers=owner)
    assert r.status_code == 404


def test_payroll_counted_in_expenses_toggle(client):
    """A payroll entry counts toward total business expenses
    (get_payroll_cost_for_period, used by /statistics/summary) by
    default - the owner/accountant can explicitly exclude one entry
    without deleting it, and switch it back on again."""
    owner = h(STATE["owner_token"])

    r = client.post("/api/employees", headers=owner, json={"name": "Toggle Test Employee", "base_salary": 2000})
    assert r.status_code == 200, r.text
    employee_id = r.json()["id"]

    r = client.post("/api/payroll", headers=owner, json={
        "employee_id": employee_id, "period_month": 7, "period_year": 2026, "gross_amount": 2000,
    })
    assert r.status_code == 200, r.text
    entry_id = r.json()["id"]
    employer_cost = r.json()["total_employer_cost"]
    assert entry_id and employer_cost > 0

    r = client.get("/api/statistics/summary?start_date=2026-07-01&end_date=2026-07-31", headers=owner)
    assert r.status_code == 200
    baseline_payroll_cost = r.json()["total_payroll_cost"]
    assert baseline_payroll_cost >= employer_cost

    # Plain staff can't toggle it.
    r = client.put(f"/api/payroll/{entry_id}/counted-in-expenses", headers=owner, json={"counted_in_expenses": "not-a-bool"})
    assert r.status_code == 400

    r = client.put(f"/api/payroll/{entry_id}/counted-in-expenses", headers=owner, json={"counted_in_expenses": False})
    assert r.status_code == 200
    assert r.json()["counted_in_expenses"] is False

    r = client.get("/api/statistics/summary?start_date=2026-07-01&end_date=2026-07-31", headers=owner)
    assert round(r.json()["total_payroll_cost"], 2) == round(baseline_payroll_cost - employer_cost, 2)

    # Switching it back on restores it.
    r = client.put(f"/api/payroll/{entry_id}/counted-in-expenses", headers=owner, json={"counted_in_expenses": True})
    assert r.status_code == 200
    r = client.get("/api/statistics/summary?start_date=2026-07-01&end_date=2026-07-31", headers=owner)
    assert round(r.json()["total_payroll_cost"], 2) == round(baseline_payroll_cost, 2)

    r = client.put("/api/payroll/nonexistent-id/counted-in-expenses", headers=owner, json={"counted_in_expenses": False})
    assert r.status_code == 404


def test_schedule_payments(client):
    """Work Schedule's hours*rate estimate is never counted in business
    expenses on its own (see test_work_schedule's isolation) - only once
    a manager explicitly marks a period as paid, which creates a real
    off-book expense /statistics/summary already totals, and a marker
    that blocks the same days from ever being paid twice."""
    owner = h(STATE["owner_token"])

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex

    async def _make_pay_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Pay Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_pay_staff())
    staff = h(staff_token)

    # A whole month still ahead: a month under way is summed only through
    # today, so its later shifts would not count yet.
    first = (today_local().replace(day=1) + timedelta(days=32)).replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    last = following - timedelta(days=1)
    month = f"start_date={first}&end_date={last}"

    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": first.isoformat(), "start_time": "09:00", "end_time": "17:00",
        "repeat_pattern": "weekly", "repeat_until": (first + timedelta(days=14)).isoformat(), "hourly_rate": 12,
    })
    assert r.status_code == 200, r.text
    # 3 weekly occurrences (1st, 8th, 15th) * 8h * 12 € = 288 €.

    r = client.get(f"/api/statistics/summary?{month}", headers=owner)
    assert r.status_code == 200
    baseline_expense = r.json()["total_expense"]

    # Staff can't mark their own schedule as paid.
    r = client.post("/api/schedule/payments", headers=staff, json={
        "user_id": staff_id, "period_start": first.isoformat(), "period_end": last.isoformat(),
    })
    assert r.status_code == 403

    r = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": staff_id, "period_start": first.isoformat(), "period_end": last.isoformat(),
    })
    assert r.status_code == 200, r.text
    payment = r.json()
    assert payment["total_hours"] == 24
    assert payment["amount"] == 288

    # The created expense is now counted in total business expense.
    r = client.get(f"/api/statistics/summary?{month}", headers=owner)
    assert round(r.json()["total_expense"], 2) == round(baseline_expense + 288, 2)

    # The same (overlapping) period can't be paid again.
    r = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": staff_id, "period_start": (first + timedelta(days=9)).isoformat(),
        "period_end": (first + timedelta(days=19)).isoformat(),
    })
    assert r.status_code == 409

    # A period with no scheduled hours is rejected.
    r = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": staff_id, "period_start": following.isoformat(),
        "period_end": ((following + timedelta(days=32)).replace(day=1) - timedelta(days=1)).isoformat(),
    })
    assert r.status_code == 400

    # Staff sees their own payment history.
    r = client.get(f"/api/schedule/payments?start={first}&end={last}", headers=staff)
    assert r.status_code == 200
    assert len(r.json()["payments"]) == 1

    # Undoing the payment removes the expense too - the numbers fully revert.
    r = client.delete(f"/api/schedule/payments/{payment['id']}", headers=owner)
    assert r.status_code == 200
    r = client.get(f"/api/statistics/summary?{month}", headers=owner)
    assert round(r.json()["total_expense"], 2) == round(baseline_expense, 2)

    r = client.delete(f"/api/schedule/payments/{payment['id']}", headers=owner)
    assert r.status_code == 404


def test_batch_pay_run(client):
    """One action pays a mix of fixed-salary (formal payroll) and hourly
    (Work Schedule) team members, reusing the exact same single-item
    endpoints under the hood - a failing item (duplicate payroll entry)
    must never block the rest of the batch."""
    owner = h(STATE["owner_token"])

    r = client.post("/api/employees", headers=owner, json={"name": "Batch Salary Employee", "base_salary": 1800})
    assert r.status_code == 200, r.text
    employee_id = r.json()["id"]

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex

    async def _make_batch_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Batch Hourly Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_batch_staff())
    staff = h(staff_token)

    # Months still ahead whenever the suite runs, and paid by no other test
    # here (this month's schedule is paid above, the next two months' too).
    first = today_local().replace(day=1)
    for _ in range(3):
        first = (first + timedelta(days=32)).replace(day=1)
    second = (first + timedelta(days=32)).replace(day=1)

    def month_end(start):
        return ((start + timedelta(days=32)).replace(day=1) - timedelta(days=1)).isoformat()

    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": first.isoformat(), "start_time": "09:00", "end_time": "17:00",
        "repeat_pattern": "weekly", "repeat_until": (first + timedelta(days=14)).isoformat(), "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text
    # 3 weekly occurrences * 8h * 10 € = 240 €.

    # Plain staff can't run a batch pay (manage_budget only).
    r = client.post("/api/pay-run/batch", headers=staff, json={
        "payroll_entries": [{"employee_id": employee_id, "period_month": first.month, "period_year": first.year}],
        "schedule_payments": [{"user_id": staff_id, "period_start": first.isoformat(), "period_end": month_end(first)}],
    })
    assert r.status_code == 403

    r = client.post("/api/pay-run/batch", headers=owner, json={
        "payroll_entries": [{"employee_id": employee_id, "period_month": first.month, "period_year": first.year}],
        "schedule_payments": [{"user_id": staff_id, "period_start": first.isoformat(), "period_end": month_end(first)}],
    })
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert len(results) == 2
    payroll_result = next(x for x in results if x["kind"] == "payroll")
    schedule_result = next(x for x in results if x["kind"] == "schedule")
    assert payroll_result["success"] is True
    assert payroll_result["label"] == "Batch Salary Employee"
    assert payroll_result["amount"] > 0
    assert schedule_result["success"] is True
    assert schedule_result["label"] == "Batch Hourly Staff"
    assert schedule_result["amount"] == 240

    # Both records genuinely exist now.
    r = client.get(f"/api/payroll?year={first.year}&month={first.month}", headers=owner)
    assert any(e["employee_id"] == employee_id for e in r.json())
    r = client.get(f"/api/schedule/payments?start={first}&end={month_end(first)}", headers=owner)
    assert len(r.json()["payments"]) == 1

    # Re-running the SAME payroll item fails (already exists this month),
    # but a NEW, non-overlapping schedule item in the same batch still
    # succeeds - one failure never blocks the rest.
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": second.isoformat(), "start_time": "09:00", "end_time": "13:00", "hourly_rate": 10,
    })
    assert r.status_code == 200
    r = client.post("/api/pay-run/batch", headers=owner, json={
        "payroll_entries": [{"employee_id": employee_id, "period_month": first.month, "period_year": first.year}],
        "schedule_payments": [{"user_id": staff_id, "period_start": second.isoformat(), "period_end": month_end(second)}],
    })
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    payroll_result = next(x for x in results if x["kind"] == "payroll")
    schedule_result = next(x for x in results if x["kind"] == "schedule")
    assert payroll_result["success"] is False
    assert payroll_result["label"] == "Batch Salary Employee"
    assert schedule_result["success"] is True
    assert schedule_result["amount"] == 40


def test_team_profile_and_notes(client):
    """The work-schedule grid's avatar tap opens an aggregated, manager-only
    profile (identity, linked payroll record, this month's schedule stats,
    leave history) plus private positive/negative performance notes with a
    net score - visible only to managers, never the team member themselves,
    and deletable only by whoever wrote each note."""
    owner = h(STATE["owner_token"])

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex
    mgr_id = f"user_{uuid_module.uuid4().hex[:12]}"
    mgr_token = uuid_module.uuid4().hex

    async def _make_profile_users():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Profile Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.users.insert_one({
            "user_id": mgr_id, "email": f"{mgr_id}@test.com", "name": "Co-Manager",
            "role": "staff", "company_id": me["company_id"], "permissions": ["manage_budget"],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": mgr_id, "session_token": mgr_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_profile_users())
    staff = h(staff_token)
    co_manager = h(mgr_token)

    employee_id = person_of(client, owner, staff_id, position="Barista", base_salary=1400)["id"]

    r = client.post("/api/employees/leave", headers=owner, json={
        "employee_id": employee_id, "leave_type": "sick", "start_date": "2025-01-05", "end_date": "2025-01-06",
    })
    assert r.status_code == 200, r.text

    today_str = today_local().isoformat()
    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": today_str, "start_time": "09:00", "end_time": "17:00", "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text

    # Plain staff can't view anyone's profile or notes.
    r = client.get(f"/api/team/members/{staff_id}/profile", headers=staff)
    assert r.status_code == 403
    r = client.get(f"/api/team/notes?user_id={staff_id}", headers=staff)
    assert r.status_code == 403

    r = client.get(f"/api/team/members/{staff_id}/profile", headers=owner)
    assert r.status_code == 200, r.text
    profile = r.json()
    assert profile["member"]["user_id"] == staff_id
    assert profile["employee"]["position"] == "Barista"
    assert profile["schedule_summary"]["shift_count"] == 1
    assert len(profile["leave_entries"]) == 1
    assert profile["notes"]["net_score"] == 0

    # Unknown user_id is a 404, not an empty profile.
    r = client.get("/api/team/members/does-not-exist/profile", headers=owner)
    assert r.status_code == 404

    r = client.post("/api/team/notes", headers=owner, json={
        "user_id": staff_id, "note_type": "positive", "text": "Great with customers.",
    })
    assert r.status_code == 200, r.text
    owner_note_id = r.json()["id"]

    r = client.post("/api/team/notes", headers=co_manager, json={
        "user_id": staff_id, "note_type": "negative", "text": "Late twice this month.",
    })
    assert r.status_code == 200, r.text
    mgr_note_id = r.json()["id"]

    # Rejected inputs.
    r = client.post("/api/team/notes", headers=owner, json={
        "user_id": staff_id, "note_type": "neutral", "text": "x",
    })
    assert r.status_code == 400
    r = client.post("/api/team/notes", headers=owner, json={
        "user_id": staff_id, "note_type": "positive", "text": "   ",
    })
    assert r.status_code == 400
    r = client.post("/api/team/notes", headers=owner, json={
        "user_id": "does-not-exist", "note_type": "positive", "text": "x",
    })
    assert r.status_code == 404

    # Staff can't write a note about themselves (or anyone) either.
    r = client.post("/api/team/notes", headers=staff, json={
        "user_id": staff_id, "note_type": "positive", "text": "x",
    })
    assert r.status_code == 403

    r = client.get(f"/api/team/notes?user_id={staff_id}", headers=owner)
    assert r.status_code == 200
    body = r.json()
    assert body["positive_count"] == 1
    assert body["negative_count"] == 1
    assert body["net_score"] == 0
    assert len(body["notes"]) == 2

    # Only the author can delete their own note.
    r = client.delete(f"/api/team/notes/{owner_note_id}", headers=co_manager)
    assert r.status_code == 403
    r = client.delete(f"/api/team/notes/{owner_note_id}", headers=owner)
    assert r.status_code == 200
    r = client.delete(f"/api/team/notes/{owner_note_id}", headers=owner)
    assert r.status_code == 404

    r = client.get(f"/api/team/notes?user_id={staff_id}", headers=owner)
    assert r.json()["net_score"] == -1

    # The aggregated profile reflects the remaining note's score too.
    r = client.get(f"/api/team/members/{staff_id}/profile", headers=owner)
    assert r.json()["notes"]["net_score"] == -1

    r = client.delete(f"/api/team/notes/{mgr_note_id}", headers=co_manager)
    assert r.status_code == 200


def test_schedule_leave(client):
    """The work-schedule grid shows a team member's approved leave as a
    block in otherwise-empty cells - GET /schedule/leave names each leave
    entry by the person's schedule key: their account, or "person:<id>"
    for one without an account, who is on the grid too (services/people)."""
    owner = h(STATE["owner_token"])

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timedelta, timezone as tz

    staff_id = f"user_{uuid_module.uuid4().hex[:12]}"
    staff_token = uuid_module.uuid4().hex

    async def _make_leave_staff():
        me = client.get("/api/auth/me", headers=owner).json()
        await server_module.db.users.insert_one({
            "user_id": staff_id, "email": f"{staff_id}@test.com", "name": "Leave Staff",
            "role": "staff", "company_id": me["company_id"], "permissions": [],
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server_module.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.user_sessions.insert_one({
            "user_id": staff_id, "session_token": staff_token,
            "expires_at": server_module.datetime.now(tz.utc) + timedelta(days=7),
            "created_at": server_module.datetime.now(tz.utc),
        })

    asyncio.run(_make_leave_staff())
    staff = h(staff_token)

    # A person of the team without an account - their leave shows under their own key.
    r = client.post("/api/employees", headers=owner, json={"name": "Unlinked Employee", "base_salary": 1000})
    assert r.status_code == 200, r.text
    unlinked_employee_id = r.json()["id"]
    r = client.post("/api/employees/leave", headers=owner, json={
        "employee_id": unlinked_employee_id, "leave_type": "paid", "start_date": "2026-05-01", "end_date": "2026-05-03",
    })
    assert r.status_code == 200, r.text

    employee_id = person_of(client, owner, staff_id, base_salary=1300)["id"]

    r = client.post("/api/employees/leave", headers=owner, json={
        "employee_id": employee_id, "leave_type": "sick", "start_date": "2026-05-10", "end_date": "2026-05-12", "note": "Flu",
    })
    assert r.status_code == 200, r.text

    # Staff can't see the team's leave calendar.
    r = client.get("/api/schedule/leave?start=2026-05-01&end=2026-05-31", headers=staff)
    assert r.status_code == 403

    r = client.get("/api/schedule/leave?start=2026-05-01&end=2026-05-31", headers=owner)
    assert r.status_code == 200, r.text
    leave = {entry["user_id"]: entry for entry in r.json()["leave"]}
    assert set(leave) == {staff_id, f"person:{unlinked_employee_id}"}
    assert leave[staff_id]["leave_type"] == "sick"
    assert leave[staff_id]["start_date"] == "2026-05-10"
    assert leave[staff_id]["note"] == "Flu"
    assert leave[f"person:{unlinked_employee_id}"]["employee_name"] == "Unlinked Employee"

    # Outside the requested window, it's gone (the overlap filter still applies).
    r = client.get("/api/schedule/leave?start=2026-06-01&end=2026-06-30", headers=owner)
    assert r.json()["leave"] == []


def test_schedule_and_employee_audit_logging(client):
    """Create/update/delete on a work shift, an employee, and deleting a
    schedule payment were silently unaudited while sibling actions in the
    same files (a shift adjustment, creating a payroll entry, creating a
    schedule payment) already were - a manager could delete someone's
    whole payroll record or change their shift and GET /audit-logs would
    show nothing happened."""
    owner = h(STATE["owner_token"])
    me = client.get("/api/auth/me", headers=owner).json()
    owner_user_id = me["user_id"]

    r = client.post("/api/employees", headers=owner, json={"name": "Audit Test Employee", "base_salary": 1000})
    assert r.status_code == 200, r.text
    employee_id = r.json()["id"]
    r = client.put(f"/api/employees/{employee_id}", headers=owner, json={"base_salary": 1100})
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/employees/{employee_id}", headers=owner)
    assert r.status_code == 200, r.text

    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": owner_user_id, "date": "2029-01-01", "start_time": "09:00", "end_time": "17:00",
    })
    assert r.status_code == 200, r.text
    shift_id = r.json()["id"]
    r = client.put(f"/api/schedule/shifts/{shift_id}", headers=owner, json={"hourly_rate": 15})
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/schedule/shifts/{shift_id}", headers=owner)
    assert r.status_code == 200, r.text

    r = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": owner_user_id, "date": "2029-02-01", "start_time": "09:00", "end_time": "17:00", "hourly_rate": 10,
    })
    assert r.status_code == 200, r.text
    r = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": owner_user_id, "period_start": "2029-02-01", "period_end": "2029-02-28",
    })
    assert r.status_code == 200, r.text
    payment_id = r.json()["id"]
    r = client.delete(f"/api/schedule/payments/{payment_id}", headers=owner)
    assert r.status_code == 200, r.text

    r = client.get("/api/audit-logs?entity_type=employee&limit=200", headers=owner)
    assert r.status_code == 200, r.text
    employee_actions = {log["action"] for log in r.json()["logs"] if log["entity_id"] == employee_id}
    assert {"create", "update", "delete"} <= employee_actions

    r = client.get("/api/audit-logs?entity_type=work_shift&limit=200", headers=owner)
    assert r.status_code == 200, r.text
    shift_actions = {log["action"] for log in r.json()["logs"] if log["entity_id"] == shift_id}
    assert {"create", "update", "delete"} <= shift_actions

    r = client.get("/api/audit-logs?entity_type=schedule_payment&limit=200", headers=owner)
    assert r.status_code == 200, r.text
    assert any(log["action"] == "delete" and log["entity_id"] == payment_id for log in r.json()["logs"])


def test_delete_account(client):
    """POST /auth/delete-account: wrong/missing password rejected; a plain
    team member can delete themselves freely; a sole owner of a company
    with other members is blocked (mirrors /company/leave's rule) until
    another owner exists, after which it goes through; the deleted user's
    session stops working and the owner's audit log records the deletion.

    Users are inserted directly against the DB rather than via the
    rate-limited POST /auth/register - same shortcut test_scan_credits and
    test_cross_tenant_isolation use - since this test alone needs four
    accounts and the whole module's shared register() budget is already
    spent by other tests."""
    import asyncio
    import uuid
    from datetime import timedelta, timezone
    import server

    async def _make_company(name):
        company = server.Company(name=name, eik=f"TEST{uuid.uuid4().hex[:9].upper()}")
        await server.db.companies.insert_one(company.model_dump())
        return company.id

    async def _make_user(name, email, role, company_id, password="Passw0rd1"):
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        token = uuid.uuid4().hex
        await server.db.users.insert_one({
            "user_id": user_id, "email": email, "name": name,
            "role": role, "company_id": company_id,
            "permissions": list(server.ROLE_PERMISSIONS[role]),
            "password_hash": server.pwd_context.hash(password),
            "auth_provider": "email", "has_password": True,
            "permissions_schema_version": server.PERMISSIONS_SCHEMA_VERSION,
            "created_at": server.datetime.now(timezone.utc),
        })
        await server.db.user_sessions.insert_one({
            "user_id": user_id, "session_token": token,
            "expires_at": server.datetime.now(timezone.utc) + timedelta(days=7),
            "created_at": server.datetime.now(timezone.utc),
        })
        return user_id, token

    async def _setup():
        company_id = await _make_company("Del Co")
        _, owner_token = await _make_user("Del Owner", f"del_owner_{TS}@test.com", "owner", company_id)
        _, staff_token = await _make_user("Del Staff", f"del_staff_{TS}@test.com", "staff", company_id)
        staff2_id, staff2_token = await _make_user("Del Staff 2", f"del_staff2_{TS}@test.com", "staff", company_id)
        solo_company_id = await _make_company("Del Solo Co")
        _, solo_token = await _make_user("Del Solo", f"del_solo_{TS}@test.com", "owner", solo_company_id)
        return owner_token, staff_token, staff2_id, staff2_token, solo_token

    owner_token, staff_token, staff2_id, staff2_token, solo_token = asyncio.run(_setup())
    del_owner = h(owner_token)
    staff = h(staff_token)
    staff2 = h(staff2_token)
    solo = h(solo_token)

    # Wrong/missing password confirmation rejected before anything happens.
    r = client.post("/api/auth/delete-account", headers=staff, json={"password": "WrongPass1"})
    assert r.status_code == 401, r.text
    r = client.post("/api/auth/delete-account", headers=staff, json={})
    assert r.status_code == 400, r.text

    # A plain staff member (not an owner anywhere) deletes freely.
    r = client.post("/api/auth/delete-account", headers=staff, json={"password": "Passw0rd1"})
    assert r.status_code == 200, r.text

    # The deleted account's session is gone immediately...
    r = client.get("/api/auth/me", headers=staff)
    assert r.status_code == 401, r.text
    # ...and so is the login itself.
    r = client.post("/api/auth/login", json={"email": f"del_staff_{TS}@test.com", "password": "Passw0rd1"})
    assert r.status_code == 401, r.text

    # Del Owner is the sole owner of a company that still has Del Staff 2 in
    # it - blocked, same as /company/leave would block Del Owner leaving.
    r = client.post("/api/auth/delete-account", headers=del_owner, json={"password": "Passw0rd1"})
    assert r.status_code == 400, r.text
    assert "Del Owner" not in r.json()["detail"]  # names the COMPANY, not the owner

    # Promoting the other member to co-owner unblocks it.
    r = client.put(f"/api/auth/role/{staff2_id}", headers=del_owner, json={"role": "owner"})
    assert r.status_code == 200, r.text
    r = client.post("/api/auth/delete-account", headers=del_owner, json={"password": "Passw0rd1"})
    assert r.status_code == 200, r.text

    # The remaining co-owner's audit log shows the self-deletion.
    r = client.get("/api/audit-logs?entity_type=user_account&limit=200", headers=staff2)
    assert r.status_code == 200, r.text
    assert any(log["action"] == "delete" for log in r.json()["logs"])

    # A solo owner (no other members at all) deletes freely.
    r = client.post("/api/auth/delete-account", headers=solo, json={"password": "Passw0rd1"})
    assert r.status_code == 200, r.text


def test_legacy_scope_consistency(client):
    """Module 1 audit finding: 40 endpoints built their own company_id
    lookup inline instead of the shared get_company_scope()/scope helper,
    which also matches a record that predates a collection's company_id
    field (company_id=None, but owned by a CURRENT member of the
    company) - a ghost record otherwise reachable by ID through a
    sibling endpoint (update/delete) but invisible in the list. Simulates
    that legacy shape directly against the DB for price_alerts, employees
    and assets, and confirms the list endpoints (get_price_alerts,
    get_employees, get_assets/get_assets_summary) now see it."""
    owner = h(STATE["owner_token"])
    me = client.get("/api/auth/me", headers=owner).json()
    owner_user_id = me["user_id"]

    import asyncio
    import uuid as uuid_module
    import server as server_module
    from datetime import timezone as tz

    async def _insert_legacy_records():
        await server_module.db.price_alerts.insert_one({
            "id": f"legacy-alert-{uuid_module.uuid4().hex[:8]}", "company_id": None, "user_id": owner_user_id,
            "status": "unread", "item_name": "Legacy Item", "supplier": "Legacy Supplier",
            "invoice_id": "legacy-inv", "invoice_number": "LEGACY-1",
            "old_price": 1.0, "new_price": 2.0, "change_percent": 100.0, "direction": "increase",
            "baseline_purchase_count": 1, "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.employees.insert_one({
            "id": f"legacy-emp-{uuid_module.uuid4().hex[:8]}", "user_id": owner_user_id, "company_id": None,
            "name": "Legacy Employee", "base_salary": 1000.0, "agreement_type": "gross",
            "food_vouchers": 0, "additional_insurance": 0, "active": True,
            "created_at": server_module.datetime.now(tz.utc),
        })
        await server_module.db.assets.insert_one({
            "id": f"legacy-asset-{uuid_module.uuid4().hex[:8]}", "user_id": owner_user_id, "company_id": None,
            "inventory_number": "LEGACY-1", "name": "Legacy Asset", "category": "cat_i",
            "acquisition_date": "2020-01-01", "in_service_date": "2020-01-01",
            "acquisition_value": 1000.0, "annual_depreciation_rate_percent": 10.0,
            "status": "active", "created_at": server_module.datetime.now(tz.utc),
            "monthly_depreciation": 0, "accumulated_depreciation": 0, "net_book_value": 1000.0,
        })

    asyncio.run(_insert_legacy_records())

    r = client.get("/api/items/price-alerts", headers=owner)
    assert r.status_code == 200, r.text
    assert any(a["item_name"] == "Legacy Item" for a in r.json()["alerts"])

    r = client.get("/api/employees", headers=owner)
    assert r.status_code == 200, r.text
    assert any(e["name"] == "Legacy Employee" for e in r.json())

    r = client.get("/api/assets", headers=owner)
    assert r.status_code == 200, r.text
    assert any(a["name"] == "Legacy Asset" for a in r.json())

    r = client.get("/api/assets/summary", headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["active_count"] >= 1
