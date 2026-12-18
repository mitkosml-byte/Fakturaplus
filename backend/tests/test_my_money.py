"""„Моите пари“: each person's own money - the period from pay to pay, what is
free until the next pay and per day, the envelopes, the goals and the
yearly costs, with the numbers the work already knows (the pay day, one's
own shifts and leave; the pay only when the owner allows it). And the wall
around it: sealed in the database, nobody else reads it, it is not in the
company's copy, it stays when the person leaves, and goes with the account.
Invented people only."""
import asyncio
import json

import pytest
from datetime import date, datetime, timedelta, timezone

import server
from routers import my_money as my_money_router
from services import my_money as mm
from services import my_money_crypto as vault
from services import people
from tests.conftest import pin_business_day
from tests.test_whole_program_fixes import _company, _user

DAY = date(2031, 3, 20)


def test_the_period_runs_from_pay_to_pay_and_a_short_month_ends_on_its_last_day():
    assert mm.pay_cycle(date(2026, 12, 10), 10) == (date(2026, 12, 10), date(2027, 1, 9))
    assert mm.pay_cycle(date(2026, 12, 9), 10) == (date(2026, 11, 10), date(2026, 12, 9))
    assert mm.pay_cycle(date(2027, 2, 27), 31) == (date(2027, 1, 31), date(2027, 2, 27))
    assert mm.pay_cycle(date(2027, 2, 28), 31) == (date(2027, 2, 28), date(2027, 3, 30))
    assert mm.pay_cycle(date(2026, 12, 10), None) == (date(2026, 12, 1), date(2026, 12, 31))
    assert mm.cycle_before(date(2026, 12, 10), 10) == (date(2026, 11, 10), date(2026, 12, 9))


def _plan():
    plan = mm.default_plan()
    plan.update(income=1200, envelopes=[
        {"key": "food", "kind": "daily", "limit": 300}, {"key": "bills", "kind": "bills", "limit": 250},
        {"key": "me", "kind": "daily", "limit": 100},
    ], yearly=[{"key": "christmas", "amount": 240, "month": 12}],
        goals=[{"id": "cushion", "kind": "cushion", "name": None, "target": 1200, "monthly": 80}])
    return plan


ENTRIES = [
    {"kind": "spend", "envelope": "food", "amount": 120}, {"kind": "spend", "envelope": "bills", "amount": 250},
    {"kind": "spend", "envelope": "me", "amount": 30}, {"kind": "income", "amount": 50},
    {"kind": "save", "goal": "cushion", "amount": 80},
]


def test_what_is_free_until_the_pay_per_day_and_the_pace():
    start, end = date(2026, 12, 10), date(2027, 1, 9)
    summary = mm.summarize(_plan(), ENTRIES, start, end, date(2026, 12, 20))
    # 1200 pay + 50 tips - 100 set aside (20 for Christmas, 80 the cushion)
    # - 250 bills - 150 spent = 750, over the 21 days left.
    assert (summary["income"], summary["set_aside"], summary["bills"], summary["spent"]) == (1250, 100, 250, 150)
    assert summary["left"] == 750 and summary["per_day"] == 35.71 and summary["days_left"] == 21
    assert summary["pace"] == "slow"
    food = next(e for e in summary["envelopes"] if e["key"] == "food")
    assert (food["limit"], food["spent"], food["left"]) == (300, 120, 180)

    # What last period's envelopes did not use is still there - only when it was kept track of.
    carried = mm.summarize(_plan(), ENTRIES, start, end, date(2026, 12, 20),
                           previous_entries=[{"kind": "spend", "envelope": "food", "amount": 200}])
    assert carried["carried"] == 200 and carried["left"] == 950
    assert mm.summarize(_plan(), ENTRIES, start, end, date(2026, 12, 20), previous_entries=[])["carried"] == 0

    # Spending far ahead of the plan by this day is "fast" - not judged on
    # the first days, when one purchase says nothing of a pace.
    fast = mm.summarize(_plan(), [{"kind": "spend", "envelope": "food", "amount": 600}], start, end, date(2026, 12, 12))
    assert fast["pace"] == "fast" and fast["left"] < 600
    first_day = mm.summarize(_plan(), [{"kind": "spend", "envelope": "food", "amount": 45.5}], start, end, start)
    assert first_day["pace"] is None


