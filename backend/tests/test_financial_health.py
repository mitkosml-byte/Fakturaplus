"""Финансово здраве: the books checked for what the revenue agency's
analysis and the law look at - card payments above the till, the cash book
below zero, a cash payment over the legal limit, a supplier's ЕИК that is
missing or wrong - each only for whoever may see the figures it is read
from, and never from the turnover outside the till.

Invented business, suppliers, customers and amounts."""
import asyncio
import uuid
from datetime import timedelta

import server
from services.business_calendar import today_local
from tests.test_whole_program_fixes import _company, _user


def _ago(days: int) -> str:
    return (today_local() - timedelta(days=days)).isoformat()


def _day(client, owner, days_ago, fiscal, card=0.0, tips=0.0):
    reply = client.post("/api/daily-revenue", headers=owner, json={
        "date": _ago(days_ago), "fiscal_revenue": fiscal, "card_revenue": card, "pocket_money": tips,
    })
    assert reply.status_code == 200, reply.text


def _purchase(client, owner, days_ago, total, method="cash", supplier="Доставчик Проба ЕООД", eik="131071587"):
    net = round(total / 1.2, 2)
    reply = client.post("/api/invoices", headers=owner, json={
        "supplier": supplier, "supplier_eik": eik, "invoice_number": uuid.uuid4().hex[:8], "date": _ago(days_ago),
        "amount_without_vat": net, "vat_amount": round(total - net, 2), "total_amount": total, "payment_method": method,
    })
    assert reply.status_code == 200, reply.text
    return reply.json()


