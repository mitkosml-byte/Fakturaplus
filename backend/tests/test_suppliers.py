"""Each supplier has a card, as each customer has (Step C): one record per
supplier of the business's invoices, made by itself - one per EIK, or per
name for one without - and a card that gathers what was bought, what is left
to pay, the prices of what is bought from it, the days it delivers on and
the recurring expenses that come from it. Invented businesses only."""
from datetime import timedelta

import pytest

import server

from .test_whole_program_fixes import _company, _user


@pytest.fixture(autouse=True)
def _fresh(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    yield
    client.cookies.clear()


def _day(n):
    return (server.today_local() + timedelta(days=n)).isoformat()


def _buy(client, owner, supplier, number, day, total, eik=None, due=None, items=None, method="bank_transfer"):
    body = {
        "supplier": supplier, "invoice_number": number, "date": day, "payment_method": method,
        "amount_without_vat": round(total / 1.2, 2), "vat_amount": round(total - total / 1.2, 2), "total_amount": total,
        **({"supplier_eik": eik} if eik else {}), **({"payment_due_date": due} if due else {}),
        **({"items": [{"name": n, "quantity": q, "unit": u, "unit_price": p} for n, q, u, p in items]} if items else {}),
    }
    reply = client.post("/api/invoices", headers=owner, json=body)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _suppliers(client, headers):
    reply = client.get("/api/suppliers", headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_every_supplier_of_the_invoices_has_one_card(client):
    _, _, owner = _company()
    _buy(client, owner, "Строй Депо ЕООД", "SD-1", _day(-20), 600, eik="200000011", method="cash")
    _buy(client, owner, "Строй Депо ЕООД", "SD-2", _day(-10), 240, method="cash")
    _buy(client, owner, "Мелница Пробна ООД", "MP-1", _day(-15), 360, due=_day(-5))
    # Another business under the same name: never merged into the first.
    other = _buy(client, owner, "Строй Депо ЕООД", "SD-9", _day(-8), 120, eik="200000029", method="cash")

    listed = _suppliers(client, owner)
    by_name = {s["name"]: s for s in listed}
    assert len(listed) == 3 and other["supplier"] in by_name
    depot = by_name["Строй Депо ЕООД"]
    assert (depot["eik"], depot["invoice_count"], depot["total"], depot["last_date"]) == ("200000011", 2, 840, _day(-10))
    mill = by_name["Мелница Пробна ООД"]
    assert (mill["unpaid"], mill["overdue"]) == (360, 360)
    # The biggest first; and listed again, still each once.
    assert listed[0]["name"] == "Строй Депо ЕООД"
    assert len(_suppliers(client, owner)) == 3


def test_the_card_gathers_what_concerns_the_supplier(client):
    company_id, _, owner = _company()
    today = server.today_local()
    # Deliveries on Mondays and Thursdays over the last weeks.
    days = sorted(
        (today - timedelta(days=n)) for n in range(1, 36) if (today - timedelta(days=n)).weekday() in (0, 3)
    )
    for index, day in enumerate(days):
        price = 1.6 if index < len(days) - 1 else 1.8
        _buy(client, owner, "Мелница Пробна ООД", f"MP-{index}", day.isoformat(), 48.0, eik="200000037", method="cash",
             items=[("Брашно тип 500", 25, "кг", price)])
    # Today: always after the deliveries above, whatever day of the week it is
    # (two days back fell before yesterday's delivery on a Tuesday or Friday).
    open_invoice = _buy(client, owner, "Мелница Пробна ООД", "MP-OPEN", _day(0), 300.0, eik="200000037", due=_day(5))
    assert client.post("/api/recurring-expenses", headers=owner, json={
        "description": "Доставка на брашно - абонамент", "amount": 150, "day_of_month": 5, "kind": "invoice",
        "supplier_name": "Мелница Пробна ООД", "supplier_eik": "200000037",
    }).status_code == 200

    [mill] = _suppliers(client, owner)
    card = client.get(f"/api/suppliers/{mill['id']}/card", headers=owner)
    assert card.status_code == 200, card.text
    body = card.json()
    assert body["totals"]["invoice_count"] == len(days) + 1
    assert body["totals"]["unpaid"] == 300 and body["totals"]["overdue"] == 0
    assert [(i["id"], i["due_date"]) for i in body["open_invoices"]] == [(open_invoice["id"], _day(5))]
    assert body["recent_invoices"][0]["id"] == open_invoice["id"] and len(body["recent_invoices"]) == 10
    [flour] = body["items"]
    assert (flour["item_name"], flour["unit_price"], flour["change_percent"]) == ("брашно тип 500", 1.8, 12.5)
    assert body["delivery_weekdays"] == [0, 3]
    assert [r["description"] for r in body["recurring"]] == ["Доставка на брашно - абонамент"]


def test_what_the_owner_adds_and_who_sees_it(client):
    company_id, _, owner = _company()
    _buy(client, owner, "Строй Депо ЕООД", "SD-1", _day(-3), 600, eik="200000011", method="cash")
    _buy(client, owner, "Мелница Пробна ООД", "MP-1", _day(-3), 120, method="cash")
    suppliers = {s["name"]: s for s in _suppliers(client, owner)}
    depot = suppliers["Строй Депо ЕООД"]

    saved = client.put(f"/api/suppliers/{depot['id']}", headers=owner, json={
        "phone": "0888 000 111", "iban": "BG00TEST00000000000000", "name": "Друго име",
    })
    assert saved.status_code == 200, saved.text
    assert (saved.json()["phone"], saved.json()["iban"], saved.json()["name"]) == ("0888 000 111", "BG00TEST00000000000000", "Строй Депо ЕООД")
    # One supplier per EIK.
    mill = suppliers["Мелница Пробна ООД"]
    assert client.put(f"/api/suppliers/{mill['id']}", headers=owner, json={"eik": "200000011"}).status_code == 409

    # Who keeps the invoices sees and adds; who sees the statistics only sees; nobody else.
    _, buyer = _user(company_id, "staff", ["manage_invoices"], "Снабдител Примеров")
    _, analyst = _user(company_id, "manager", ["view_statistics"], "Анализатор Примеров")
    _, cashier = _user(company_id, "staff", ["add_revenue"], "Касиер Примеров")
    assert client.put(f"/api/suppliers/{depot['id']}", headers=buyer, json={"email": "orders@primer.test"}).status_code == 200
    assert len(_suppliers(client, analyst)) == 2
    assert client.put(f"/api/suppliers/{depot['id']}", headers=analyst, json={"email": "x@primer.test"}).status_code == 403
    assert client.get("/api/suppliers", headers=cashier).status_code == 403
    # Another business's supplier is not theirs.
    _, _, stranger = _company()
    assert client.get(f"/api/suppliers/{depot['id']}/card", headers=stranger).status_code == 404


def test_the_order_names_the_card_and_the_card_what_waits(client):
    """Step Ж: each supplier of the ordering plan names its card, phone and
    email - the order is sent or the supplier called from there - and the
    card says what was ordered from it and still waits for its delivery."""
    company_id, _, owner = _company()
    mill, water = "Мелница Пробна ООД", "Склад Напитки ООД"
    for n, days_ago in enumerate((28, 21, 14, 7)):
        _buy(client, owner, mill, f"MP-{n}", _day(-days_ago), 120, items=[("Брашно тип 500", 50, "кг", 2.0)], method="cash")
    for n, days_ago in enumerate((40, 30, 20, 10)):
        _buy(client, owner, water, f"SN-{n}", _day(-days_ago), 36, items=[("Вода минерална", 24, "бр.", 1.25)], method="cash")
    ids = {s["name"]: s["id"] for s in _suppliers(client, owner)}
    assert client.put(f"/api/suppliers/{ids[mill]}", headers=owner,
                      json={"phone": "+359 88 000 0001", "email": "orders@example.com"}).status_code == 200

    plan = {g["supplier"]: g for g in client.get("/api/items/reorder-plan", headers=owner).json()["suppliers"]}
    assert (plan[mill]["supplier_id"], plan[mill]["phone"], plan[mill]["email"]) == (ids[mill], "+359 88 000 0001", "orders@example.com")
    assert (plan[water]["supplier_id"], plan[water]["phone"], plan[water]["email"]) == (ids[water], None, None)
    assert plan[mill]["items"][0]["status"] == "order"

    # Ordered: the card says it waits - who ordered it and when.
    assert client.post("/api/items/reorder-plan/ordered", headers=owner, json={"item_keys": ["брашно тип 500"]}).status_code == 200
    [flour] = client.get("/api/items/reorder-plan", headers=owner).json()["suppliers"][-1]["items"]
    assert flour["status"] == "ordered" and "delivery" in flour["ordered"]
    card = client.get(f"/api/suppliers/{ids[mill]}/card", headers=owner).json()
    [waiting] = card["orders"]["waiting"]
    assert (waiting["item_name"], waiting["ordered_by"], waiting["ordered_at"]) == (flour["item_name"], "Собственик", flour["ordered"]["at"])
    assert waiting["item_name"].lower() == "брашно тип 500" and waiting["delivery"] == flour["ordered"]["delivery"]
    assert card["orders"]["missing"] is None
    assert client.get(f"/api/suppliers/{ids[water]}/card", headers=owner).json()["orders"] == {"waiting": [], "missing": None}

    # Whoever keeps the invoices without the statistics: the card, not the plan.
    _, buyer = _user(company_id, "staff", ["manage_invoices"], "Снабдител Примеров")
    assert client.get(f"/api/suppliers/{ids[mill]}/card", headers=buyer).json()["orders"] is None
    assert client.get("/api/items/reorder-plan", headers=buyer).status_code == 403

    # Its invoice comes: nothing waits any more.
    _buy(client, owner, mill, "MP-9", _day(0), 120, items=[("Брашно тип 500", 50, "кг", 2.0)], method="cash")
    assert client.get(f"/api/suppliers/{ids[mill]}/card", headers=owner).json()["orders"]["waiting"] == []