def test_the_lesson_that_fits_now_and_not_one_read_already():
    plan = mm.default_plan()
    summary = mm.summarize(plan, [], date(2026, 12, 10), date(2027, 1, 9), date(2026, 12, 20))
    goals = mm.goals_with_progress(plan, [])
    assert mm.lesson_now(plan, summary, goals, date(2026, 12, 20), date(2026, 12, 10)) == "start"
    plan["lessons_seen"] = ["start", "envelopes"]
    assert mm.lesson_now(plan, summary, goals, date(2026, 12, 20), date(2026, 12, 10)) == "cushion"
    plan["lessons_seen"] = list(mm.LESSONS)
    assert mm.lesson_now(plan, summary, goals, date(2026, 12, 20), date(2026, 12, 10)) is None


def _team(client, monkeypatch):
    pin_business_day(monkeypatch, DAY)
    company_id, owner_id, owner = _company()
    asyncio.run(server.db.companies.update_one({"id": company_id}, {"$set": {"cash_flow": {"pay_day": 10}}}))
    mila_id, mila = _user(company_id, "staff", [], "Мила Примерова")
    asyncio.run(people.sync_company(server.db, company_id))
    card = asyncio.run(server.db.employees.find_one({"company_id": company_id, "linked_user_id": mila_id}, {"_id": 0}))
    asyncio.run(server.db.employees.update_one({"id": card["id"]}, {"$set": {
        "base_salary": 1500, "food_vouchers": 100, "hire_date": "2029-01-01"}}))
    for day in ("2031-03-18", "2031-03-25"):
        assert client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": mila_id, "date": day, "start_time": "09:00", "end_time": "15:00", "hourly_rate": 10,
        }).status_code == 200
    asyncio.run(server.db.employee_leave.insert_one({
        "id": "sick-1", "company_id": company_id, "employee_id": card["id"], "employee_name": card["name"],
        "leave_type": "sick", "start_date": "2031-03-05", "end_date": "2031-03-06",
    }))
    return company_id, owner, mila_id, mila


