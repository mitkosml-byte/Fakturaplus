"""The calendar gathers every dated thing the program already keeps (Step B):
deadlines with their repeats, money due (the same count as the cash flow),
the VAT by the 14th, leave, shifts, birthdays and holidays, each opening its
own screen - and each viewer sees only what is theirs to see. Invented
people only."""
from datetime import timedelta

import pytest

import server

from .test_whole_program_fixes import _company, _user


@pytest.fixture(autouse=True)
def _fresh(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    yield
    client.cookies.clear()


def _days(n_from: int, n_to: int):
    today = server.today_local()
    return (today + timedelta(days=n_from)).isoformat(), (today + timedelta(days=n_to)).isoformat()


def _calendar(client, headers, start, end, language=None):
    reply = client.get(f"/api/calendar?start={start}&end={end}" + (f"&language={language}" if language else ""), headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _by_kind(items):
    found = {}
    for item in items:
        found.setdefault(item["kind"], []).append(item)
    return found


def test_the_owner_sees_every_dated_thing_in_one_place(client):
    company_id, owner_id, owner = _company()
    today = server.today_local()
    day = lambda n: (today + timedelta(days=n)).isoformat()   # noqa: E731

    deadline = client.post("/api/deadlines", headers=owner, json={
        "title": "Застраховка на обекта", "category": "insurance", "due_date": day(3), "repeat": "monthly", "amount": 120,
    }).json()
    base = {"supplier": "Строй Депо", "date": day(-10), "amount_without_vat": 1000, "vat_amount": 200, "payment_method": "bank_transfer"}
    soon = client.post("/api/invoices", headers=owner, json={**base, "invoice_number": "KL-1", "total_amount": 1200, "payment_due_date": day(5)}).json()
    client.post("/api/invoices", headers=owner, json={**base, "invoice_number": "KL-2", "total_amount": 300,
                                                       "amount_without_vat": 250, "vat_amount": 50, "payment_due_date": day(-3)})
    client.post("/api/receivables", headers=owner, json={"customer_name": "Ресторант Лале", "amount": 800, "due_date": day(10)})
    assert client.post("/api/calendar/events", headers=owner, json={
        "title": "Среща със счетоводителя", "event_date": day(1), "visibility": "shared",
    }).status_code == 200
    # A person of the team without an account: a shift, leave and a birthday.
    person = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня", "base_salary": 1000}).json()
    for who, start in ((f"person:{person['id']}", "08:00"), (owner_id, "10:00")):
        assert client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": who, "date": day(2), "start_time": start, "end_time": "18:00",
        }).status_code == 200
    assert client.post("/api/employees/leave", headers=owner, json={
        "employee_id": person["id"], "leave_type": "paid", "start_date": day(6), "end_date": day(8),
    }).status_code == 200
    client.put(f"/api/employees/{person['id']}", headers=owner, json={"birthday": (today + timedelta(days=4)).strftime("%m-%d")})

    body = _calendar(client, owner, day(-20), day(40))
    assert body["can"] == {"events": True, "deadlines": True}
    kinds = _by_kind(body["items"])

    # The deadline and its next repeat, each to its own screen.
    dates = [(i["date"], i["overdue"], i["route"]) for i in kinds["deadline"]]
    assert dates[0] == (day(3), False, f"/deadlines?id={deadline['id']}") and len(dates) == 2
    assert kinds["deadline"][0]["amount"] == -120 and kinds["deadline"][1]["detail"] == "повтаря се"
    # Supplier invoices by their due date - the late one marked - and what a customer owes.
    payables = {i["date"]: i for i in kinds["payable"]}
    assert payables[day(5)]["amount"] == -1200 and payables[day(5)]["route"] == f"/invoices?invoiceId={soon['id']}"
    assert payables[day(-3)]["overdue"] is True and payables[day(-3)]["title"] == "За плащане: Строй Депо"
    assert [(i["date"], i["amount"], i["route"]) for i in kinds["receivable"]] == [(day(10), 800, "/receivables")]
    assert [i["title"] for i in kinds["event"]] == ["Среща със счетоводителя"]
    # One's own shift, and who else is on that day; leave over its days; a birthday.
    assert [(i["date"], i["detail"]) for i in kinds["shift"]] == [(day(2), "10:00–18:00")]
    assert [i["title"] for i in kinds["shifts"]] == ["На смяна: Иван"]
    [leave] = kinds["leave"]
    assert (leave["date"], leave["until"], leave["title"], leave["route"]) == (day(6), day(8), "Отпуска: Иван Кухня", "/employee-absences?tab=leave")
    assert [(i["date"], i["title"]) for i in kinds["birthday"]] == [(day(4), "Рожден ден: Иван")]
    # The month's payroll on its pay day, and the VAT by the 14th.
    assert kinds["payroll"] and all(i["amount"] < 0 and i["route"] == "/pay-run" for i in kinds["payroll"])
    assert kinds["vat"] and all(i["date"][8:] == "14" and i["title"].startswith("ДДС за ") for i in kinds["vat"])
    # In order: by day.
    assert [i["date"] for i in body["items"]] == sorted(i["date"] for i in body["items"])

    # Done for this date: the date stays as done, the deadline moves on.
    assert client.post(f"/api/deadlines/{deadline['id']}/done", headers=owner, json={"due_date": day(3)}).status_code == 200
    after = _by_kind(_calendar(client, owner, day(-20), day(40))["items"])["deadline"]
    assert [i["done"] for i in after if i["date"] == day(3)] == [True]
    assert [i["done"] for i in after if i["date"] != day(3)] == [False]

    # In English.
    english = _by_kind(_calendar(client, owner, day(-20), day(40), "en")["items"])
    assert english["payable"][0]["title"] == "To pay: Строй Депо"
    assert english["birthday"][0]["title"] == "Birthday: Иван"


