"""A person invited into a team gets in with one link and a password.

The link carries the code, so nothing is typed. A code typed by hand on a
Bulgarian keyboard (А, В, С, Е look like A, B, C, E), with a space or an O
for a 0, is read as meant. A code that does not work makes nothing - no
account, no company of one's own by mistake, the email still free. An email
that already has an account signs in and joins, and the company that was
made for it and never used goes. Invented people only."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import server
from routers import company as company_router
from services import codes, pilot

from .test_whole_program_fixes import _company


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _open_sign_up(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    monkeypatch.setattr(server, "EMAIL_FEATURES_ENABLED", False)
    _run(server.db.app_settings.update_one({"_id": pilot.SETTINGS_ID}, {"$set": {"invite_only": False}}, upsert=True))
    yield
    client.cookies.clear()


def _email(name="ivan"):
    return f"{name}_{uuid.uuid4().hex[:8]}@primer.test"


def _invite(client, owner, email=None, role="staff", code=None, **extra):
    body = {"role": role, **extra}
    if email:
        body["email"] = email
    else:
        body["phone"] = f"+3598{uuid.uuid4().int % 10**8:08d}"
    reply = client.post("/api/invitations", headers=owner, json=body)
    assert reply.status_code == 200, reply.text
    invitation = reply.json()["invitation"]
    if code:
        _run(server.db.invitations.update_one({"id": invitation["id"]}, {"$set": {"code": code}}))
        invitation["code"] = code
    return invitation


def _register(client, email, code=None, name="Иван Примеров"):
    body = {"email": email, "password": "Passw0rd1", "name": name}
    if code is not None:
        body["invitation_code"] = code
    return client.post("/api/auth/register", json=body)


def _headers(reply):
    return {"Authorization": f"Bearer {reply.json()['session_token']}"}


def test_codes_are_read_as_meant():
    assert codes.clean(" ab-12 cd.34 ") == "AB12CD34"
    # Cyrillic look-alikes and the phonetic keyboard's B, C, D, F.
    assert codes.invitation("АВ0СДЕФ1") == "AB0CDEF1"
    assert codes.invitation("бц0дф123") == "BC0DF123"
    # An O, I or L in an invitation's code can only be a 0 or a 1...
    assert codes.invitation("AB0CDEFI".replace("0", "O")) == "AB0CDEF1"
    # ...but a pilot's code keeps its letters.
    assert codes.invitation("PABCDEFG") == "PABCDEFG"
    assert pilot.normalize_code("рabc defg") == "PABCDEFG"


def test_a_code_that_does_not_work_makes_nothing(client):
    _, _, owner = _company()
    email = _email()
    refused = _register(client, email, "ABCD1234")
    assert refused.status_code == 400 and refused.json()["detail"] == company_router.INVALID_INVITATION
    assert _run(server.db.users.find_one({"email": email})) is None

    # The email is still free: with the right code the person is in the team.
    invitation = _invite(client, owner, email)
    signed = _register(client, email, invitation["code"])
    assert signed.status_code == 200, signed.text
    assert signed.json()["user"]["role"] == "staff"

    # Another person's invitation: refused, nothing made either.
    stranger = _email("stranger")
    other = _invite(client, owner, _email("maria"))
    wrong = _register(client, stranger, other["code"])
    assert wrong.status_code == 400 and wrong.json()["detail"] == company_router.INVITATION_OTHER_EMAIL
    assert _run(server.db.users.find_one({"email": stranger})) is None


def test_a_code_typed_on_a_bulgarian_keyboard_still_lets_in(client):
    company_id, _, owner = _company()
    email = _email()
    _invite(client, owner, email, code="AB0CDEF1")
    typed = " АВ О СД-ЕФ1 "  # Cyrillic, an O for the 0, spaces and a dash
    signed = _register(client, email, typed)
    assert signed.status_code == 200, signed.text
    assert signed.json()["user"]["company_id"] == company_id
    assert "invite_error" not in signed.json()


def test_the_link_says_whose_invitation_it_is(client):
    company_id, _, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Гергана Примерова"}).json()
    email = _email("geri")
    invitation = _invite(client, owner, email, employee_id=person["id"])
    assert invitation["link"] == f"{server.FRONTEND_URL}/login?code={invitation['code']}"
    listed = client.get("/api/invitations", headers=owner).json()
    assert [i["link"] for i in listed if i["id"] == invitation["id"]] == [invitation["link"]]

    seen = client.get(f"/api/invitations/lookup?code={invitation['code'].lower()}").json()
    assert seen == {
        "code": invitation["code"], "company_id": company_id, "company_name": "Проба ООД", "role": "staff",
        "email": email, "name": "Гергана Примерова", "has_account": False, "expires_at": seen["expires_at"],
    }
    # Only what the invitation itself says: no one else's details.
    assert set(seen) == {"code", "company_id", "company_name", "role", "email", "name", "has_account", "expires_at"}

    unknown = client.get("/api/invitations/lookup?code=ABCD1234")
    assert unknown.status_code == 404 and unknown.json()["detail"] == company_router.INVALID_INVITATION
    old = _invite(client, owner, _email("old"))
    _run(server.db.invitations.update_one(
        {"id": old["id"]}, {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(days=1)}},
    ))
    expired = client.get(f"/api/invitations/lookup?code={old['code']}")
    assert expired.status_code == 404 and expired.json()["detail"] == company_router.INVITATION_EXPIRED
    assert _run(server.db.invitations.find_one({"id": old["id"]}))["status"] == "expired"


def test_an_email_with_an_account_signs_in_joins_and_its_unused_company_goes(client):
    # The account a code that did not work used to make: its own new company.
    email = _email("petar")
    made = _register(client, email)
    assert made.status_code == 200
    own_company = made.json()["user"]["company_id"]
    petar = _headers(made)
    client.get("/api/employees", headers=petar)  # its person card is made

    company_id, _, owner = _company()
    invitation = _invite(client, owner, email)
    assert client.get(f"/api/invitations/lookup?code={invitation['code']}").json()["has_account"] is True

    joined = client.post("/api/invitations/accept", headers=petar, json={"code": invitation["code"]})
    assert joined.status_code == 200, joined.text
    me = client.get("/api/auth/me", headers=petar).json()
    assert me["company_id"] == company_id and me["role"] == "staff"
    # Nothing of the unused company is left to puzzle over.
    assert _run(server.db.companies.find_one({"id": own_company})) is None
    assert _run(server.db.company_memberships.count_documents({"company_id": own_company})) == 0
    assert _run(server.db.employees.count_documents({"company_id": own_company})) == 0
    assert [m["company_id"] for m in client.get("/api/companies/memberships", headers=petar).json()] == [company_id]
    assert any(p["email"] == email for p in client.get("/api/employees", headers=owner).json())


def test_a_company_that_was_used_stays_to_switch_back_to(client):
    email = _email("stoyan")
    made = _register(client, email)
    own_company = made.json()["user"]["company_id"]
    stoyan = _headers(made)
    saved = client.post("/api/daily-revenue", headers=stoyan, json={"date": "2031-03-02", "fiscal_revenue": 100})
    assert saved.status_code == 200, saved.text

    company_id, _, owner = _company()
    invitation = _invite(client, owner, email)
    assert client.post("/api/invitations/accept", headers=stoyan, json={"code": invitation["code"]}).status_code == 200
    assert _run(server.db.companies.find_one({"id": own_company})) is not None
    assert {m["company_id"] for m in client.get("/api/companies/memberships", headers=stoyan).json()} == {own_company, company_id}


def test_the_owner_trying_their_own_link_is_told_to_send_it(client):
    company_id, _, owner = _company()
    invitation = _invite(client, owner)
    tried = client.post("/api/invitations/accept", headers=owner, json={"code": invitation["code"]})
    assert tried.status_code == 400 and tried.json()["detail"] == company_router.OWN_COMPANY_INVITATION
    assert _run(server.db.invitations.find_one({"id": invitation["id"]}))["status"] == "pending"
    assert client.get("/api/auth/me", headers=owner).json()["role"] == "owner"


def test_an_accountant_keeps_a_company_of_their_own(client):
    email = _email("schetovoditel")
    made = _register(client, email)
    own_company = made.json()["user"]["company_id"]
    accountant = _headers(made)

    company_id, _, owner = _company()
    invitation = _invite(client, owner, email, role="accountant")
    assert client.post("/api/invitations/accept", headers=accountant, json={"code": invitation["code"]}).status_code == 200
    # Theirs to run a business in later: it stays to switch back to.
    assert _run(server.db.companies.find_one({"id": own_company})) is not None
    assert {m["company_id"] for m in client.get("/api/companies/memberships", headers=accountant).json()} == {own_company, company_id}


def test_a_company_left_from_before_goes_when_the_list_is_opened(client):
    # Joined before an unused company went on joining: it stayed behind.
    email = _email("ostanala")
    made = _register(client, email)
    own_company = made.json()["user"]["company_id"]
    user_id = made.json()["user"]["user_id"]
    person = _headers(made)
    company_id, _, _ = _company()

    async def _joined_the_old_way():
        await server.ensure_membership(user_id, own_company, "owner", None)
        await server.ensure_membership(user_id, company_id, "staff", [])
        await server.db.users.update_one({"user_id": user_id}, {"$set": {"company_id": company_id, "role": "staff", "permissions": []}})
    _run(_joined_the_old_way())

    listed = client.get("/api/companies/memberships", headers=person).json()
    assert [m["company_id"] for m in listed] == [company_id]
    assert _run(server.db.companies.find_one({"id": own_company})) is None
