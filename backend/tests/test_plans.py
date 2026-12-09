"""The founders' plan after the pilot and read-only without one: the offer
as the pilot agreement puts it (3 or 12 months at once, 12 at most at the
founders' price, open until a year after the pilot), a payment counted once
from Stripe's own message, read-only only once the owner of the program
switches it on - and then everything seen, nothing new put in, no AI - and
the panel's founders, payments and refunds. Invented data only; no real
Stripe is reached."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import stripe
from fastapi import HTTPException

import server
from routers import plans as plans_router
from routers import scan_credits as scan_credits_router
from services import ai_pause, pilot, plans

from .test_operator import _company, _person


def _run(coro):
    return asyncio.run(coro)


def _now():
    # Whole seconds: the database keeps a moment to the millisecond.
    return datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture(autouse=True)
def _clean(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)

    def clear():
        _run(server.db.app_settings.delete_many({"_id": plans.READ_ONLY_SETTINGS_ID}))
        _run(server.db.pilot_members.delete_many({}))
        _run(server.db.company_plans.delete_many({}))
        _run(server.db.plan_purchases.delete_many({}))
        _run(server.db.billing_events.delete_many({"payment_intent": {"$regex": "^pi_plan_"}}))
        client.cookies.clear()

    clear()
    yield
    clear()


@pytest.fixture
def stripe_on(monkeypatch):
    """Payments switched on; Stripe's checkout and signature stand in."""
    made = []

    def create(**kwargs):
        made.append(kwargs)
        return SimpleNamespace(url=f"https://checkout.stripe.test/{len(made)}", id=f"cs_{uuid.uuid4().hex}")

    monkeypatch.setattr(server, "BILLING_ENABLED", True)
    monkeypatch.setattr(scan_credits_router, "BILLING_ENABLED", True)
    monkeypatch.setattr(scan_credits_router, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(stripe.checkout.Session, "create", staticmethod(create))
    monkeypatch.setattr(stripe.Webhook, "construct_event", staticmethod(lambda payload, sig, secret: json.loads(payload)))
    return made


@pytest.fixture
def operator(monkeypatch):
    person = _run(_person(_run(_company("Планове Оператор ООД")), second_step=True))
    monkeypatch.setattr(server, "ADMIN_EMAIL", person["email"])
    return person


def _pilot_company(name: str, until: datetime) -> tuple:
    """A pilot company whose pilot ends at `until`, and its owner."""
    company_id = _run(_company(name))
    joined = pilot.months_later(until, -pilot.PILOT_MONTHS)
    _run(server.db.pilot_members.insert_one({
        "company_id": company_id, "code_id": "code_test", "code": "PTESTKOD", "channel": "Счетоводител Петрова",
        "joined_at": joined, "until": until, "agreement": {"version": pilot.AGREEMENT_VERSION, "accepted_at": joined},
    }))
    _run(server.scan_credit_service.set_monthly(company_id, pilot.PILOT_CREDITS, "Пилот", "Фактура+"))
    return company_id, _run(_person(company_id))


def _paid(client, company_id: str, owner: dict, months: int, session_id: str = None, event_id: str = None) -> dict:
    """Stripe's message that the founders' plan was paid."""
    event = {
        "id": event_id or f"evt_{uuid.uuid4().hex}", "type": "checkout.session.completed",
        "data": {"object": {
            "id": session_id or f"cs_{uuid.uuid4().hex}", "payment_intent": f"pi_plan_{uuid.uuid4().hex[:10]}",
            "metadata": {"company_id": company_id, "user_id": owner["user_id"], "user_name": "Тест",
                         "purchase_type": "founder", "months": str(months),
                         "price_eur": str(plans.founder_price_eur(months))},
        }},
    }
    reply = client.post("/api/webhooks/stripe", content=json.dumps(event), headers={"stripe-signature": "t=1,v1=x"})
    assert reply.status_code == 200, reply.text
    return event


def _plan(company_id: str) -> dict:
    return _run(server.db.company_plans.find_one({"company_id": company_id}, {"_id": 0})) or {}


def test_the_founders_offer_as_the_pilot_agreement_puts_it(client):
    until = _now() + timedelta(days=20, hours=1)
    company_id, owner = _pilot_company("Основател Проба ООД", until)
    status = client.get("/api/plans/status", headers=owner["headers"]).json()
    assert status["in_pilot"] is True and status["pilot_days_left"] == 20
    assert status["lapsed"] is False and status["read_only"] is False and status["plan"] is None
    assert status["can_buy"] is True and status["billing"] is False
    offer = status["founder"]
    assert offer["open"] is True and offer["price_eur"] == 5.90 and offer["credits"] == 80
    assert offer["options"] == [{"months": 3, "price_eur": 17.70}, {"months": 12, "price_eur": 70.80}]

    # A company outside the pilot has no founders' offer.
    other_id = _run(_company("Извън Пилота ООД"))
    other = _run(_person(other_id))
    outside = client.get("/api/plans/status", headers=other["headers"]).json()
    assert outside["in_pilot"] is False and outside["founder"]["open"] is False and outside["founder"]["options"] == []


def test_the_founders_checkout_is_paid_at_once_and_only_while_open(client, stripe_on):
    until = _now() + timedelta(days=10)
    company_id, owner = _pilot_company("Плаща Наведнъж ООД", until)

    reply = client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 3})
    assert reply.status_code == 200 and reply.json()["checkout_url"].startswith("https://checkout.stripe.test/")
    made = stripe_on[-1]
    assert made["mode"] == "payment" and "subscription_data" not in made
    assert made["line_items"][0]["price_data"]["unit_amount"] == 1770
    assert made["metadata"]["purchase_type"] == "founder" and made["metadata"]["months"] == "3"
    assert made["metadata"]["company_id"] == company_id
    assert client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 6}).status_code == 422

    staff = _run(_person(company_id, role="staff"))
    assert client.post("/api/plans/founder/checkout", headers=staff["headers"], json={"months": 3}).status_code == 403

    outsider = _run(_person(_run(_company("Не Е В Пилота ООД"))))
    refused = client.post("/api/plans/founder/checkout", headers=outsider["headers"], json={"months": 3})
    assert refused.status_code == 403 and refused.json()["detail"] == plans.FOUNDER_ONLY_PILOT

    # Three months bought: twelve more would pass the founders' twelve.
    _paid(client, company_id, owner, 3)
    too_long = client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 12})
    assert too_long.status_code == 409 and too_long.json()["detail"] == plans.FOUNDER_TOO_LONG
    assert client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 3}).status_code == 200

    # A year after the pilot the offer is closed.
    late_id, late_owner = _pilot_company("Закъсня ООД", _now() - timedelta(days=370))
    closed = client.post("/api/plans/founder/checkout", headers=late_owner["headers"], json={"months": 3})
    assert closed.status_code == 409 and closed.json()["detail"] == plans.FOUNDER_CLOSED


