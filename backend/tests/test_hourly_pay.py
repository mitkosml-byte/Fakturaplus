"""Pay by the hour on the payroll: the rate on the person's card, gross or
in hand; every shift without a rate of its own takes it; the month's pay is
worked out from the hours in the schedule (or the hours given), with the
contributions and the tax as for a salary - the minimum insurance income in
proportion to a full-time month - and it is paid once, through the payroll,
never again by the schedule. A month in the past, so the clock never
matters. Invented people only."""
import asyncio

import pytest

import server
from tests.test_whole_program_fixes import _company, _user

NOVEMBER = ("2026-11-02", "2026-11-03", "2026-11-04")


@pytest.fixture(autouse=True)
def _no_limits(monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)


def _person(client, owner, **pay):
    reply = client.post("/api/employees", headers=owner, json={"name": pay.pop("name"), **pay})
    assert reply.status_code == 200, reply.text
    return reply.json()


def _shift(client, owner, key, day, rate=None):
    body = {"user_id": key, "date": day, "start_time": "09:00", "end_time": "17:00"}
    if rate is not None:
        body["hourly_rate"] = rate
    assert client.post("/api/schedule/shifts", headers=owner, json=body).status_code == 200


def _expected(gross_or_net, basis, hours, year=2026, month=11):
    rates = asyncio.run(server.get_payroll_rates_dict(None, year, month))
    return server.calculate_payroll(gross_or_net, basis, rates, min_income_share=hours / server.full_time_hours(year, month))


def test_by_the_hour_from_the_schedule_with_contributions(client):
    company_id, _, owner = _company()
    ivan = _person(client, owner, name="Иван Почасов", agreement_type="hourly", hourly_rate=10)
    assert (ivan["agreement_type"], ivan["hourly_rate"], ivan["base_salary"], ivan["hourly_basis"]) == ("hourly", 10, 0, "gross")
    key = f"person:{ivan['id']}"
    for day in NOVEMBER:
        _shift(client, owner, key, day)
    _shift(client, owner, key, "2026-11-05", rate=15)   # a day at its own rate

    # The shifts take the card's rate; one keeps its own.
    seen = client.get(f"/api/schedule/shifts?start=2026-11-01&end=2026-11-30&user_id={key}", headers=owner).json()["occurrences"]
    assert sorted((o["hourly_rate"], o["rate_from_card"], o["on_payroll"]) for o in seen) == [
        (10, True, True), (10, True, True), (10, True, True), (15, False, True)]

    # The month from the schedule: 24 h at 10 and 8 h at 15, gross.
    preview = client.post("/api/payroll/preview", headers=owner, json={
        "employee_id": ivan["id"], "period_month": 11, "period_year": 2026}).json()
    expected = _expected(360, "gross", 32)
    assert (preview["hours"], preview["hourly_rate"], preview["gross_amount"]) == (32, 10, 360)
    assert {k: preview[k] for k in expected} == expected
    # Insured on what was earned, not on a whole month's minimum.
    assert preview["insurance_base"] == 360

    # Hours given by hand: at the card's rate.
    by_hand = client.post("/api/payroll/preview", headers=owner, json={
        "employee_id": ivan["id"], "period_month": 11, "period_year": 2026, "hours": 40}).json()
    assert (by_hand["hours"], by_hand["gross_amount"], by_hand["insurance_base"]) == (40, 400, 400)

    # Kept once; the schedule does not pay these hours again.
    entry = client.post("/api/payroll", headers=owner, json={"employee_id": ivan["id"], "period_month": 11, "period_year": 2026})
    assert entry.status_code == 200, entry.text
    assert (entry.json()["agreement_type"], entry.json()["hours"], entry.json()["gross_amount"]) == ("hourly", 32, 360)
    assert client.post("/api/payroll", headers=owner, json={
        "employee_id": ivan["id"], "period_month": 11, "period_year": 2026}).status_code == 409
    paid = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": key, "period_start": "2026-11-01", "period_end": "2026-11-30"})
    assert paid.status_code == 409
    # The schedule's own numbers: the hours, the pay as the payroll's
    # estimate for whoever keeps the payroll - never to be marked paid here.
    summary = client.get(f"/api/schedule/summary?start=2026-11-01&end=2026-11-30&user_id={key}", headers=owner).json()
    assert (summary["total_hours"], summary["estimated_pay"], summary["on_payroll"]) == (32, 360, True)
    _, planner = _user(company_id, "manager", ["manage_budget"], "Планиращ Примеров")
    seen_by_planner = client.get(f"/api/schedule/summary?start=2026-11-01&end=2026-11-30&user_id={key}", headers=planner).json()
    assert (seen_by_planner["total_hours"], seen_by_planner["estimated_pay"]) == (32, 0)