def test_each_one_sees_only_what_is_theirs(client):
    company_id, owner_id, owner = _company()
    staff_id, staff = _user(company_id, "staff", [], "Петър Примеров")
    _, buyer = _user(company_id, "staff", ["manage_invoices"], "Снабдител Примеров")
    today = server.today_local()
    day = lambda n: (today + timedelta(days=n)).isoformat()   # noqa: E731

    client.post("/api/deadlines", headers=owner, json={"title": "Технически преглед", "due_date": day(3)})
    client.post("/api/invoices", headers=owner, json={
        "supplier": "Строй Депо", "invoice_number": "KL-3", "date": day(-5), "total_amount": 600, "amount_without_vat": 500,
        "vat_amount": 100, "payment_method": "bank_transfer", "payment_due_date": day(5),
    })
    client.post("/api/receivables", headers=owner, json={"customer_name": "Хотел Морско", "amount": 400, "due_date": day(7)})
    client.post("/api/calendar/events", headers=owner, json={"title": "Само мое", "event_date": day(1), "visibility": "personal"})
    kitchen = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня", "base_salary": 1000}).json()
    client.post("/api/employees/leave", headers=owner, json={
        "employee_id": kitchen["id"], "leave_type": "sick", "start_date": day(2), "end_date": day(3),
    })
    client.post("/api/schedule/shifts", headers=owner, json={"user_id": f"person:{kitchen['id']}", "date": day(4), "start_time": "08:00", "end_time": "16:00"})
    client.post("/api/schedule/shifts", headers=owner, json={"user_id": staff_id, "date": day(4), "start_time": "12:00", "end_time": "20:00"})
    [own_person] = [p for p in client.get("/api/employees", headers=owner).json() if p["key"] == staff_id]
    client.post("/api/employees/leave", headers=owner, json={
        "employee_id": own_person["id"], "leave_type": "paid", "start_date": day(9), "end_date": day(9),
    })

    seen = _calendar(client, staff, day(-20), day(40))
    assert seen["can"] == {"events": False, "deadlines": False}
    kinds = _by_kind(seen["items"])
    # Their own shift and leave - not where those are kept, which is not theirs to open.
    assert [(i["date"], i["route"]) for i in kinds["shift"]] == [(day(4), f"/work-schedule?date={day(4)}")]
    assert [(i["title"], i["route"]) for i in kinds["leave"]] == [("Отпуска: Петър Примеров", None)]
    # Nothing of anyone else's, nor of the money, the deadlines or the owner's own event.
    for hidden in ("deadline", "payable", "receivable", "payroll", "recurring", "vat", "sick", "shifts", "event"):
        assert hidden not in kinds, hidden

    # Who keeps the supplier invoices sees them due - and only them of the money.
    bought = _by_kind(_calendar(client, buyer, day(-20), day(40))["items"])
    assert [(i["amount"], i["route"].startswith("/invoices?invoiceId=")) for i in bought["payable"]] == [(-600, True)]
    for hidden in ("receivable", "payroll", "deadline", "sick"):
        assert hidden not in bought, hidden

    # The owner sees the sick leave - for whoever keeps the absences.
    owned = _by_kind(_calendar(client, owner, day(-20), day(40))["items"])
    assert [(i["title"], i["route"]) for i in owned["sick"]] == [("Болничен: Иван Кухня", "/employee-absences?tab=sick")]

    # The deadlines by the ticked right, not the role: the accountant as
    # invited sees them; a manager the owner unticked it for does not.
    _, accountant = _user(company_id, "accountant", list(server.ROLE_PERMISSIONS["accountant"]), "Счетоводител Примеров")
    counted = _calendar(client, accountant, day(-20), day(40))
    assert counted["can"]["deadlines"] is True
    assert [i["title"] for i in _by_kind(counted["items"])["deadline"]] == ["Технически преглед"]
    _, manager = _user(company_id, "manager", sorted(server.ROLE_PERMISSIONS["manager"] - {"manage_budget"}), "Управител Примеров")
    managed = _calendar(client, manager, day(-20), day(40))
    assert managed["can"]["deadlines"] is False and "deadline" not in _by_kind(managed["items"])


def test_the_period_asked_and_the_public_holidays(client):
    _, _, owner = _company()
    for start, end in (("2031-03-10", "2031-03-01"), ("2031-01-01", "2031-06-01"), ("nope", "2031-03-01")):
        assert client.get(f"/api/calendar?start={start}&end={end}", headers=owner).status_code == 400
    days = _calendar(client, owner, "2031-03-01", "2031-03-05")["items"]
    [liberation] = [i for i in days if i["kind"] == "holiday"]
    assert liberation["date"] == "2031-03-03" and liberation["route"] == "/closed-days"
    assert liberation["title"].startswith("Ден на Освобождението")
    english = _calendar(client, owner, "2031-03-01", "2031-03-05", "en")["items"]
    assert [i["title"] for i in english if i["kind"] == "holiday"] == ["Public holiday"]