def test_payments_closed_say_so(client):
    _, owner = _pilot_company("Без Плащания ООД", _now() + timedelta(days=5))
    reply = client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 3})
    assert reply.status_code == 503 and reply.json()["detail"] == plans_router.PAYMENTS_CLOSED


def test_a_founders_payment_counts_once_from_the_pilots_end(client, stripe_on):
    until = _now() + timedelta(days=12)
    company_id, owner = _pilot_company("Брои Веднъж ООД", until)
    assert _run(ai_pause.is_trial(server.db, company_id)) is True

    event = _paid(client, company_id, owner, 3)
    plan = _plan(company_id)
    first_until = pilot.months_later(until, 3)
    assert plans._utc(plan["paid_until"]) == first_until and plan["months_bought"] == 3
    member = _run(server.db.pilot_members.find_one({"company_id": company_id}))
    assert member["founder"] is True
    # A founder is no longer a trial company, and keeps 80 credits a month.
    assert _run(ai_pause.is_trial(server.db, company_id)) is False
    balance = _run(server.db.scan_balances.find_one({"_id": company_id}))
    assert balance["monthly_free"] == 80

    # The same message again, and the same payment under another message.
    again = client.post("/api/webhooks/stripe", content=json.dumps(event), headers={"stripe-signature": "x"})
    assert again.json() == {"status": "already_processed"}
    _paid(client, company_id, owner, 3, session_id=event["data"]["object"]["id"])
    assert plans._utc(_plan(company_id)["paid_until"]) == first_until and _plan(company_id)["months_bought"] == 3
    assert _run(server.db.plan_purchases.count_documents({"company_id": company_id})) == 1

    # Another payment goes on from where the paid months end.
    _paid(client, company_id, owner, 3)
    assert plans._utc(_plan(company_id)["paid_until"]) == pilot.months_later(first_until, 3)
    assert _plan(company_id)["months_bought"] == 6

    # Bought once the pilot is over, the months start from the payment.
    late_id, late_owner = _pilot_company("След Пилота ООД", _now() - timedelta(days=20))
    before = _now()
    _paid(client, late_id, late_owner, 12)
    paid_until = plans._utc(_plan(late_id)["paid_until"])
    assert pilot.months_later(before, 12) <= paid_until <= pilot.months_later(_now() + timedelta(seconds=1), 12)