def _health(client, headers):
    reply = client.get("/api/financial-health", headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _check(health, key):
    return next((check for check in health["checks"] if check["key"] == key), None)


def test_card_payments_above_the_till(client):
    _, _, owner = _company()
    _day(client, owner, 10, fiscal=300, card=450)
    _day(client, owner, 11, fiscal=500, card=200)
    _day(client, owner, 12, fiscal=0, card=80)
    check = _check(_health(client, owner), "card_over_till")
    assert check["status"] == "warning" and check["count"] == 2
    assert [(i["date"], i["excess"]) for i in check["items"]] == [(_ago(10), 150.0), (_ago(12), 80.0)]
    # A third day is no longer a slip.
    _day(client, owner, 13, fiscal=100, card=120)
    assert _check(_health(client, owner), "card_over_till")["status"] == "critical"


def test_the_cash_book_below_zero(client):
    _, _, owner = _company()
    for days_ago in range(20, 10, -1):
        _day(client, owner, days_ago, fiscal=100)
    _purchase(client, owner, 5, 1800)
    check = _check(_health(client, owner), "cash_below_zero")
    # 1 000 € taken in cash, 1 800 € paid in cash: 800 € short.
    assert check["status"] == "critical"
    assert check["lowest"] == {"date": _ago(5), "balance": -800.0} and check["first_below"] == _ago(5)

    # The cash counted by hand before the first record: it starts from there.
    client.post("/api/cash-flow/position", headers=owner, json={"cash": 1000, "bank": 0, "date": _ago(25)})
    check = _check(_health(client, owner), "cash_below_zero")
    assert check["status"] == "ok" and check["balance_now"] == 200.0


def test_no_cash_book_for_a_business_that_keeps_no_till_here(client):
    _, _, owner = _company()
    _purchase(client, owner, 5, 900)
    assert _check(_health(client, owner), "cash_below_zero") is None


def test_cash_over_the_legal_limit(client):
    _, _, owner = _company()
    big = _purchase(client, owner, 30, 6000, supplier="Строител Проба ООД", eik="123456786")
    _purchase(client, owner, 31, 6000, method="bank_transfer", supplier="Строител Проба ООД", eik="123456786")
    # One supplier, one day, two bills under the limit, 5 500 € in cash.
    _purchase(client, owner, 40, 3000, supplier="Едро Проба ООД", eik="876543215")
    _purchase(client, owner, 40, 2500, supplier="Едро Проба ООД", eik="876543215")
    sale = client.post("/api/billing-documents", headers=owner, json={
        "doc_type": "invoice", "customer_name": "Клиент Проба ООД", "customer_eik": "131071587",
        "customer_address": "гр. Проба, ул. Първа 1", "issue_date": _ago(20), "payment_method": "cash",
        "items": [{"name": "Кетъринг", "quantity": 1, "unit_price": 5000, "vat_rate": 20}],
    })
    assert sale.status_code == 200, sale.text

    check = _check(_health(client, owner), "cash_over_limit")
    assert check["status"] == "critical" and check["limit"] == 5112.92
    found = {(item["kind"], item["party"], item["cash"]) for item in check["items"]}
    assert found == {
        ("sale", "Клиент Проба ООД", 6000.0),
        ("purchase", "Строител Проба ООД", 6000.0),
        ("purchase_split", "Едро Проба ООД", 5500.0),
    }
    assert next(i for i in check["items"] if i["kind"] == "purchase")["id"] == big["id"]


def test_a_suppliers_eik_missing_or_wrong(client):
    _, _, owner = _company()
    _purchase(client, owner, 3, 120, supplier="Верен ЕООД", eik="131071587")
    _purchase(client, owner, 4, 120, supplier="Сгрешен ЕООД", eik="131071588")
    _purchase(client, owner, 5, 120, supplier="Сгрешен ЕООД", eik="131071588")
    _purchase(client, owner, 6, 120, supplier="Без Номер ЕООД", eik="")
    # Another country's VAT number and a person's are not ЕИК to check.
    _purchase(client, owner, 7, 120, supplier="Lieferant GmbH", eik="DE123456789")
    _purchase(client, owner, 8, 120, supplier="Лице Проба", eik="BG8001010000")
    check = _check(_health(client, owner), "supplier_eik")
    assert check["status"] == "warning" and check["count"] == 3
    assert [(i["supplier"], i["problem"], i["count"]) for i in check["items"]] == [
        ("Сгрешен ЕООД", "invalid", 2), ("Без Номер ЕООД", "missing", 1),
    ]
    assert check["items"][0]["last_date"] == _ago(4)


def test_another_companys_records_never_show(client):
    _, _, other = _company()
    _day(client, other, 10, fiscal=100, card=300)
    _purchase(client, other, 9, 7000, eik="")
    _, _, owner = _company()
    _day(client, owner, 10, fiscal=400, card=100)
    health = _health(client, owner)
    assert health["status"] == "ok" and all(check["status"] == "ok" for check in health["checks"])


def test_each_check_for_whoever_may_see_its_figures(client):
    company_id, _, owner = _company()
    _day(client, owner, 10, fiscal=300, card=450)
    _purchase(client, owner, 9, 6000)
    _, cashier = _user(company_id, "staff", ["add_revenue"], "Касиер")
    assert [c["key"] for c in _health(client, cashier)["checks"]] == ["card_over_till"]
    # Rights that reach none of the figures: nothing to check.
    _, helper = _user(company_id, "staff", ["team_collaboration"], "Помощник")
    health = _health(client, helper)
    assert health["status"] == "ok" and health["checks"] == []


def test_the_turnover_outside_the_till_is_never_read(client):
    _, _, owner = _company()
    for days_ago in range(20, 10, -1):
        _day(client, owner, days_ago, fiscal=100, card=20)
    _purchase(client, owner, 5, 1800)
    before = _health(client, owner)
    for days_ago in range(20, 10, -1):
        client.post("/api/daily-revenue", headers=owner, json={"date": _ago(days_ago), "pocket_money": 5000})
    assert _health(client, owner) == before


def _signal(company_id, user_id):
    user = server.User(**asyncio.run(server.db.users.find_one({"user_id": user_id}, {"_id": 0})))

    async def run():
        _, scope = await server.get_company_scope(user)
        return await server._signal_financial_health(company_id, scope, user, server.get_financial_visibility(user))
    return asyncio.run(run())


def test_on_home_while_something_needs_fixing(client):
    company_id, owner_id, owner = _company()
    _day(client, owner, 3, fiscal=400, card=100)
    assert _signal(company_id, owner_id) is None
    _purchase(client, owner, 2, 6000, supplier="Строител Проба ООД")
    signal = _signal(company_id, owner_id)
    assert signal["route"] == "/financial-health" and signal["severity"] == "critical"
    assert "плащане в брой над лимита" in signal["detail"]
