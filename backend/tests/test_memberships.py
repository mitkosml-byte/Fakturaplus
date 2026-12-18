"""Out of a company is out for good. A removed employee, one who left, a
co-owner removed with the other owners' approval: their membership goes with
their access, so the company switcher cannot bring them back in with the
rights they had, and the team no longer counts them as signing in. One with
a company of their own moves to it. Memberships left behind before this are
ended once. Invented people only."""
import asyncio
import uuid
from datetime import datetime, timezone

import pytest

import server

from .test_whole_program_fixes import _company, _user


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)
    yield
    client.cookies.clear()


def _member(company_id, role, name, permissions=None):
    user_id, headers = _user(company_id, role, permissions or [], name)
    _run(server.ensure_membership(user_id, company_id, role, permissions or []))
    return user_id, headers


def _companies_of(client, headers):
    return {m["company_id"] for m in client.get("/api/companies/memberships", headers=headers).json()}


def test_a_removed_employee_cannot_switch_back_in(client):
    company_id, _, owner = _company()
    staff_id, staff = _member(company_id, "manager", "Иван Примеров", ["view_statistics", "manage_invoices"])
    assert client.delete(f"/api/auth/users/{staff_id}", headers=owner).status_code == 200

    assert company_id not in _companies_of(client, staff)
    back = client.post("/api/companies/switch", headers=staff, json={"company_id": company_id})
    assert back.status_code == 403
    me = client.get("/api/auth/me", headers=staff).json()
    assert me.get("company_id") is None and me["role"] == "staff"
    # The team no longer counts them as signing in.
    team = client.get("/api/employees?active_only=true", headers=owner).json()
    assert all(not (p["has_account"] and p["key"] == staff_id) for p in team)


def test_one_removed_moves_to_a_company_of_their_own(client):
    company_id, _, owner = _company()
    staff_id, staff = _member(company_id, "staff", "Мария Примерова")
    own_id = f"company_{uuid.uuid4().hex[:12]}"
    _run(server.db.companies.insert_one({"id": own_id, "name": "Своя Фирма", "eik": "200000002"}))
    _run(server.ensure_membership(staff_id, own_id, "owner", None))

    assert client.delete(f"/api/auth/users/{staff_id}", headers=owner).status_code == 200
    me = client.get("/api/auth/me", headers=staff).json()
    assert me["company_id"] == own_id and me["role"] == "owner"
    assert _companies_of(client, staff) == {own_id}


def test_one_who_leaves_cannot_switch_back_in(client):
    company_id, _, _ = _company()
    staff_id, staff = _member(company_id, "staff", "Петър Примеров")
    assert client.post("/api/company/leave", headers=staff).status_code == 200
    assert company_id not in _companies_of(client, staff)
    assert client.post("/api/companies/switch", headers=staff, json={"company_id": company_id}).status_code == 403


def test_a_co_owner_switched_elsewhere_is_still_not_removed_alone(client):
    company_id, _, owner = _company()
    partner_id, partner = _member(company_id, "owner", "Съдружник Примеров")
    own_id = f"company_{uuid.uuid4().hex[:12]}"
    _run(server.db.companies.insert_one({"id": own_id, "name": "Друга Фирма", "eik": "200000002"}))
    _run(server.ensure_membership(partner_id, own_id, "owner", None))
    assert client.post("/api/companies/switch", headers=partner, json={"company_id": own_id}).status_code == 200

    tried = client.delete(f"/api/auth/users/{partner_id}", headers=owner)
    assert tried.status_code != 200 or tried.json().get("status") == "pending_approval"
    assert company_id in _companies_of(client, partner)


def test_a_co_owner_removed_with_approval_cannot_switch_back_in(client):
    company_id, _, first = _company()
    second_id, second = _member(company_id, "owner", "Втори Собственик")
    third_id, third = _member(company_id, "owner", "Трети Собственик")
    asked = client.delete(f"/api/auth/users/{third_id}", headers=first)
    assert asked.status_code == 200 and asked.json()["status"] == "pending_approval"
    action_id = asked.json()["action"]["id"]
    approved = client.post(f"/api/company/owner-actions/{action_id}/approve", headers=second)
    assert approved.status_code == 200, approved.text

    assert company_id not in _companies_of(client, third)
    assert client.post("/api/companies/switch", headers=third, json={"company_id": company_id}).status_code == 403


def test_memberships_left_behind_before_are_ended_once(client):
    company_id, _, _ = _company()
    removed_id, _ = _member(company_id, "staff", "Премахнат Преди")
    own_owner_id, _ = _member(company_id, "owner", "Без Активна Фирма")
    still_id, _ = _member(company_id, "staff", "Още Работи")

    async def _as_before():
        # Removed the old way: no active company, the membership left behind.
        await server.db.users.update_one({"user_id": removed_id}, {"$unset": {"company_id": ""}})
        await server.db.users.update_one({"user_id": own_owner_id}, {"$unset": {"company_id": ""}})
        await server.db.data_migrations.delete_one({"_id": "stale_team_memberships_v1"})
        return await server.end_stale_team_memberships()
    result = _run(_as_before())
    assert result["ended"] >= 1

    left = _run(server.db.company_memberships.find({"company_id": company_id}, {"_id": 0, "user_id": 1}).to_list(10))
    left_ids = {m["user_id"] for m in left}
    assert removed_id not in left_ids
    # A company of one's own (as owner) and one who still works here stay.
    assert {own_owner_id, still_id} <= left_ids
    assert _run(server.end_stale_team_memberships()) == {"skipped": True}
