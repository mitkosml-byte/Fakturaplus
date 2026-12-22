"""The rights an owner ticks in an invitation are the rights the person
holds - nothing added on top when they are read. A manager invited with
„Бюджет“ alone does not see pay, profit or the cash kept aside. People who
came in before this was kept are put right once, by the version of the list
their invitation was ticked from. Invented people only."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import server
from services import pilot

from .test_invitations import _email, _headers, _invite, _register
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


def _me(client, headers):
    reply = client.get("/api/auth/me", headers=headers)
    assert reply.status_code == 200, reply.text
    return reply.json()


def _listed(client, owner, user_id):
    team = client.get("/api/auth/users", headers=owner)
    assert team.status_code == 200, team.text
    return next(member for member in team.json() if member["user_id"] == user_id)


def test_the_rights_ticked_in_an_invitation_are_the_rights_held(client):
    company_id, _, owner = _company()
    email = _email("ivan")
    invitation = _invite(client, owner, email, role="manager", permissions=["manage_budget"])
    joined = _register(client, email, invitation["code"], name="Иван Почасов")
    assert joined.status_code == 200, joined.text
    ivan = _headers(joined)

    me = _me(client, ivan)
    assert me["role"] == "manager"
    assert me["permissions"] == ["manage_budget"]
    # Pay is for whoever keeps the payroll - not him.
    assert client.get("/api/payroll/rates", headers=ivan).status_code == 403
    # The owner sees in the team list exactly what he can do.
    assert _listed(client, owner, me["user_id"])["permissions"] == ["manage_budget"]


def test_an_account_that_joins_with_its_code_keeps_the_ticked_rights(client):
    _, _, owner = _company()
    email = _email("petya")
    own = _register(client, email, name="Петя Почасова")
    assert own.status_code == 200, own.text
    petya = _headers(own)
    invitation = _invite(client, owner, email, role="manager", permissions=["add_revenue", "manage_budget"])
    taken = client.post("/api/invitations/accept", headers=petya, json={"code": invitation["code"]})
    assert taken.status_code == 200, taken.text

    me = _me(client, petya)
    assert me["role"] == "manager"
    assert me["permissions"] == ["add_revenue", "manage_budget"]


def test_nothing_ticked_stays_nothing(client):
    _, _, owner = _company()
    email = _email("stoyan")
    invitation = _invite(client, owner, email, role="manager", permissions=[])
    joined = _register(client, email, invitation["code"], name="Стоян Измислен")
    assert joined.status_code == 200, joined.text
    assert _me(client, _headers(joined))["permissions"] == []


def test_going_to_ones_own_company_and_back_keeps_the_rights(client):
    company_id, _, owner = _company()
    email = _email("gergana")
    own = _register(client, email, name="Гергана Примерна")
    assert own.status_code == 200, own.text
    gergana = _headers(own)
    # Her own company has something in it, so it stays hers to go back to.
    used = client.post("/api/daily-revenue", headers=gergana, json={"date": "2026-11-10", "fiscal_revenue": 100})
    assert used.status_code == 200, used.text
    own_company = _me(client, gergana)["company_id"]
    invitation = _invite(client, owner, email, role="manager", permissions=["manage_budget"])
    taken = client.post("/api/invitations/accept", headers=gergana, json={"code": invitation["code"]})
    assert taken.status_code == 200, taken.text

    away = client.post("/api/companies/switch", headers=gergana, json={"company_id": own_company})
    assert away.status_code == 200, away.text
    assert away.json()["role"] == "owner"
    back = client.post("/api/companies/switch", headers=gergana, json={"company_id": company_id})
    assert back.status_code == 200, back.text
    assert back.json()["permissions"] == ["manage_budget"]
    assert _me(client, gergana)["permissions"] == ["manage_budget"]


def test_every_rights_version_has_the_day_it_started():
    started = server.PERMISSIONS_VERSION_STARTED
    assert sorted(started) == list(range(2, server.PERMISSIONS_SCHEMA_VERSION + 1))
    days = [started[version] for version in sorted(started)]
    assert days == sorted(days)
    assert server.permissions_version_at(None) == 1
    assert server.permissions_version_at(datetime(2026, 9, 1)) == 1
    assert server.permissions_version_at(datetime(2026, 10, 10)) == 5
    assert server.permissions_version_at(datetime.now(timezone.utc)) == server.PERMISSIONS_SCHEMA_VERSION


def _member_before_the_fix(company_id, role, permissions, invited_at=None, membership=True):
    """An account that took up an invitation before versions were kept: no
    version on it, and the invitation it came by (if any) taken."""
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    email = f"{user_id}@primer.test"
    token = uuid.uuid4().hex
    now = datetime.now(timezone.utc)

    async def _seed():
        await server.db.users.insert_one({
            "user_id": user_id, "email": email, "name": "Мила Примерова", "role": role,
            "company_id": company_id, "permissions": permissions, "auth_provider": "email",
            "email_verified": True, "created_at": now,
        })
        await server.db.user_sessions.insert_one({
            "user_id": user_id, "session_token": token, "expires_at": now + timedelta(days=1), "created_at": now,
        })
        if membership:
            await server.db.company_memberships.insert_one({
                "id": str(uuid.uuid4()), "user_id": user_id, "company_id": company_id,
                "role": role, "permissions": permissions, "created_at": now,
            })
        if invited_at:
            await server.db.invitations.insert_one({
                "id": str(uuid.uuid4()), "company_id": company_id, "invited_by": "x", "email": email.upper(),
                "role": role, "permissions": permissions, "code": uuid.uuid4().hex[:8].upper(),
                "status": "accepted", "created_at": invited_at, "expires_at": invited_at + timedelta(days=7),
            })
    _run(_seed())
    return user_id, {"Authorization": f"Bearer {token}"}


def _version(collection, user_id):
    doc = _run(server.db[collection].find_one({"user_id": user_id}, {"_id": 0, "permissions_schema_version": 1}))
    return (doc or {}).get("permissions_schema_version")


def test_people_invited_before_the_fix_are_put_right_once(client):
    company_id, _, owner = _company()
    recent, recent_headers = _member_before_the_fix(
        company_id, "manager", ["manage_budget"], invited_at=datetime.now(timezone.utc) - timedelta(days=3))
    # Before payroll had a right of its own, „Бюджет“ included it: kept.
    early, early_headers = _member_before_the_fix(
        company_id, "manager", ["manage_budget"], invited_at=datetime(2026, 10, 10, tzinfo=timezone.utc))
    # No invitation to go by, and the role's own (an empty list): as before.
    unknown, unknown_headers = _member_before_the_fix(company_id, "manager", ["manage_budget"])
    roles_own, _ = _member_before_the_fix(
        company_id, "manager", [], invited_at=datetime.now(timezone.utc) - timedelta(days=3))
    # Before: everything added to the role since read on top.
    assert "manage_payroll" in _me(client, recent_headers)["permissions"]

    _run(server.db.data_migrations.delete_one({"_id": "invited_rights_version_v1"}))
    done = _run(server.stamp_invited_rights_version())
    assert done["users"] >= 2 and done["memberships"] >= 2

    assert _version("users", recent) == server.PERMISSIONS_SCHEMA_VERSION
    assert _version("company_memberships", recent) == server.PERMISSIONS_SCHEMA_VERSION
    assert _me(client, recent_headers)["permissions"] == ["manage_budget"]
    assert _listed(client, owner, recent)["permissions"] == ["manage_budget"]

    assert _version("users", early) == 5
    early_rights = _me(client, early_headers)["permissions"]
    assert "manage_payroll" in early_rights and "manage_budget" in early_rights
    # What came to managers after the invitation still comes.
    assert "issue_invoices" in early_rights

    assert _version("users", unknown) is None
    assert _me(client, unknown_headers)["permissions"] == server.effective_permissions(
        {"role": "manager", "permissions": ["manage_budget"]})
    assert _version("users", roles_own) is None

    # Once only.
    assert _run(server.stamp_invited_rights_version()) == {"skipped": True}


def test_a_new_account_for_a_person_keeps_what_they_could_do(client):
    """The new account for a locked-out person gets the rights the old one
    held, as the program read them - not a list that would now read less."""
    company_id, _, owner = _company()
    old_id, _ = _member_before_the_fix(company_id, "manager", ["add_expenses"])
    client.get("/api/employees?active_only=true", headers=owner)
    card = _run(server.db.employees.find_one({"company_id": company_id, "linked_user_id": old_id}, {"_id": 0, "id": 1}))
    assert card
    held = server.effective_permissions({"role": "manager", "permissions": ["add_expenses"]})
    reply = client.post(f"/api/employees/{card['id']}/new-account", headers=owner, json={"email": _email("mila")})
    assert reply.status_code == 200, reply.text
    invitation = _run(server.db.invitations.find_one({"id": reply.json()["invitation"]["id"]}, {"_id": 0}))
    assert invitation["permissions"] == held
    assert invitation["permissions_schema_version"] == server.PERMISSIONS_SCHEMA_VERSION


def test_what_others_were_paid_is_for_whoever_keeps_the_payroll(client):
    """A manager who plans without the payroll sees the hours - not what
    anyone was paid, nor the sums through the assistant."""
    from routers.ai_insights import build_business_chat_digest

    from .test_whole_program_fixes import _user

    company_id, _, owner = _company()
    planner_id, planner = _user(company_id, "manager", ["manage_budget", "view_statistics"], "Стоян Измислен")
    person = client.post("/api/employees", headers=owner, json={"name": "Петя Почасова"}).json()
    week = ["2026-11-02", "2026-11-03"]
    for day in week:
        added = client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": f"person:{person['id']}", "date": day, "start_time": "08:00", "end_time": "16:00", "hourly_rate": 5})
        assert added.status_code == 200, added.text
    paid = client.post("/api/schedule/payments", headers=owner, json={
        "user_id": f"person:{person['id']}", "period_start": "2026-11-02", "period_end": "2026-11-08"})
    assert paid.status_code == 200, paid.text

    query = "/api/schedule/payments?start=2026-11-01&end=2026-11-30"
    assert [p["amount"] for p in client.get(query, headers=owner).json()["payments"]] == [80]
    assert client.get(query, headers=planner).json()["payments"] == []
    assert client.get(f"{query}&user_id=person:{person['id']}", headers=planner).json()["payments"] == []

    def digest_schedule(user_id):
        doc = _run(server.db.users.find_one({"user_id": user_id}, {"_id": 0}))
        return _run(build_business_chat_digest(server.User(**server.sanitize_user(doc))))["schedule"]

    planning = digest_schedule(planner_id)
    assert "total_hours" in planning
    assert "estimated_pay" not in planning and "unpaid_amount" not in planning
    owner_id = _run(server.db.companies.find_one({"id": company_id}, {"_id": 0, "owner_id": 1}))["owner_id"]
    assert "estimated_pay" in digest_schedule(owner_id)