def test_a_person_of_the_team_sees_their_money_with_what_the_work_knows(client, monkeypatch):
    company_id, owner, mila_id, mila = _team(client, monkeypatch)

    fresh = client.get("/api/my-money", headers=mila).json()
    # Nothing entered yet: the pay from the shifts stands in for the income.
    assert fresh["started"] is False and fresh["summary"]["base_income"] == 120
    assert fresh["summary"]["income_source"] == "work"
    assert fresh["cycle"] == {"start": "2031-03-10", "end": "2031-04-09", "pay_day": 10, "pay_day_from": "work"}
    work = fresh["work"]
    assert work["shifts"]["hours"] == 12 and work["shifts"]["done_hours"] == 6
    assert work["shifts"]["estimated_pay"] == 120 and work["shifts"]["next"]["date"] == "2031-03-25"
    assert work["leave"]["remaining"] is not None and work["sick_days"] == 2
    # The pay from the payroll only when the owner allows it.
    assert work["pay"] is None and work["pay_visible"] is False

    saved = client.put("/api/my-money/plan", headers=mila, json={
        "income": 1100,
        "envelopes": [{"key": "food", "kind": "daily", "limit": 300}, {"key": "bills", "kind": "bills", "limit": 250}],
        "yearly": [{"key": "christmas", "amount": 360, "month": 12}],
        "goals": [{"id": "cushion", "kind": "cushion", "target": 1100, "monthly": 50}],
    })
    assert saved.status_code == 200 and saved.json()["started"] is True
    for entry in (
        {"amount": 45.5, "envelope": "food", "note": "Тайна бележка", "date": "2031-03-15"},
        {"amount": 250, "envelope": "bills"},
        {"amount": 30, "kind": "income", "note": "Бакшиш"},
        {"amount": 50, "kind": "save", "goal": "cushion"},
    ):
        assert client.post("/api/my-money/entries", headers=mila, json=entry).status_code == 200
    # Not a future day, not an envelope that is not there.
    assert client.post("/api/my-money/entries", headers=mila, json={"amount": 5, "date": "2031-03-21"}).status_code == 400
    assert client.post("/api/my-money/entries", headers=mila, json={"amount": 5, "envelope": "yacht"}).status_code == 400

    view = client.get("/api/my-money", headers=mila).json()
    summary = view["summary"]
    # 1100 + 30 tips - 80 set aside (30 for Christmas, 50 the cushion) - 250 bills - 45.50 = 754.50 over 21 days.
    assert (summary["income"], summary["set_aside"], summary["bills"], summary["spent"]) == (1130, 80, 250, 45.5)
    assert summary["left"] == 754.5 and summary["per_day"] == 35.93
    assert next(g for g in view["goals"] if g["id"] == "cushion")["saved"] == 50
    assert view["yearly"]["monthly"] == 30
    assert [e["note"] for e in view["entries"] if e.get("note")] == ["Бакшиш", "Тайна бележка"]

    # The owner allows the pay: the person now sees their own net pay and vouchers.
    assert client.put("/api/company/my-money-pay", headers=mila, json={"visible": True}).status_code == 403
    assert client.get("/api/company", headers=owner).json()["my_money_pay_visible"] is False
    assert client.put("/api/company/my-money-pay", headers=owner, json={"visible": True}).status_code == 200
    assert client.get("/api/company", headers=owner).json()["my_money_pay_visible"] is True
    pay = client.get("/api/my-money", headers=mila).json()["work"]["pay"]
    assert pay["gross"] == 1500 and 0 < pay["net"] < 1500 and pay["vouchers"] == 100

    review = client.get("/api/my-money/review", headers=mila).json()
    assert review["period"]["start"] == "2031-02-10" and review["before"]["start"] == "2031-01-10"


def test_nobody_else_reads_it_and_it_is_sealed_in_the_database(client, monkeypatch):
    company_id, owner, mila_id, mila = _team(client, monkeypatch)
    client.put("/api/my-money/plan", headers=mila, json={"income": 1100})
    entry = client.post("/api/my-money/entries", headers=mila, json={"amount": 45.5, "envelope": "food", "note": "Тайна бележка"}).json()

    stored = asyncio.run(server.db.my_money_entries.find({}, {"_id": 0}).to_list(100))
    plans = asyncio.run(server.db.my_money.find({}, {"_id": 0}).to_list(100))
    text = json.dumps([stored, plans], ensure_ascii=False, default=str)
    assert "Тайна бележка" not in text and "45.5" not in text and "food" not in text
    assert all("company_id" not in row for row in stored + plans)

    # The owner sees their own space, never the person's - and cannot touch it.
    theirs = client.get("/api/my-money", headers=owner).json()
    assert theirs["started"] is False and theirs["entries"] == []
    assert client.delete(f"/api/my-money/entries/{entry['id']}", headers=owner).status_code == 404
    # A sealed record passed off as someone else's does not open.
    owner_id = asyncio.run(server.db.users.find_one({"company_id": company_id, "role": "owner"}))["user_id"]
    mila_plan = next(p for p in plans if p["user_id"] == mila_id)["plan"]
    asyncio.run(server.db.my_money.insert_one({"user_id": owner_id, "plan": mila_plan}))
    stolen = client.get("/api/my-money", headers=owner).json()
    assert stolen["unreadable"] is True and stolen["plan"]["income"] is None

    # Not in the company's copy.
    backup = client.post("/api/backup/create", headers=owner).json()
    assert not {"my_money", "my_money_entries"} & set(backup["collections"])
    assert "Тайна бележка" not in json.dumps(backup, ensure_ascii=False)

    # It stays with the person when they leave the company...
    assert client.delete(f"/api/auth/users/{mila_id}", headers=owner).status_code == 200
    after = client.get("/api/my-money", headers=mila).json()
    assert after["plan"]["income"] == 1100 and after["work"] == {"company": False}

    # ...they can take all of it out, and delete all of it.
    taken = client.get("/api/my-money/export", headers=mila).json()
    assert taken["plan"]["income"] == 1100 and taken["entries"][0]["note"] == "Тайна бележка"
    assert client.delete("/api/my-money", headers=mila).status_code == 200
    assert asyncio.run(server.db.my_money_entries.count_documents({"user_id": mila_id})) == 0
    assert asyncio.run(server.db.my_money.count_documents({"user_id": mila_id})) == 0


