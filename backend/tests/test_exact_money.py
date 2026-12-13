"""Money to the cent, worked out once: the hours of a shift are never rounded
before they are paid, half a cent goes up as on paper (not to the even
cent, not a binary cent down), a payslip adds up to its own net, and a net
agreed in hand is the net paid. November 2026, so the clock never matters.
Invented people only."""
import asyncio
import random

import pytest

import server
from services.money import cents, cents_that_add_up
from services.money_text import fmt_eur
from tests.test_whole_program_fixes import _company

NBSP = " "


@pytest.fixture(autouse=True)
def _no_limits(monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)


def _shift(client, owner, key, day, start, end, rate=None):
    body = {"user_id": key, "date": day, "start_time": start, "end_time": end}
    if rate is not None:
        body["hourly_rate"] = rate
    reply = client.post("/api/schedule/shifts", headers=owner, json=body)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _summary(client, owner, key, start, end):
    reply = client.get(f"/api/schedule/summary?start={start}&end={end}&user_id={key}", headers=owner)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_half_a_cent_goes_up_as_on_paper():
    # round() gives 2.67, 0.49 and 0.67 for these: a cent short each time.
    assert (cents(2.675), cents(0.495), cents(10 / 60 * 4.05)) == (2.68, 0.5, 0.68)
    assert (cents(-2.675), cents(1.005), cents(0.125), cents(20.666666666666668)) == (-2.68, 1.01, 0.13, 20.67)
    # The texts the program writes (PDFs, signals) show the same cent.
    assert (fmt_eur(0.125), fmt_eur(2.675)) == (f"0,13{NBSP}€", f"2,68{NBSP}€")
    # VAT on an invoice: 9% of 5,50 € is 0,495 € - 0,50 €, as the form shows it.
    assert server.invoice_vat_breakdown([{"quantity": 1, "unit_price": 5.5, "vat_rate": 9}])["vat_amount"] == 0.5


def test_a_shift_is_paid_for_its_exact_minutes(client):
    _, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Мария Примерова"})
    assert person.status_code == 200, person.text
    key = f"person:{person.json()['id']}"
    # 08:50-14:00 is 5 h 10 min: 5,1666... h, never 5,17 h.
    assert server._shift_hours("08:50", "14:00") == 310 / 60
    first = _shift(client, owner, key, "2026-11-02", "08:50", "14:00", rate=4)
    _shift(client, owner, key, "2026-11-03", "08:50", "14:00", rate=4.05)

    # 310 minutes at 4 € is 20,666... €: 20,67 € - not the 20,68 € of 5,17 h.
    one = _summary(client, owner, key, "2026-11-02", "2026-11-02")
    assert one["estimated_pay"] == 20.67
    assert abs(one["total_hours"] * 60 - 310) < 1e-6
    # At 4,05 € it is exactly 20,925 €: half a cent up.
    assert _summary(client, owner, key, "2026-11-03", "2026-11-03")["estimated_pay"] == 20.93
    # The two days summed as they are and rounded once: 41,591666... €.
    assert _summary(client, owner, key, "2026-11-02", "2026-11-03")["estimated_pay"] == 41.59

    # The hours worked set by hand as 7:20, as the app sends them: 7,333... h
    # at 4 € - 29,33 €; with the other day, 50,258333... - 50,26 €.
    adjusted = client.put(f"/api/schedule/shifts/{first['id']}/occurrences/2026-11-02/adjustment", headers=owner,
                          json={"actual_hours": 7 + 20 / 60, "reason": "Остана до края на инвентаризацията"})
    assert adjusted.status_code == 200, adjusted.text
    assert _summary(client, owner, key, "2026-11-02", "2026-11-02")["estimated_pay"] == 29.33
    assert _summary(client, owner, key, "2026-11-02", "2026-11-03")["estimated_pay"] == 50.26

    # Paid: that total, its days to the cent adding up to it.
    paid = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": key, "period_start": "2026-11-02", "period_end": "2026-11-03"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["amount"] == 50.26
    days = asyncio.run(server.db.expenses.find(
        {"schedule_payment_id": paid.json()["id"]}, {"_id": 0, "amount": 1, "date": 1}).to_list(10))
    assert len(days) == 2 and round(sum(d["amount"] for d in days), 2) == 50.26
    assert all(abs(d["amount"] * 100 - round(d["amount"] * 100)) < 1e-6 for d in days)


