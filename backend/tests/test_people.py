"""One team list (services/people): every person who works in the business
is one record - one with an account gets theirs by itself, tied to the card
with their name when there is one - and every screen picks from it: leave,
the schedule (also for someone without an account), the pay run, a note, the
accountant pack. An invitation can be for a person already in the team, and
the account becomes theirs with their shifts; one who leaves keeps their
history. Invented people only."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import server
from routers import team_moments

from .test_whole_program_fixes import _company, _user


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    yield
    client.cookies.clear()


def _team(client, headers):
    reply = client.get("/api/employees", headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _accountant(company_id, name="Външна Счетоводителка"):
    """An accountant from outside: access through a membership."""
    user_id, headers = _user(company_id, "accountant", list(server.ROLE_PERMISSIONS["accountant"]), name)
    _run(server.db.company_memberships.insert_one({
        "id": str(uuid.uuid4()), "user_id": user_id, "company_id": company_id, "role": "accountant",
        "permissions": [], "created_at": datetime.now(timezone.utc),
    }))
    return user_id, headers


def test_every_member_is_in_the_team_once_and_an_outside_accountant_is_not(client):
    company_id, owner_id, owner = _company()
    staff_id, _ = _user(company_id, "staff", [], "Петър Примеров")
    manager_id, manager = _user(company_id, "manager", ["manage_budget"], "Мария Примерова")
    _accountant(company_id)

    team = _team(client, owner)
    assert {p["key"] for p in team} == {owner_id, staff_id, manager_id}
    assert all(p["has_account"] and p["from_account"] and p["base_salary"] == 0 for p in team)
    assert {p["key"]: p["role"] for p in team}[manager_id] == "manager"
    # Only once, however often it is read.
    assert len(_team(client, owner)) == 3
    # Emails only for who manages access.
    assert all(p["email"] for p in team)
    assert all(p["email"] is None for p in _team(client, manager))


def test_an_existing_card_with_the_name_becomes_the_accounts(client):
    company_id, _, owner = _company()
    card = client.post("/api/employees", headers=owner, json={"name": "  мария   ПРИМЕРОВА ", "base_salary": 1500}).json()
    other = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня"}).json()
    maria_id, _ = _user(company_id, "staff", [], "Мария Примерова")

    team = {p["id"]: p for p in _team(client, owner)}
    assert team[card["id"]]["key"] == maria_id and team[card["id"]]["base_salary"] == 1500
    assert team[other["id"]]["key"] == f"person:{other['id']}" and not team[other["id"]]["has_account"]
    assert sum(p["name"].strip().lower().startswith("мария") for p in team.values()) == 1

    # Two cards with one name: neither is guessed - the account gets its own.
    for _ in range(2):
        client.post("/api/employees", headers=owner, json={"name": "Георги Двама"})
    georgi_id, _ = _user(company_id, "staff", [], "Георги Двама")
    team = _team(client, owner)
    assert [p for p in team if p["key"] == georgi_id][0]["from_account"] is True


def test_a_person_without_an_account_works_like_anyone(client):
    company_id, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня"}).json()
    key = f"person:{person['id']}"

    for day in ("2031-03-03", "2031-03-04"):
        reply = client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": key, "date": day, "start_time": "08:00", "end_time": "16:00", "hourly_rate": 9,
        })
        assert reply.status_code == 200, reply.text
    assert client.post("/api/employees/leave", headers=owner, json={
        "employee_id": person["id"], "leave_type": "paid", "start_date": "2031-03-04", "end_date": "2031-03-04",
    }).status_code == 200

    occurrences = client.get("/api/schedule/shifts?start=2031-03-01&end=2031-03-31", headers=owner).json()["occurrences"]
    assert [(o["user_name"], o["leave_conflict"]) for o in occurrences] == [("Иван Кухня", False), ("Иван Кухня", True)]
    leave = client.get("/api/schedule/leave?start=2031-03-01&end=2031-03-31", headers=owner).json()["leave"]
    assert [entry["user_id"] for entry in leave] == [key]

    # Paid from the pay run, by his key: only the day worked.
    paid = client.post("/api/pay-run/batch", headers=owner, json={
        "payroll_entries": [], "schedule_payments": [{"user_id": key, "period_start": "2031-03-01", "period_end": "2031-03-31"}],
    })
    assert paid.status_code == 200, paid.text
    [result] = paid.json()["results"]
    assert result["success"] and result["label"] == "Иван Кухня" and result["amount"] == 72

    # A note about him, and his profile.
    assert client.post("/api/team/notes", headers=owner, json={"user_id": key, "note_type": "positive", "text": "Точен"}).status_code == 200
    profile = client.get(f"/api/team/members/{key}/profile", headers=owner).json()
    assert profile["member"]["name"] == "Иван Кухня" and profile["member"]["role"] is None
    assert profile["employee"]["id"] == person["id"] and profile["notes"]["positive_count"] == 1
    # Someone not of this company is not.
    assert client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": f"person:{uuid.uuid4()}", "date": "2031-03-05", "start_time": "08:00", "end_time": "16:00",
    }).status_code == 404


def test_an_invitation_for_a_person_gives_them_the_account_with_their_history(client):
    company_id, owner_id, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня", "base_salary": 1200}).json()
    key = f"person:{person['id']}"
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": key, "date": "2031-04-07", "start_time": "08:00", "end_time": "16:00", "hourly_rate": 9,
    })
    client.post("/api/team/notes", headers=owner, json={"user_id": key, "note_type": "positive", "text": "Точен"})

    # Not for an outside accountant, nor for someone who has an account.
    refused = client.post("/api/invitations", headers=owner, json={"email": "acc@primer.test", "role": "accountant", "employee_id": person["id"]})
    assert refused.status_code == 400
    owner_person = [p for p in _team(client, owner) if p["key"] == owner_id][0]
    has = client.post("/api/invitations", headers=owner, json={"email": "x@primer.test", "role": "staff", "employee_id": owner_person["id"]})
    assert has.status_code == 400

    invited = client.post("/api/invitations", headers=owner, json={"email": "ivan@primer.test", "role": "staff", "employee_id": person["id"]})
    assert invited.status_code == 200, invited.text
    assert [p["invited"] for p in _team(client, owner) if p["id"] == person["id"]] == [True]

    # He signs up elsewhere first (his own empty company), then takes it up.
    elsewhere = f"company_{uuid.uuid4().hex[:12]}"
    _run(server.db.companies.insert_one({"id": elsewhere, "name": "Негова ЕООД", "owner_id": "y", "eik": "200000003"}))
    ivan_id, ivan = _user(elsewhere, "owner", list(server.ROLE_PERMISSIONS["owner"]), "Ivan")
    _run(server.db.users.update_one({"user_id": ivan_id}, {"$set": {"email": "ivan@primer.test", "email_verified": True}}))
    taken = client.post("/api/invitations/accept", headers=ivan, json={"code": invited.json()["invitation"]["code"]})
    assert taken.status_code == 200, taken.text

    team = _team(client, owner)
    assert [p["key"] for p in team if p["id"] == person["id"]] == [ivan_id]
    assert sum(p["key"] == ivan_id for p in team) == 1 and len(team) == 2
    shifts = client.get("/api/schedule/shifts?start=2031-04-01&end=2031-04-30", headers=owner).json()["occurrences"]
    assert [o["user_id"] for o in shifts] == [ivan_id]
    assert _run(server.db.team_notes.count_documents({"company_id": company_id, "user_id": ivan_id})) == 1


def test_signing_up_with_the_code_gives_the_person_the_account_too(client, monkeypatch):
    # Without email checks the code is taken up at sign-up itself - the
    # person it was for still gets the account, under another name too.
    monkeypatch.setattr(server, "EMAIL_FEATURES_ENABLED", False)
    company_id, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Гергана Кухня", "base_salary": 1100}).json()
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": f"person:{person['id']}", "date": "2031-05-05", "start_time": "08:00", "end_time": "16:00", "hourly_rate": 9,
    })
    email = f"geri_{uuid.uuid4().hex[:8]}@primer.test"
    code = client.post("/api/invitations", headers=owner, json={"email": email, "role": "staff", "employee_id": person["id"]}).json()["invitation"]["code"]

    signed = client.post("/api/auth/register", json={"email": email, "password": "Passw0rd1", "name": "Гери", "invitation_code": code})
    assert signed.status_code == 200, signed.text
    geri_id = signed.json()["user"]["user_id"]
    assert signed.json()["user"]["company_id"] == company_id

    team = _team(client, owner)
    assert [(p["key"], p["base_salary"]) for p in team if p["id"] == person["id"]] == [(geri_id, 1100)]
    assert sum(p["key"] == geri_id for p in team) == 1 and len(team) == 2
    shifts = client.get("/api/schedule/shifts?start=2031-05-01&end=2031-05-31", headers=owner).json()["occurrences"]
    # One person, one name: the team's, on every screen.
    assert [(o["user_id"], o["user_name"]) for o in shifts] == [(geri_id, "Гергана Кухня")]


def test_a_card_and_an_account_of_one_person_under_two_names_are_made_one(client):
    company_id, _, owner = _company()
    card = client.post("/api/employees", headers=owner, json={"name": "Мария", "base_salary": 1500, "position": "Продавач"}).json()
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": f"person:{card['id']}", "date": "2031-06-02", "start_time": "08:00", "end_time": "16:00",
    })
    maria_id, _ = _user(company_id, "staff", [], "Мария Примерова")
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": maria_id, "date": "2031-06-03", "start_time": "08:00", "end_time": "16:00",
    })
    [own] = [p for p in _team(client, owner) if p["key"] == maria_id]
    assert own["from_account"] and len(_team(client, owner)) == 3
    assert client.post("/api/employees/leave", headers=owner, json={
        "employee_id": own["id"], "leave_type": "paid", "start_date": "2031-06-09", "end_date": "2031-06-09",
    }).status_code == 200

    # Who has only payroll does not tie accounts.
    _, payroll_only = _user(company_id, "manager", ["manage_payroll"], "Счетоводна Ръка")
    assert client.post(f"/api/employees/{card['id']}/account", headers=payroll_only, json={"user_id": maria_id}).status_code == 403
    assert client.post(f"/api/employees/{card['id']}/account", headers=owner, json={"user_id": "user_nobody"}).status_code == 409

    joined = client.post(f"/api/employees/{card['id']}/account", headers=owner, json={"user_id": maria_id})
    assert joined.status_code == 200, joined.text
    team = _team(client, owner)
    assert len(team) == 3 and all(p["id"] != own["id"] for p in team)
    [maria] = [p for p in team if p["key"] == maria_id]
    assert maria["id"] == card["id"] and maria["base_salary"] == 1500 and maria["has_account"]
    shifts = client.get("/api/schedule/shifts?start=2031-06-01&end=2031-06-30", headers=owner).json()["occurrences"]
    assert [(o["user_id"], o["user_name"]) for o in shifts] == [(maria_id, "Мария"), (maria_id, "Мария")]
    leave = client.get("/api/schedule/leave?start=2031-06-01&end=2031-06-30", headers=owner).json()["leave"]
    assert [entry["user_id"] for entry in leave] == [maria_id]

    # A card with an account already, and an account tied to a card by hand, are not joined again.
    other = client.post("/api/employees", headers=owner, json={"name": "Друга Карта", "base_salary": 900}).json()
    assert client.post(f"/api/employees/{card['id']}/account", headers=owner, json={"user_id": maria_id}).status_code == 409
    assert client.post(f"/api/employees/{other['id']}/account", headers=owner, json={"user_id": maria_id}).status_code == 409


def test_one_who_leaves_keeps_their_record_and_history(client):
    company_id, _, owner = _company()
    staff_id, _ = _user(company_id, "staff", [], "Петър Примеров")
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2031-05-05", "start_time": "08:00", "end_time": "16:00", "hourly_rate": 9,
    })
    [person] = [p for p in _team(client, owner) if p["key"] == staff_id]
    # With an account it is not deleted - it would come straight back.
    assert client.delete(f"/api/employees/{person['id']}", headers=owner).status_code == 409

    assert client.delete(f"/api/auth/users/{staff_id}", headers=owner).status_code == 200
    [left] = [p for p in _team(client, owner) if p["id"] == person["id"]]
    assert left["key"] == f"person:{person['id']}" and not left["has_account"]
    shifts = client.get("/api/schedule/shifts?start=2031-05-01&end=2031-05-31", headers=owner).json()["occurrences"]
    assert [(o["user_id"], o["user_name"]) for o in shifts] == [(left["key"], "Петър Примеров")]


def test_leaving_ends_a_waiting_invitation_and_one_who_signs_in_leaves_after_access(client):
    company_id, _, owner = _company()
    staff_id, _ = _user(company_id, "staff", [], "Петър Примеров")
    [signs_in] = [p for p in _team(client, owner) if p["key"] == staff_id]
    # Still signing in: not out of the team while keeping access.
    assert client.put(f"/api/employees/{signs_in['id']}", headers=owner, json={"active": False}).status_code == 409
    assert [p["key"] for p in _team(client, owner) if p["id"] == signs_in["id"]] == [staff_id]

    person = client.post("/api/employees", headers=owner, json={"name": "Даниела Чакаща"}).json()
    invited = client.post("/api/invitations", headers=owner, json={"email": "dani@primer.test", "role": "staff", "employee_id": person["id"]})
    code = invited.json()["invitation"]["code"]
    assert client.put(f"/api/employees/{person['id']}", headers=owner, json={"active": False}).status_code == 200
    assert _run(server.db.invitations.find_one({"code": code}, {"_id": 0, "status": 1}))["status"] == "cancelled"
    active = client.get("/api/employees?active_only=true", headers=owner).json()
    assert all(p["id"] != person["id"] for p in active)

    # Removed altogether: the same.
    other = client.post("/api/employees", headers=owner, json={"name": "Стоян Чакащ"}).json()
    code = client.post("/api/invitations", headers=owner, json={"email": "stoyan@primer.test", "role": "staff", "employee_id": other["id"]}).json()["invitation"]["code"]
    assert client.delete(f"/api/employees/{other['id']}", headers=owner).status_code == 200
    assert _run(server.db.invitations.find_one({"code": code}, {"_id": 0, "status": 1}))["status"] == "cancelled"


def test_who_may_add_people_and_who_may_set_their_pay(client):
    company_id, _, owner = _company()
    _, keeper = _user(company_id, "manager", ["manage_users"], "Пазач на Достъпа")
    _, planner = _user(company_id, "manager", ["manage_budget"], "Планиращ")

    added = client.post("/api/employees", headers=keeper, json={"name": "Нова Колежка", "base_salary": 2000, "annual_leave_days": 30})
    assert added.status_code == 200 and added.json()["base_salary"] == 0 and added.json()["annual_leave_days"] == 20
    for payroll_only in ({"base_salary": 2000}, {"annual_leave_days": 30}, {"hire_date": "2031-01-02"}, {"location_id": ""}):
        assert client.put(f"/api/employees/{added.json()['id']}", headers=keeper, json=payroll_only).status_code == 403
    assert client.put(f"/api/employees/{added.json()['id']}", headers=keeper, json={"position": "Сервитьорка"}).status_code == 200
    # The card itself is removed by payroll; who manages access marks one as left.
    assert client.delete(f"/api/employees/{added.json()['id']}", headers=keeper).status_code == 403
    assert client.post("/api/employees", headers=planner, json={"name": "Никой"}).status_code == 403
    # A birthday of one without an account, day and month only.
    assert client.put(f"/api/employees/{added.json()['id']}", headers=owner, json={"birthday": "13-45"}).status_code == 400
    assert client.put(f"/api/employees/{added.json()['id']}", headers=owner, json={"birthday": "03-14"}).json()["birthday"] == "03-14"


def test_the_accountant_pack_goes_to_the_teams_accountant(client):
    company_id, _, owner = _company()
    accountant_id, _ = _accountant(company_id)
    pack = client.get("/api/accountant-pack", headers=owner)
    assert pack.status_code == 200, pack.text
    assert pack.json()["accountant_email"] == f"{accountant_id}@test.com"


def test_the_birthday_of_one_without_an_account_is_said_to_the_team(client):
    company_id, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Иван Кухня"}).json()
    client.put(f"/api/employees/{person['id']}", headers=owner, json={"birthday": "06-18"})
    _run(server.db.companies.update_one({"id": company_id}, {"$set": {"modules": {"team": True}}}))
    at = datetime(2031, 6, 18, 10, 0, tzinfo=timezone.utc)

    async def tick():
        return await team_moments.team_moments_tick(at)

    _run(tick())
    _run(tick())
    said = _run(server.db.messages.find(
        {"company_id": company_id, "conversation_id": f"team:{company_id}", "kind": "birthday"}, {"_id": 0, "text": 1},
    ).to_list(10))
    assert [m["text"] for m in said] == ["Днес е рожденият ден на Иван! 🎉 Не забравяйте да го поздравите."]


def test_out_of_the_team_in_one_step_as_the_app_does_it(client):
    # "Премахни от екипа": access ends, then at once the person is marked as
    # gone - before anything reads the team in between.
    company_id, _, owner = _company()
    staff_id, staff = _user(company_id, "staff", [], "Стоян Примеров")
    # As one who came in by an invitation: a membership of the company too.
    _run(server.ensure_membership(staff_id, company_id, "staff", []))
    client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": staff_id, "date": "2031-07-07", "start_time": "08:00", "end_time": "16:00", "hourly_rate": 9,
    })
    [person] = [p for p in _team(client, owner) if p["key"] == staff_id]

    assert client.delete(f"/api/auth/users/{staff_id}", headers=owner).status_code == 200
    gone = client.put(f"/api/employees/{person['id']}", headers=owner, json={"active": False})
    assert gone.status_code == 200, gone.text

    # Out of the team (the list the app shows) and out of the company; the
    # shift stays in the history.
    active = client.get("/api/employees?active_only=true", headers=owner).json()
    assert all(p["id"] != person["id"] for p in active)
    [record] = [p for p in _team(client, owner) if p["id"] == person["id"]]
    assert record["active"] is False and not record["has_account"]
    assert _run(server.db.users.find_one({"user_id": staff_id}, {"_id": 0, "company_id": 1})).get("company_id") is None
    shifts = client.get("/api/schedule/shifts?start=2031-07-01&end=2031-07-31", headers=owner).json()["occurrences"]
    assert [(o["user_id"], o["user_name"]) for o in shifts] == [(f"person:{person['id']}", "Стоян Примеров")]
    # And no way back in through the company switcher.
    assert all(m["company_id"] != company_id for m in client.get("/api/companies/memberships", headers=staff).json())
    assert client.post("/api/companies/switch", headers=staff, json={"company_id": company_id}).status_code == 403