def test_it_goes_with_the_account(client, monkeypatch):
    _, _, mila_id, mila = _team(client, monkeypatch)
    client.post("/api/my-money/entries", headers=mila, json={"amount": 12})
    assert client.post("/api/auth/delete-account", headers=mila, json={}).status_code == 200
    assert asyncio.run(server.db.my_money_entries.count_documents({"user_id": mila_id})) == 0
    assert asyncio.run(server.db.my_money.count_documents({"user_id": mila_id})) == 0


def test_a_pin_of_its_own_and_a_fresh_sign_in_takes_a_forgotten_one_off(client, monkeypatch):
    _, _, mila_id, mila = _team(client, monkeypatch)
    assert client.put("/api/my-money/pin", headers=mila, json={"pin": "2468"}).json() == {"pin": True}

    def code(reply):
        return reply.json()["detail"]["code"]

    assert code(client.get("/api/my-money", headers=mila)) == "pin_needed"
    assert code(client.get("/api/my-money", headers={**mila, "X-My-Money-Pin": "1111"})) == "pin_wrong"
    assert client.get("/api/my-money", headers={**mila, "X-My-Money-Pin": "2468"}).status_code == 200
    for _ in range(my_money_router.PIN_TRIES):
        client.get("/api/my-money", headers={**mila, "X-My-Money-Pin": "0000"})
    assert code(client.get("/api/my-money", headers={**mila, "X-My-Money-Pin": "2468"})) == "pin_locked"

    # A sign-in from an hour ago is not proof enough; a fresh one is.
    token = mila["Authorization"].split()[1]
    hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    asyncio.run(server.db.user_sessions.update_one({"session_token": token}, {"$set": {"created_at": hour_ago}}))
    assert code(client.post("/api/my-money/pin/forgot", headers=mila)) == "sign_in_again"
    asyncio.run(server.db.user_sessions.update_one({"session_token": token}, {"$set": {"created_at": datetime.now(timezone.utc)}}))
    assert client.post("/api/my-money/pin/forgot", headers=mila).json() == {"pin": False}
    assert client.get("/api/my-money", headers=mila).status_code == 200


def test_the_key_from_the_environment_seals_new_values_and_the_old_still_open(monkeypatch):
    monkeypatch.delenv(vault.ENV_KEY, raising=False)
    old = asyncio.run(vault.seal(server.db, "user-a", {"income": 900}))
    assert old.startswith("mm1:d:")
    monkeypatch.setenv(vault.ENV_KEY, "една дълга тайна фраза от поне трийсет и два знака")
    new = asyncio.run(vault.seal(server.db, "user-a", {"income": 950}))
    assert new.startswith("mm1:e:")
    assert asyncio.run(vault.open_sealed(server.db, "user-a", old)) == {"income": 900}
    assert asyncio.run(vault.open_sealed(server.db, "user-a", new)) == {"income": 950}
    # Bound to its person: another account's record does not open as theirs.
    with pytest.raises(vault.Unreadable):
        asyncio.run(vault.open_sealed(server.db, "user-b", new))
    # The key taken away: what it sealed no longer opens - never set it twice.
    monkeypatch.delenv(vault.ENV_KEY)
    with pytest.raises(vault.Unreadable):
        asyncio.run(vault.open_sealed(server.db, "user-a", new))
