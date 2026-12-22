"""A person of the team who cannot get into their account any more - the
password forgotten, the email it would go to lost - is given a new account
by the owner: the old one leaves the company, the person stays with all of
their history, and an invitation for the same person goes to the new email.
The new account, made on its own already (with a company of its own, never
used), takes it up: the shifts and notes come with it, the role and rights
are as before, one person in the team, the unused company gone. No one sets
anyone's password. Invented people only."""
import asyncio

import pytest

import server
from routers import company as company_router
from services import pilot

from .test_invitations import _email, _headers, _invite, _register
from .test_whole_program_fixes import _company, _user

FRIDAY = "2026-11-06"
SATURDAY = "2026-11-07"


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _open_sign_up(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    monkeypatch.setattr(server, "EMAIL_FEATURES_ENABLED", False)
    _run(server.db.app_settings.update_one({"_id": pilot.SETTINGS_ID}, {"$set": {"invite_only": False}}, upsert=True))
    yield
    client.cookies.clear()


def _card(company_id, user_id):
    return _run(server.db.employees.find_one({"company_id": company_id, "linked_user_id": user_id}, {"_id": 0}))


def _keys(collection, company_id):
    return sorted(row["user_id"] for row in _run(server.db[collection].find({"company_id": company_id}).to_list(100)))


def test_a_person_who_lost_their_account_gets_a_new_one_and_keeps_everything(client):
    company_id, _, owner = _company()
    # Mila joined with her old email, as a manager with a right picked for her.
    old_email = _email("mila")
    invitation = _invite(client, owner, old_email, role="manager", permissions=["manage_budget"])
    old = _register(client, old_email, invitation["code"], name="Мила Примерова")
    assert old.status_code == 200, old.text
    old_id = old.json()["user"]["user_id"]
    client.get("/api/employees?active_only=true", headers=owner)
    card = _card(company_id, old_id)
    assert card, "her place in the team"
    for day in (FRIDAY, SATURDAY):
        added = client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": old_id, "date": day, "start_time": "08:00", "end_time": "16:00"})
        assert added.status_code == 200, added.text
    noted = client.post("/api/team/notes", headers=owner, json={"user_id": old_id, "note_type": "positive", "text": "Точна"})
    assert noted.status_code == 200, noted.text

    # She signed up again with a new email, on her own: an account with a
    # company of its own, never used.
    new_email = _email("mila.nova")
    new = _register(client, new_email, name="Мила Примерова")
    assert new.status_code == 200, new.text
    new_id = new.json()["user"]["user_id"]
    own_company = new.json()["user"]["company_id"]

    given = client.post(f"/api/employees/{card['id']}/new-account", headers=owner, json={"email": new_email.upper()})
    assert given.status_code == 200, given.text
    sent = given.json()["invitation"]
    assert sent["link"].endswith(sent["code"]) or sent["code"] in sent["link"]
    stored = _run(server.db.invitations.find_one({"code": sent["code"]}, {"_id": 0}))
    assert (stored["email"], stored["employee_id"], stored["role"]) == (new_email, card["id"], "manager")
    assert "manage_budget" in stored["permissions"]

    # The old account is out of the company; the person stays, with their history.
    assert _run(server.db.company_memberships.find_one({"company_id": company_id, "user_id": old_id})) is None
    assert _run(server.db.users.find_one({"user_id": old_id})).get("company_id") != company_id
    kept = _run(server.db.employees.find_one({"id": card["id"]}, {"_id": 0}))
    assert kept["active"] and kept["linked_user_id"] is None and kept["name"] == "Мила Примерова"
    person_key = f"person:{card['id']}"
    assert _keys("work_shifts", company_id) == [person_key, person_key]
    assert _keys("team_notes", company_id) == [person_key]

    # The new account takes it up: the same person, everything with her.
    joined = client.post("/api/invitations/accept", headers=_headers(new), json={"code": sent["code"]})
    assert joined.status_code == 200, joined.text
    me = client.get("/api/auth/me", headers=_headers(new)).json()
    assert (me["company_id"], me["role"]) == (company_id, "manager") and "manage_budget" in me["permissions"]
    assert _run(server.db.employees.find_one({"id": card["id"]}))["linked_user_id"] == new_id
    client.get("/api/employees?active_only=true", headers=owner)
    assert _run(server.db.employees.count_documents({"company_id": company_id, "active": True, "name": "Мила Примерова"})) == 1
    assert _keys("work_shifts", company_id) == [new_id, new_id]
    assert _keys("team_notes", company_id) == [new_id]
    # The company made at her sign-up, never used, is gone.
    assert _run(server.db.companies.find_one({"id": own_company})) is None
    # Her shifts are hers to see.
    mine = client.get(f"/api/schedule/shifts?start={FRIDAY}&end={SATURDAY}&user_id={new_id}", headers=_headers(new))
    assert mine.status_code == 200 and len(mine.json()["occurrences"]) == 2


def test_only_the_owner_and_only_for_a_person_with_an_account(client):
    company_id, owner_id, owner = _company()
    ivan_id, ivan = _user(company_id, "manager", ["manage_users", "manage_budget"], "Иван Почасов")
    client.get("/api/employees?active_only=true", headers=owner)
    card = _card(company_id, ivan_id)

    def give(person_id, email, who=owner):
        return client.post(f"/api/employees/{person_id}/new-account", headers=who, json={"email": email})

    # Only the owner.
    assert give(card["id"], _email(), who=ivan).status_code == 403
    # A person without an account is given access, not a new account.
    plain = client.post("/api/employees", headers=owner, json={"name": "Петя Почасова"})
    assert plain.status_code == 200, plain.text
    reply = give(plain.json()["id"], _email())
    assert reply.status_code == 400 and reply.json()["detail"] == company_router.NEW_ACCOUNT_NONE_YET
    # Not the owner's own.
    reply = give(_card(company_id, owner_id)["id"], _email())
    assert reply.status_code == 400 and reply.json()["detail"] == company_router.NEW_ACCOUNT_SELF
    # The old email is the one lost.
    old_email = _run(server.db.users.find_one({"user_id": ivan_id}))["email"]
    reply = give(card["id"], old_email.upper())
    assert reply.status_code == 400 and reply.json()["detail"] == company_router.NEW_ACCOUNT_SAME_EMAIL
    # Not an email; or someone of the team already.
    assert give(card["id"], "не-е-имейл").status_code == 422
    owner_email = _run(server.db.users.find_one({"user_id": owner_id}))["email"]
    assert give(card["id"], owner_email).status_code == 400
    # A co-owner goes only with the other owners' approval.
    co_id, _ = _user(company_id, "owner", list(server.ROLE_PERMISSIONS["owner"]), "Радка Собственикова")
    client.get("/api/employees?active_only=true", headers=owner)
    reply = give(_card(company_id, co_id)["id"], _email())
    assert reply.status_code == 400 and reply.json()["detail"] == company_router.NEW_ACCOUNT_OWNER

    # None of it changed anything: Ivan is in the team as he was.
    assert _card(company_id, ivan_id)["id"] == card["id"]
    assert _run(server.db.invitations.count_documents({"company_id": company_id, "employee_id": card["id"]})) == 0