def test_the_days_add_up_to_the_total_paid(client):
    # Each day what the running total grows by: rounded each on its own,
    # three days of 20,666... € were 62,01 €, a cent over their total.
    assert cents_that_add_up([310 / 60 * 4] * 3) == [20.67, 20.66, 20.67]
    assert cents_that_add_up([310 / 60 * 4] * 5) == [20.67, 20.66, 20.67, 20.67, 20.66]
    assert cents_that_add_up([20.925, 0, 20.925]) == [20.93, 0.0, 20.92]
    assert cents_that_add_up([]) == []

    _, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Мила Примерова"})
    assert person.status_code == 200, person.text
    key = f"person:{person.json()['id']}"
    for day in ("2026-11-09", "2026-11-10", "2026-11-11"):
        _shift(client, owner, key, day, "08:50", "14:00", rate=4)
    # 15 h 30 min at 4 €: 62,00 €.
    assert _summary(client, owner, key, "2026-11-09", "2026-11-11")["estimated_pay"] == 62.0
    paid = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": key, "period_start": "2026-11-09", "period_end": "2026-11-11"})
    assert paid.status_code == 200, paid.text
    assert paid.json()["amount"] == 62.0
    days = asyncio.run(server.db.expenses.find(
        {"schedule_payment_id": paid.json()["id"]}, {"_id": 0, "amount": 1, "date": 1}).to_list(10))
    # The same days, to the cent, as the schedule and the message show them.
    assert [d["amount"] for d in sorted(days, key=lambda d: d["date"])] == [20.67, 20.66, 20.67]


def test_by_the_hour_in_hand_is_the_exact_pay_of_the_minutes(client):
    _, _, owner = _company()
    reply = client.post("/api/employees", headers=owner, json={
        "name": "Петя Почасова", "agreement_type": "hourly", "hourly_rate": 4, "hourly_basis": "net"})
    assert reply.status_code == 200, reply.text
    petya = reply.json()
    key = f"person:{petya['id']}"
    _shift(client, owner, key, "2026-11-02", "08:50", "14:00")
    _shift(client, owner, key, "2026-11-03", "08:50", "14:00")

    # 620 minutes at 4 € in hand: 41,333... - 41,33 €. With each shift's
    # hours rounded to 5,17 first it was 41,36 €.
    preview = client.post("/api/payroll/preview", headers=owner, json={
        "employee_id": petya["id"], "period_month": 11, "period_year": 2026})
    assert preview.status_code == 200, preview.text
    slip = preview.json()
    assert abs(slip["hours"] * 60 - 620) < 1e-6
    assert slip["net_amount"] == 41.33
    assert cents(slip["gross_amount"] - slip["employee_contributions"] - slip["income_tax"]) == 41.33


def test_a_payslip_adds_up_and_an_agreed_net_is_paid_exactly():
    rates = server.DEFAULT_PAYROLL_RATES
    slip = server.calculate_payroll(1234.56, "gross", rates)
    # Each part from the parts already rounded: 1234,56 - 170,12 - 106,44 is
    # 958,00 - before, each from the unrounded others, the net was 957,99.
    assert (slip["employee_contributions"], slip["income_tax"], slip["net_amount"]) == (170.12, 106.44, 958.0)
    in_hand = server.calculate_payroll(1000, "net", rates)
    assert in_hand["net_amount"] == 1000.0
    assert cents(in_hand["gross_amount"] - in_hand["employee_contributions"] - in_hand["income_tax"]) == 1000.0

    # Any pay, either way, a part of a month or with a bonus.
    rng = random.Random(7)
    for _ in range(2000):
        base = round(rng.uniform(0, 5000), 2)
        share = rng.choice([1.0, rng.uniform(0, 1)])
        kind = rng.choice(["gross", "net"])
        bonus = rng.choice([0, round(rng.uniform(0, 300), 2)])
        slip = server.calculate_payroll(base, kind, rates, bonus, 0, 0, min_income_share=share)
        assert cents(slip["gross_amount"] - slip["employee_contributions"] - slip["income_tax"]) == slip["net_amount"]
        assert all(abs(value * 100 - round(value * 100)) < 1e-6 for value in slip.values())
        if kind == "net" and not bonus:
            assert slip["net_amount"] == base
