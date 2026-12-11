"""Финансово здраве: an early warning when the financial picture strays
from ordinary business logic - the checks of the records (card payments
above the till, the cash book below zero, cash payments over or just under
the legal limit, a supplier's ЕИК missing or wrong) and the figures against
the business's own history (purchases against sales, the card share, the
tips' share), each scored into one of five levels and only for whoever may
see the figures it is read from.

Invented business, suppliers, customers and amounts."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import server
from services import risk_score as risk
from services.business_calendar import day_start_utc, today_local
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
    return next((found for found in health["indicators"] + health["learning"] if found["key"] == key), None)


def _till_days(company_id, owner_id, recent=None, back_to=450, fiscal=1200.0, card=360.0, tips=24.0):
    """A till entry for every third day back to `back_to` days ago - ten in
    each 30-day period; `recent(days ago)` gives the (fiscal, card, tips) of
    the last 90 days instead."""
    now = datetime.now(timezone.utc)
    docs = []
    for back in range(0, back_to, 3):
        values = recent(back) if recent and back < 90 else (fiscal, card, tips)
        if values is None:
            continue
        docs.append({
            "id": uuid.uuid4().hex, "company_id": company_id, "user_id": owner_id, "date": _ago(back),
            "fiscal_revenue": values[0], "card_revenue": values[1], "pocket_money": values[2],
            "vat_rate_percent": 20.0, "vat_groups": [], "created_at": now,
        })
    asyncio.run(server.db.daily_revenue.insert_many(docs))


def _monthly_purchases(company_id, owner_id, net_of):
    """One purchase invoice in each 30-day period back to 450 days, its
    amount without VAT `net_of(period)` (period 0: the last 30 days)."""
    now = datetime.now(timezone.utc)
    docs = []
    for period in range(15):
        net = net_of(period)
        docs.append({
            "id": uuid.uuid4().hex, "company_id": company_id, "user_id": owner_id, "supplier": "Доставки Проба ООД",
            "supplier_eik": "131071587", "invoice_number": uuid.uuid4().hex[:8],
            "date": day_start_utc(today_local() - timedelta(days=period * 30 + 10)),
            "amount_without_vat": net, "vat_amount": round(net * 0.2, 2), "total_amount": round(net * 1.2, 2),
            "payment_method": "bank_transfer", "is_paid": True, "paid_amount": round(net * 1.2, 2), "created_at": now,
        })
    asyncio.run(server.db.invoices.insert_many(docs))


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
    assert health["level"] == 0 and all(found["level"] == 0 for found in health["indicators"])


def test_each_check_for_whoever_may_see_its_figures(client):
    company_id, _, owner = _company()
    _day(client, owner, 10, fiscal=300, card=450)
    _purchase(client, owner, 9, 6000)
    _, cashier = _user(company_id, "staff", ["add_revenue"], "Касиер")
    assert [c["key"] for c in _health(client, cashier)["indicators"]] == ["card_over_till"]
    # Rights that reach none of the figures: nothing to check.
    _, helper = _user(company_id, "staff", ["team_collaboration"], "Помощник")
    health = _health(client, helper)
    assert health["level"] == 0 and health["indicators"] == [] and health["learning"] == []


def test_the_checks_of_the_records_never_read_the_tips(client):
    _, _, owner = _company()
    for days_ago in range(20, 10, -1):
        _day(client, owner, days_ago, fiscal=100, card=20)
    _purchase(client, owner, 5, 1800)
    checks = lambda health: [i for i in health["indicators"] if i["kind"] == "check"]  # noqa: E731
    before = checks(_health(client, owner))
    for days_ago in range(20, 10, -1):
        client.post("/api/daily-revenue", headers=owner, json={"date": _ago(days_ago), "pocket_money": 5000})
    assert checks(_health(client, owner)) == before


def test_tips_far_from_what_tips_are_for_months(client):
    company_id, owner_id, owner = _company()
    # A year of tips at 2% of the takings, then 90 days at about 26%.
    _till_days(company_id, owner_id, recent=lambda back: (1000.0, 300.0, 350.0))
    tips = _check(_health(client, owner), "tips_share")
    assert tips["level"] == 4 and tips["direction"] == "up"
    assert round(tips["value"], 3) == 0.259 and round(tips["usual"], 3) == 0.02


def test_one_odd_month_of_tips_counts_for_less(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, recent=lambda back: (1000.0, 300.0, 350.0 if back < 30 else 24.0))
    one_month = _check(_health(client, owner), "tips_share")
    assert 0 < one_month["level"] < 4


def test_tips_within_what_tips_are_are_at_most_a_review(client):
    company_id, owner_id, owner = _company()
    # From 2% to 7%: far from the business's own share, not from what tips are.
    _till_days(company_id, owner_id, recent=lambda back: (1200.0, 360.0, 90.0))
    tips = _check(_health(client, owner), "tips_share")
    assert tips["level"] == 2


def test_tips_only_for_whoever_may_see_them(client):
    company_id, owner_id, _ = _company()
    _till_days(company_id, owner_id, recent=lambda back: (1000.0, 300.0, 350.0))
    _, manager = _user(company_id, "manager", ["view_statistics", "add_revenue"], "Управител")
    found = _health(client, manager)
    assert _check(found, "tips_share") is None and _check(found, "card_share") is not None


def test_purchases_against_sales(client):
    company_id, owner_id, owner = _company()
    # Ten days of 1 200 € with VAT a period: 10 000 € without it. Purchases
    # at 30% of that for a year, at 45% for the last 90 days.
    _till_days(company_id, owner_id)
    _monthly_purchases(company_id, owner_id, lambda period: 4500.0 if period < 3 else 3000.0)
    found = _check(_health(client, owner), "purchases_to_sales")
    assert found["direction"] == "up" and found["level"] == 3
    assert round(found["usual"], 2) == 0.3 and round(found["value"], 2) == 0.45


def test_the_card_share_moving_away_from_its_usual(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, recent=lambda back: (1200.0, 1000.0, 24.0))
    found = _check(_health(client, owner), "card_share")
    # An indirect sign: at most orange.
    assert found["direction"] == "up" and found["level"] == 3
    # A steady share is the business's own normal.
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id)
    assert _check(_health(client, owner), "card_share")["level"] == 0


def test_cash_payments_just_under_the_limit(client):
    _, _, owner = _company()
    for days_ago in (20, 50, 80):
        _purchase(client, owner, days_ago, 4500, supplier="Строител Проба ООД", eik="123456786")
    found = _check(_health(client, owner), "cash_near_limit")
    assert found["count"] == 3 and found["level"] == 2
    assert _check(_health(client, owner), "cash_over_limit")["level"] == 0


def test_learning_while_the_history_is_short(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, back_to=150)
    found = _check(_health(client, owner), "card_share")
    assert found["learning"] and found["periods"] < found["needed"]


def test_the_score_and_its_levels():
    assert [risk.level_of(score) for score in (0, 19, 20, 45, 60, 79, 80, 100)] == [0, 0, 1, 2, 3, 3, 4, 4]
    # The worst indicator's score, raised a little by the others that call
    # for a review too - at most one level's worth.
    assert risk.combine([50, 45, 20]) == 56.75
    assert risk.combine([50, 20, 0]) == 50
    assert risk.combine([70, 60, 60]) == 79
    assert risk.combine([]) == 0
    # One deviating period of three counts for less than three.
    assert risk.lasting([100, 0, 0]) < risk.lasting([100, 90, 80])
    # A steady deviation counts in full, however small.
    assert risk.lasting([26, 26, 26]) == 26 and risk.lasting([0, 0, 0]) == 0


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


def test_a_sharp_change_in_profit(client):
    company_id, owner_id, owner = _company()
    # 10 000 € of sales without VAT and 3 000 € of purchases a period for a
    # year; the last 90 days, half the sales on the same purchases.
    _till_days(company_id, owner_id, recent=lambda back: (600.0, 180.0, 0.0))
    _monthly_purchases(company_id, owner_id, lambda period: 3000.0)
    found = _check(_health(client, owner), "profit_change")
    assert found["direction"] == "down" and found["level"] == 4
    assert found["usual"] == 7000.0 and found["value"] == 2000.0
    # A steady profit is the business's own normal.
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id)
    _monthly_purchases(company_id, owner_id, lambda period: 3000.0)
    assert _check(_health(client, owner), "profit_change")["level"] == 0


def _bought_items(company_id, amounts):
    """Price-history rows of items bought each 30-day period back to 450
    days: `amounts(period)` gives {item: kg}."""
    now = datetime.now(timezone.utc)
    rows = []
    for period in range(15):
        for name, quantity in amounts(period).items():
            rows.append({
                "id": uuid.uuid4().hex, "company_id": company_id, "supplier": "Доставки Проба ООД", "item_name": name,
                "raw_name": name, "unit_price": 1.5, "quantity": quantity, "unit": "кг", "invoice_id": uuid.uuid4().hex,
                "invoice_number": "1", "invoice_date": day_start_utc(today_local() - timedelta(days=period * 30 + 5)),
                "created_at": now,
            })
    asyncio.run(server.db.item_price_history.insert_many(rows))


def test_one_item_used_more_against_sales(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id)
    _bought_items(company_id, lambda period: {"брашно": 160.0 if period < 3 else 100.0, "захар": 50.0})
    found = _check(_health(client, owner), "material_usage")
    assert [(i["item"], i["direction"], i["unit"]) for i in found["items"]] == [("брашно", "up", "кг")]
    # Ten days of 1 000 € a period: 10 kg per 1 000 € usually, 16 lately.
    assert (found["items"][0]["usual"], found["items"][0]["recent"]) == (10.0, 16.0)
    # One item straying is at most a review.
    assert found["level"] == 2


def test_several_items_used_more_the_same_way(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id)
    _bought_items(company_id, lambda period: {name: (160.0 if period < 3 else 100.0) for name in ("брашно", "олио", "сирене")})
    found = _check(_health(client, owner), "material_usage")
    assert found["count"] == 3 and found["level"] == 3


def test_the_day_against_its_z_report(client):
    _, _, owner = _company()
    # No daily report kept: nothing to compare.
    _day(client, owner, 4, fiscal=500, card=150)
    assert _check(_health(client, owner), "z_report_mismatch") is None
    # Saved from a scanned report: the same figures.
    saved = client.post("/api/daily-revenue", headers=owner, json={
        "date": _ago(3), "fiscal_revenue": 500, "card_revenue": 150,
        "z_report": {"number": "0042", "total": 500, "card": 150, "cash": 350},
    })
    assert saved.status_code == 200, saved.text
    found = _check(_health(client, owner), "z_report_mismatch")
    assert found["level"] == 0 and found["compared"] == 1
    # The day edited by hand afterwards: it no longer matches the report.
    _day(client, owner, 3, fiscal=450, card=150)
    found = _check(_health(client, owner), "z_report_mismatch")
    assert found["level"] == 2
    assert [(i["date"], i["fiscal"], i["z_total"], i["number"]) for i in found["items"]] == [(_ago(3), 450.0, 500.0, "0042")]


def _bank_statement(days_back, settled, extra=()):
    """A bank statement for the last `days_back` days: a card settlement each
    day of `settled(days ago)` €, and `extra` rows of (days ago, amount,
    counterparty, description) coming in."""
    def day(back):
        return (today_local() - timedelta(days=back)).strftime("%d.%m.%Y")

    rows = ["Дата;Вальор;Сума;Дт/Кт;Наредител/Получател;Основание;Референция"]
    rows += [f"{day(back)};{day(back)};{settled(back):.2f};Кт;БОРИКА АД;Сетълмент ПОС;POS{back:05d}"
             for back in range(days_back - 1, -1, -1)]
    rows += [f"{day(back)};{day(back)};{amount:.2f};Кт;{counterparty};{description};EX{back:05d}"
             for back, amount, counterparty, description in extra]
    text = "\r\n".join(rows) + "\r\n"
    return {"file": ("izvlechenie.csv", text.encode("cp1251"), "text/csv")}


def test_card_income_at_the_bank_against_the_till(client):
    company_id, owner_id, owner = _company()
    # 300 € by card every third day on the till: 3 000 € a period.
    _till_days(company_id, owner_id, back_to=150, card=300.0)
    # The bank brings 100 € a day: the same 3 000 € a period.
    read = client.post("/api/bank-statement/preview", headers=owner, files=_bank_statement(95, lambda back: 100.0))
    assert read.status_code == 200, read.text
    found = _check(_health(client, owner), "bank_card_vs_till")
    assert found["level"] == 0 and len(found["items"]) == 3


def test_more_card_income_at_the_bank_than_on_the_till(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, back_to=150, card=300.0)
    read = client.post("/api/bank-statement/preview", headers=owner, files=_bank_statement(95, lambda back: 150.0))
    assert read.status_code == 200, read.text
    found = _check(_health(client, owner), "bank_card_vs_till")
    assert found["level"] == 4 and round(found["items"][0]["excess"], 2) == 0.5


def test_money_in_without_a_basis(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, back_to=150, card=300.0)
    statement = _bank_statement(95, lambda back: 100.0, extra=[(20, 2500.0, "Петров Проба", "превод")])
    assert client.post("/api/bank-statement/preview", headers=owner, files=statement).status_code == 200
    found = _check(_health(client, owner), "bank_unexplained")
    assert [(i["amount"], i["counterparty"]) for i in found["items"]] == [(2500.0, "Петров Проба")]
    # A fifth of what came in has no basis on record: a review.
    assert found["level"] == 2 and found["count"] == 1
    # Read again: the same movements, kept once.
    assert client.post("/api/bank-statement/preview", headers=owner, files=statement).status_code == 200
    assert asyncio.run(server.db.bank_inflows.count_documents({"company_id": company_id})) == 96


def test_write_offs_and_stock_counts_are_kept(client):
    company_id, _, owner = _company()
    made = client.post("/api/write-offs", headers=owner, json={
        "date": _ago(2), "item_name": "Мляко прясно", "quantity": 12, "unit": "л", "value": 18.6, "reason": "Изтекъл срок",
    })
    assert made.status_code == 200, made.text
    assert [(w["item_name"], w["value"]) for w in client.get("/api/write-offs", headers=owner).json()] == [("Мляко прясно", 18.6)]
    counted = client.post("/api/stock-counts", headers=owner, json={"date": _ago(1), "value": 4200, "note": "Края на месеца"})
    assert counted.status_code == 200, counted.text
    # Not a day ahead; not for whoever does not handle the purchases.
    ahead = client.post("/api/stock-counts", headers=owner, json={"date": (today_local() + timedelta(days=1)).isoformat(), "value": 1})
    assert ahead.status_code == 400
    _, cashier = _user(company_id, "staff", ["add_revenue"], "Касиер")
    assert client.get("/api/write-offs", headers=cashier).status_code == 403
    assert client.delete(f"/api/write-offs/{made.json()['id']}", headers=owner).status_code == 200
    assert client.get("/api/write-offs", headers=owner).json() == []


def test_write_offs_and_counts_pick_what_was_bought(client):
    company_id, _, owner = _company()
    bought = client.post("/api/invoices", headers=owner, json={
        "supplier": "Мелница Пробна ООД", "invoice_number": "SK-1", "date": _ago(5), "payment_method": "cash",
        "amount_without_vat": 60, "vat_amount": 12, "total_amount": 72,
        "items": [{"name": "Брашно тип 500", "quantity": 25, "unit": "кг", "unit_price": 1.6},
                  {"name": "Захар", "quantity": 10, "unit": "кг", "unit_price": 2.0}],
    })
    assert bought.status_code == 200, bought.text
    # What was bought, each with its last purchase price - to pick from.
    [flour] = client.get("/api/price-list/purchase-items?q=брашно", headers=owner).json()
    assert (flour["item_name"], flour["unit"], flour["unit_price"]) == ("брашно тип 500", "кг", 1.6)

    # A write-off valued at it - the price it was valued at is kept.
    off = client.post("/api/write-offs", headers=owner, json={
        "date": _ago(1), "item_name": flour["item_name"], "quantity": 3, "unit": "кг", "value": 4.8,
        "reason": "Навлажняло", "unit_price": flour["unit_price"],
    }).json()
    assert (off["value"], off["unit_price"]) == (4.8, 1.6)

    # A count item by item: its value is what the items come to.
    counted = client.post("/api/stock-counts", headers=owner, json={
        "date": _ago(0), "value": 0, "lines": [
            {"item_name": "брашно тип 500", "quantity": 12.5, "unit": "кг", "unit_price": 1.6},
            {"item_name": "захар", "quantity": 4, "unit": "кг", "unit_price": 2.0},
        ],
    })
    assert counted.status_code == 200, counted.text
    assert counted.json()["value"] == 28.0
    [kept] = client.get("/api/stock-counts", headers=owner).json()
    assert [(line["item_name"], line["value"]) for line in kept["lines"]] == [("брашно тип 500", 20.0), ("захар", 8.0)]


def _written_off(company_id, owner_id, value_of):
    """A write-off in each of the last three 30-day periods of `value_of(period)` €."""
    now = datetime.now(timezone.utc)
    asyncio.run(server.db.write_offs.insert_many([{
        "id": uuid.uuid4().hex, "company_id": company_id, "user_id": owner_id, "date": _ago(period * 30 + 5),
        "item_name": "Зеленчуци", "quantity": 10, "unit": "кг", "value": value_of(period), "reason": "Развалени",
        "created_at": now,
    } for period in range(3)]))


def test_write_offs_against_purchases(client):
    company_id, owner_id, owner = _company()
    _till_days(company_id, owner_id, back_to=150)
    _monthly_purchases(company_id, owner_id, lambda period: 3000.0)
    # A fifth of the purchases written off, for three periods.
    _written_off(company_id, owner_id, lambda period: 600.0)
    found = _check(_health(client, owner), "write_offs")
    assert round(found["value"], 2) == 0.2 and found["amount"] == 1800.0
    assert found["level"] == 2 and found["usual"] is None


def test_stock_against_purchases(client):
    company_id, owner_id, owner = _company()
    _monthly_purchases(company_id, owner_id, lambda period: 3000.0)
    # 24 000 € on the shelves against 3 000 € bought a month: 8 months.
    client.post("/api/stock-counts", headers=owner, json={"date": _ago(0), "value": 24000})
    found = _check(_health(client, owner), "stock_level")
    assert found["months"] == 8.0 and found["level"] == 3


def test_a_stock_count_long_ago(client):
    company_id, _, owner = _company()
    client.post("/api/stock-counts", headers=owner, json={"date": _ago(450), "value": 5000})
    found = _check(_health(client, owner), "stock_level")
    assert found["stale"] and found["level"] == 1
