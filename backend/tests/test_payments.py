"""Payments, as Stripe really sends them: a paid package is credited once
and only once however often its message comes or wherever the server
stopped; a newer Stripe's invoice still credits its month; monthly
auto-reload is closed to new sign-ups and a stop is never pretended, also
when an account is deleted; a custom amount starts at ten and never costs
less than a smaller one; refunds and disputes are kept for the owner of the
program. Invented data only - no real Stripe is reached."""
import asyncio
import json
import uuid

import pytest
import stripe

import server
from routers import scan_credits as scan_credits_router
from services import scan_credit_service as credits_module

from .test_operator import _company, _person

svc = server.scan_credit_service


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def stripe_on(client, monkeypatch):
    """Billing switched on, Stripe's signature check standing in: the
    payload is the event itself."""
    monkeypatch.setattr(server.limiter, "enabled", False)
    monkeypatch.setattr(server, "BILLING_ENABLED", True)
    monkeypatch.setattr(scan_credits_router, "BILLING_ENABLED", True)
    monkeypatch.setattr(scan_credits_router, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(stripe.Webhook, "construct_event", staticmethod(lambda payload, sig, secret: json.loads(payload)))
    yield
    client.cookies.clear()


def _send(client, event: dict):
    return client.post("/api/webhooks/stripe", content=json.dumps(event), headers={"stripe-signature": "t=1,v1=x"})


def _package_event(company_id: str, user_id: str, event_id: str, session_id: str, payment_intent: str) -> dict:
    return {
        "id": event_id, "type": "checkout.session.completed",
        "data": {"object": {
            "id": session_id, "payment_intent": payment_intent,
            "metadata": {
                "scope_id": company_id, "company_id": company_id, "user_id": user_id, "user_name": "Тест",
                "purchase_type": "package", "package_id": "small", "scans": "10", "price_eur": "2.5",
            },
        }},
    }


def _purchased(company_id: str) -> int:
    return _run(svc.get_balance_summary(company_id, ""))["purchased_balance"]


def _purchases(company_id: str) -> list:
    return _run(server.db.scan_transactions.find({"scope_id": company_id, "type": "purchase"}, {"_id": 0}).to_list(50))


def _owner():
    company_id = _run(_company("Плащания Проба ООД"))
    return company_id, _run(_person(company_id))


def test_a_paid_package_is_credited_once_however_often_stripe_sends_it(client):
    company_id, owner = _owner()
    event = _package_event(company_id, owner["user_id"], f"evt_{uuid.uuid4().hex}", f"cs_{uuid.uuid4().hex}", "pi_once")

    assert _send(client, event).json() == {"status": "ok"}
    assert _purchased(company_id) == 10
    # The same event again, and the same payment under another event.
    assert _send(client, event).json() == {"status": "already_processed"}
    again = {**event, "id": f"evt_{uuid.uuid4().hex}"}
    assert _send(client, again).json() == {"status": "ok"}
    assert _purchased(company_id) == 10
    lines = _purchases(company_id)
    assert len(lines) == 1 and lines[0]["delta"] == 10 and lines[0]["payment_intent"] == "pi_once"


def test_a_payment_stopped_halfway_is_finished_by_stripes_next_try(client, monkeypatch):
    company_id, owner = _owner()
    event = _package_event(company_id, owner["user_id"], f"evt_{uuid.uuid4().hex}", f"cs_{uuid.uuid4().hex}", "pi_half")
    real_mark = svc.mark_webhook_event_processed
    calls = {"n": 0}

    async def stops_once(event_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("the server stopped here")
        return await real_mark(event_id)

    monkeypatch.setattr(svc, "mark_webhook_event_processed", stops_once)
    with pytest.raises(RuntimeError):
        _send(client, event)
    # Credited, but not marked as handled: Stripe tries again.
    assert _purchased(company_id) == 10
    assert _send(client, event).json() == {"status": "ok"}
    assert _send(client, event).json() == {"status": "already_processed"}
    assert _purchased(company_id) == 10 and len(_purchases(company_id)) == 1


def test_a_newer_stripes_invoice_still_credits_its_month(client):
    company_id, owner = _owner()
    subscription = f"sub_{uuid.uuid4().hex}"
    _run(svc.get_or_create_balance(company_id, ""))
    _run(server.db.scan_balances.update_one({"_id": company_id}, {"$set": {
        "auto_reload_enabled": True, "auto_reload_package_id": "small", "auto_reload_subscription_id": subscription}}))
    invoice = {"id": f"evt_{uuid.uuid4().hex}", "type": "invoice.payment_succeeded", "data": {"object": {
        "id": f"in_{uuid.uuid4().hex}", "payment_intent": "pi_month",
        "parent": {"subscription_details": {"subscription": subscription}},
    }}}
    assert _send(client, invoice).json() == {"status": "ok"}
    assert _purchased(company_id) == 10


def test_auto_reload_is_closed_to_new_sign_ups_and_a_stop_is_never_pretended(client, monkeypatch):
    company_id, owner = _owner()
    started = client.post("/api/scan-credits/auto-reload", headers=owner["headers"], json={"enabled": True, "package_id": "small"})
    assert started.status_code == 410 and started.json()["detail"] == scan_credits_router.AUTO_RELOAD_PAUSED

    # One that runs already: a stop Stripe did not take is said, not shown as done.
    _run(svc.set_auto_reload(company_id, owner["user_id"], enabled=True, package_id="small", subscription_id="sub_running"))
    stripe_down = {"on": True}

    def cancel(subscription_id):
        if stripe_down["on"]:
            raise stripe.error.StripeError("Stripe did not answer")
        return {"id": subscription_id, "status": "canceled"}

    monkeypatch.setattr(stripe.Subscription, "cancel", staticmethod(cancel))
    refused = client.post("/api/scan-credits/auto-reload", headers=owner["headers"], json={"enabled": False})
    assert refused.status_code == 502 and refused.json()["detail"] == scan_credits_router.AUTO_RELOAD_NOT_STOPPED
    assert _run(svc.get_balance_summary(company_id, ""))["auto_reload_enabled"] is True
    stripe_down["on"] = False
    stopped = client.post("/api/scan-credits/auto-reload", headers=owner["headers"], json={"enabled": False})
    assert stopped.status_code == 200 and stopped.json() == {"auto_reload_enabled": False}


def test_deleting_the_account_stops_a_running_auto_reload_first(client, monkeypatch):
    from routers import auth as auth_router

    company_id, owner = _owner()
    _run(svc.set_auto_reload(company_id, owner["user_id"], enabled=True, package_id="small", subscription_id="sub_gone"))
    cancelled = []
    stripe_down = {"on": True}

    def cancel(subscription_id):
        if stripe_down["on"]:
            raise stripe.error.StripeError("Stripe did not answer")
        cancelled.append(subscription_id)
        return {"id": subscription_id}

    monkeypatch.setattr(stripe.Subscription, "cancel", staticmethod(cancel))
    kept = client.post("/api/auth/delete-account", headers=owner["headers"], json={})
    assert kept.status_code == 502 and kept.json()["detail"] == auth_router.AUTO_RELOAD_NOT_STOPPED_ON_DELETE
    assert _run(server.db.users.find_one({"user_id": owner["user_id"]})) is not None

    stripe_down["on"] = False
    assert client.post("/api/auth/delete-account", headers=owner["headers"], json={}).status_code == 200
    assert cancelled == ["sub_gone"]
    assert _run(server.db.users.find_one({"user_id": owner["user_id"]})) is None
    assert _run(svc.get_balance_summary(company_id, ""))["auto_reload_enabled"] is False


def test_a_custom_amount_starts_at_ten_and_never_costs_less_than_a_smaller_one(client):
    price = credits_module.custom_price_eur
    assert credits_module.CUSTOM_MIN_SCANS == 10
    prices = [price(q) for q in range(10, 1001)]
    assert all(later >= earlier for earlier, later in zip(prices, prices[1:]))
    # At each package's size, the custom amount is the package's price.
    for package_id, package in credits_module.SCAN_PACKAGES.items():
        assert price(credits_module.package_total_scans(package_id)) == package["price_eur"]
    assert (price(11), price(51), price(151)) == (2.5, 11.0, 30.0)

    _, owner = _owner()
    too_few = client.post("/api/scan-credits/purchase/custom", headers=owner["headers"], json={"quantity": 9})
    assert too_few.status_code == 422


def test_refunds_and_disputes_are_kept_for_the_owner_of_the_program(client):
    company_id, owner = _owner()
    _send(client, _package_event(company_id, owner["user_id"], f"evt_{uuid.uuid4().hex}", f"cs_{uuid.uuid4().hex}", "pi_back"))

    def refunded(cents):
        return {"id": f"evt_{uuid.uuid4().hex}", "type": "charge.refunded", "data": {"object": {
            "id": "ch_back", "payment_intent": "pi_back", "amount": 250, "amount_refunded": cents}}}

    # Refunded in two parts: the line follows the total, and a part settled
    # already is to be settled again once more is refunded.
    assert _send(client, refunded(100)).json() == {"status": "ok"}
    _run(server.db.billing_events.update_one({"stripe_id": "ch_back"}, {"$set": {"settled": True}}))
    assert _send(client, refunded(250)).json() == {"status": "ok"}
    # A late copy of the first part takes nothing back.
    assert _send(client, refunded(100)).json() == {"status": "ok"}
    dispute = {"id": f"evt_{uuid.uuid4().hex}", "type": "charge.dispute.created", "data": {"object": {
        "id": "dp_back", "charge": "ch_back", "payment_intent": "pi_back", "amount": 250, "status": "needs_response"}}}
    assert _send(client, dispute).json() == {"status": "ok"}
    closed = {**dispute, "id": f"evt_{uuid.uuid4().hex}", "type": "charge.dispute.closed"}
    closed["data"] = {"object": {**dispute["data"]["object"], "status": "won"}}
    assert _send(client, closed).json() == {"status": "ok"}

    kept = _run(server.db.billing_events.find({"payment_intent": "pi_back"}, {"_id": 0}).to_list(10))
    assert sorted(e["kind"] for e in kept) == ["dispute", "refund"]
    refund_row = next(e for e in kept if e["kind"] == "refund")
    assert refund_row["company_id"] == company_id and refund_row["amount_eur"] == 2.5
    assert refund_row["delta"] == 10 and refund_row["settled"] is False
    assert next(e for e in kept if e["kind"] == "dispute")["outcome"] == "won"
    # The credits stay until the owner of the program settles it.
    assert _purchased(company_id) == 10