def test_in_hand_rate_and_the_month_expected(client):
    company_id, _, owner = _company()
    mila = _person(client, owner, name="Мила Почасова", agreement_type="hourly", hourly_rate=8, hourly_basis="net")
    for day in NOVEMBER:
        _shift(client, owner, f"person:{mila['id']}", day)

    # 24 h at 8 in hand: the gross worked back from 192.
    preview = client.post("/api/payroll/preview", headers=owner, json={
        "employee_id": mila["id"], "period_month": 11, "period_year": 2026}).json()
    assert preview["hours"] == 24 and preview["hourly_basis"] == "net"
    assert abs(preview["net_amount"] - 192) <= 0.01
    assert preview == {**_expected(192, "net", 24), "hours": 24, "hourly_rate": 8, "hourly_basis": "net"}

    # Before its entry, the month's payroll expects it (cash flow, forecast).
    scope = asyncio.run(server.company_data_scope(company_id))
    month = asyncio.run(server.month_payroll(company_id, scope, 2026, 11))
    assert month["expected"] == preview["total_employer_cost"]

    # The pay run pays it through the payroll, the hours from the schedule.
    batch = client.post("/api/pay-run/batch", headers=owner, json={
        "payroll_entries": [{"employee_id": mila["id"], "period_month": 11, "period_year": 2026}]}).json()
    assert batch["results"][0]["success"] and batch["results"][0]["amount"] == preview["total_employer_cost"]


def test_the_rate_is_needed_kept_apart_from_a_salary_and_seen_by_payroll_only(client):
    company_id, _, owner = _company()
    assert client.post("/api/employees", headers=owner, json={"name": "Без Ставка", "agreement_type": "hourly"}).status_code == 400
    petar = _person(client, owner, name="Петър Месечен", base_salary=1500)

    # Monthly to hourly: no salary left; and back: no rate left.
    to_hourly = client.put(f"/api/employees/{petar['id']}", headers=owner, json={"agreement_type": "hourly", "hourly_rate": 12})
    assert (to_hourly.json()["base_salary"], to_hourly.json()["hourly_rate"]) == (0, 12)
    back = client.put(f"/api/employees/{petar['id']}", headers=owner, json={"agreement_type": "gross", "base_salary": 1600})
    assert (back.json()["base_salary"], back.json()["hourly_rate"]) == (1600, None)
    assert client.put(f"/api/employees/{petar['id']}", headers=owner, json={"agreement_type": "hourly"}).status_code == 400

    # No hours this month: nothing to keep - unless they are given.
    client.put(f"/api/employees/{petar['id']}", headers=owner, json={"agreement_type": "hourly", "hourly_rate": 12})
    assert client.post("/api/payroll", headers=owner, json={
        "employee_id": petar["id"], "period_month": 11, "period_year": 2026}).status_code == 400
    given = client.post("/api/payroll", headers=owner, json={
        "employee_id": petar["id"], "period_month": 11, "period_year": 2026, "hours": 10})
    assert given.status_code == 200 and given.json()["gross_amount"] == 120

    # Whoever keeps the schedule but not the payroll: the shift's own rate,
    # never the card's.
    _shift(client, owner, f"person:{petar['id']}", "2026-11-02")
    _shift(client, owner, f"person:{petar['id']}", "2026-11-03", rate=20)
    _, planner = _user(company_id, "manager", ["manage_budget"], "Планиращ Примеров")
    seen = client.get("/api/schedule/shifts?start=2026-11-01&end=2026-11-30", headers=planner).json()["occurrences"]
    assert sorted(o["hourly_rate"] or 0 for o in seen) == [0, 20]
    team = client.get("/api/employees", headers=planner).json()
    assert all(person["hourly_rate"] is None for person in team)