def test_read_only_after_the_pilot_waits_for_the_switch(client, stripe_on, operator):
    company_id, owner = _pilot_company("Само Четене ООД", _now() - timedelta(days=1))
    customer = {"name": "Клиент Проба"}

    # Off: the pilot is over, and the company goes on as in the pilot.
    assert client.post("/api/customers", headers=owner["headers"], json=customer).status_code == 200
    status = client.get("/api/plans/status", headers=owner["headers"]).json()
    assert status["lapsed"] is True and status["read_only"] is False

    switched = client.put("/api/operator/pilot/plans", headers=operator["headers"], json={"read_only_after_pilot": True})
    assert switched.status_code == 200 and switched.json() == {"read_only_after_pilot": True}
    refused = client.post("/api/customers", headers=owner["headers"], json=customer)
    assert refused.status_code == 423
    assert refused.json()["detail"] == {"code": "read_only", "message": plans.READ_ONLY}
    # Everything is still seen; the person's own account and choosing a plan stay open.
    assert client.get("/api/customers", headers=owner["headers"]).status_code == 200
    assert client.get("/api/plans/status", headers=owner["headers"]).json()["read_only"] is True
    assert client.post("/api/plans/founder/checkout", headers=owner["headers"], json={"months": 12}).status_code == 200
    assert client.put("/api/auth/me/theme", headers=owner["headers"], json={"theme": "dawn"}).status_code != 423
    # No AI either.
    user = server.User(**server.sanitize_user(_run(server.db.users.find_one({"user_id": owner["user_id"]}, {"_id": 0}))))
    with pytest.raises(HTTPException) as no_ai:
        _run(server.take_ai_credit(company_id, user, "scan"))
    assert no_ai.value.status_code == 423

    # A company outside the pilot is never read-only here.
    other = _run(_person(_run(_company("Обикновена Фирма ООД"))))
    assert client.post("/api/customers", headers=other["headers"], json=customer).status_code == 200

    # With the founders' plan it goes on from where it stopped.
    _paid(client, company_id, owner, 3)
    assert client.post("/api/customers", headers=owner["headers"], json={"name": "Клиент Втори"}).status_code == 200
    assert client.get("/api/plans/status", headers=owner["headers"]).json()["read_only"] is False

    # Only the owner of the program turns it on or off.
    assert client.put("/api/operator/pilot/plans", headers=owner["headers"], json={"read_only_after_pilot": False}).status_code in (401, 403, 404)


def test_the_panel_shows_founders_payments_and_refunds(client, stripe_on, operator):
    ended_id, ended_owner = _pilot_company("Стана Основател ООД", _now() - timedelta(days=3))
    _pilot_company("Още В Пилота ООД", _now() + timedelta(days=30))
    lapsed_id, _ = _pilot_company("Без План ООД", _now() - timedelta(days=5))
    event = _paid(client, ended_id, ended_owner, 3)

    report = client.get("/api/operator/pilot", headers=operator["headers"]).json()
    assert report["plans"] == {"read_only_after_pilot": False, "founders": 1, "ended": 2, "lapsed": 1}
    founders = next(t for t in report["thresholds"] if t["key"] == "founders")
    assert founders["value"] == 0.5 and founders["basis"] == 2 and founders["status"] == "green"
    assert report["funnel"]["total"]["founders"] == 1
    row = next(r for r in report["companies"] if r["company_id"] == ended_id)
    assert row["founder"] is True and row["paid_until"]
    bought = report["payments"]["purchases"]
    assert [(p["name"], p["months"], p["price_eur"]) for p in bought] == [("Стана Основател ООД", 3, 17.7)]

    # The first paid month back, by hand from Stripe: kept to settle here.
    refund = {"id": f"evt_{uuid.uuid4().hex}", "type": "charge.refunded", "data": {"object": {
        "id": f"ch_{uuid.uuid4().hex[:10]}", "payment_intent": event["data"]["object"]["payment_intent"],
        "amount": 1770, "amount_refunded": 590}}}
    client.post("/api/webhooks/stripe", content=json.dumps(refund), headers={"stripe-signature": "x"})
    events = client.get("/api/operator/pilot", headers=operator["headers"]).json()["payments"]["events"]
    line = next(e for e in events if e["kind"] == "refund")
    assert line["name"] == "Стана Основател ООД" and line["amount_eur"] == 5.9 and line["settled"] is False
    assert line["description"] == "План „Основател“, 3 месеца"
    settled = client.put(f"/api/operator/pilot/billing-events/{line['id']}", headers=operator["headers"], json={"settled": True})
    assert settled.status_code == 200 and settled.json() == {"id": line["id"], "settled": True}
    missing = client.put("/api/operator/pilot/billing-events/nyama", headers=operator["headers"], json={"settled": True})
    assert missing.status_code == 404 and missing.json()["detail"] == "Плащането не е намерено."
    assert lapsed_id
