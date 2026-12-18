"""A price alert from start to finish, as the owner gets it: invoices scanned
over time, the price up past the threshold with a real monthly cost - an
alert in the app and a notification to the phone of whoever handles the
invoices. An owner whose stored list of rights is empty (an older account:
the app works the rights out from the role) is reached too - the
notification used to look only at the stored list.

Invented supplier, item and prices."""
import asyncio
import uuid

import server
from services import push_service
from tests.test_whole_program_fixes import _company


def _buy(client, owner, day, price, qty=20.0, supplier="Месокомбинат Проба"):
    net = round(qty * price, 2)
    reply = client.post("/api/invoices", headers=owner, json={
        "supplier": supplier, "invoice_number": uuid.uuid4().hex[:8], "date": day,
        "amount_without_vat": net, "vat_amount": round(net * 0.2, 2), "total_amount": round(net * 1.2, 2),
        "payment_method": "cash",
        "items": [{"name": "Пилешко филе", "quantity": qty, "unit": "кг", "unit_price": price, "total_price": net}],
    })
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_a_price_rise_reaches_the_app_and_the_phone(client, monkeypatch):
    company_id, owner_id, owner = _company()
    # An older account: no rights stored - the owner's come from the role.
    asyncio.run(server.db.users.update_one({"user_id": owner_id}, {"$set": {"permissions": []}}))
    sent = []

    async def capture(db, user_ids, title, body, data=None):
        sent.append({"to": list(user_ids), "title": title, "body": body})

    monkeypatch.setattr(push_service, "send_to_users", capture)

    _buy(client, owner, "2026-10-01", 8.0)
    _buy(client, owner, "2026-10-08", 8.0)
    _buy(client, owner, "2026-10-15", 8.0)
    assert client.get("/api/items/price-alerts", headers=owner).json()["total"] == 0 and sent == []

    # +15% on 20 kg a week: well past 10% and 10 EUR a month.
    rise = _buy(client, owner, "2026-10-22", 9.2)
    alerts = client.get("/api/items/price-alerts", headers=owner).json()
    assert alerts["total"] == 1
    alert = alerts["alerts"][0]
    assert alert["kind"] == "price_change" and alert["invoice_id"] == rise["id"]
    assert alert["change_percent"] == 15.0 and alert["monthly_impact"] >= 10
    assert len(sent) == 1 and sent[0]["to"] == [owner_id]
    assert "Пилешко филе" in sent[0]["body"] or "пилешко филе" in sent[0]["body"]

    # The same new price again is the same event: no second alert.
    _buy(client, owner, "2026-10-29", 9.2)
    assert client.get("/api/items/price-alerts", headers=owner).json()["total"] == 1 and len(sent) == 1


def test_a_small_move_is_no_alert(client):
    _, _, owner = _company()
    _buy(client, owner, "2026-10-01", 8.0)
    _buy(client, owner, "2026-10-08", 8.0)
    # +5%: under the 10% threshold.
    _buy(client, owner, "2026-10-15", 8.4)
    assert client.get("/api/items/price-alerts", headers=owner).json()["total"] == 0


def test_a_rise_that_costs_little_a_month_is_no_alert(client):
    _, _, owner = _company()
    # Half a kilo a week: +12% is about 2 EUR a month - under the 10 EUR.
    for day in ("2026-10-01", "2026-10-08", "2026-10-15"):
        _buy(client, owner, day, 8.0, qty=0.5)
    _buy(client, owner, "2026-10-22", 8.96, qty=0.5)
    assert client.get("/api/items/price-alerts", headers=owner).json()["total"] == 0
