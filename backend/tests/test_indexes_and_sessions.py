"""The database finds what every request needs without reading whole
collections, an expired sign-in goes by itself, and the things there is one
of stay one even when two servers write at once - as during a deploy (Д).
Invented people and businesses only."""
import asyncio
import uuid
from datetime import date

import pytest
from pymongo.errors import DuplicateKeyError

import server
from routers import suppliers as suppliers_router
from services import people
from tests.test_whole_program_fixes import _company, _user


def _indexes(collection):
    return asyncio.run(server.db[collection].index_information())


def _has(collection, keys, **options):
    for info in _indexes(collection).values():
        if [tuple(k) for k in info["key"]] == keys and all(info.get(k) == v for k, v in options.items()):
            return True
    return False


def test_what_every_request_looks_up_has_its_index(client):
    asyncio.run(server.create_indexes())
    assert _has("user_sessions", [("session_token", 1)], unique=True)
    assert _has("user_sessions", [("user_id", 1)])
    assert _has("user_sessions", [("expires_at", 1)], expireAfterSeconds=0)
    assert _has("users", [("user_id", 1)], unique=True)
    assert _has("companies", [("id", 1)], unique=True)
    assert _has("company_memberships", [("user_id", 1), ("company_id", 1)], unique=True)
    assert _has("company_memberships", [("company_id", 1)])
    assert _has("invitations", [("code", 1), ("status", 1)])
    assert _has("suppliers", [("company_id", 1), ("name", 1)])
    assert _has("employees", [("linked_user_id", 1), ("company_id", 1)], unique=True)
    assert _has("suppliers", [("company_id", 1), ("eik", 1)], unique=True)


def test_one_person_per_account_even_when_made_twice(client):
    asyncio.run(server.create_indexes())
    company_id, _, owner = _company()
    worker_id, _ = _user(company_id, "staff", [], "Мила Примерова")
    asyncio.run(people.sync_company(server.db, company_id))
    account = {"user_id": worker_id, "name": "Мила Примерова"}
    # A second server makes the same person a moment later: refused calmly.
    asyncio.run(people._add_person(server.db, company_id, account))
    cards = asyncio.run(server.db.employees.find({"company_id": company_id, "linked_user_id": worker_id}).to_list(10))
    assert len(cards) == 1
    with pytest.raises(DuplicateKeyError):
        asyncio.run(server.db.employees.insert_one({
            "id": str(uuid.uuid4()), "company_id": company_id, "linked_user_id": worker_id, "name": "Двойник",
        }))
    # People without an account are as many as there are.
    for name in ("Иван Примеров", "Петя Примерова"):
        assert client.post("/api/employees", headers=owner, json={"name": name, "base_salary": 0}).status_code == 200


def test_the_invited_card_gets_the_account_that_already_became_a_person(client):
    asyncio.run(server.create_indexes())
    company_id, _, owner = _company()
    card = client.post("/api/employees", headers=owner, json={"name": "Мила", "base_salary": 1100}).json()
    worker_id, _ = _user(company_id, "staff", [], "Мила Примерова")
    # The account became a person by itself first (another request).
    asyncio.run(people.sync_company(server.db, company_id))
    assert asyncio.run(server.db.employees.count_documents({"company_id": company_id, "linked_user_id": worker_id})) == 1
    asyncio.run(people.take_card(server.db, company_id, card["id"], worker_id))
    cards = asyncio.run(server.db.employees.find(
        {"company_id": company_id, "linked_user_id": worker_id}, {"_id": 0}).to_list(10))
    assert [c["id"] for c in cards] == [card["id"]] and cards[0]["base_salary"] == 1100


def test_one_supplier_card_per_eik_even_when_two_servers_make_it(client):
    asyncio.run(server.create_indexes())
    company_id, _, owner = _company()
    other_id, _, _ = _company()

    def card(company, name, eik):
        return {"id": str(uuid.uuid4()), "company_id": company, "name": name, "eik": eik}

    asyncio.run(server.db.suppliers.insert_one(card(company_id, "Мелница Примерна ЕООД", "200000019")))
    # The other server's cards: the same EIK is refused, the new one is in.
    made = [card(company_id, "Мелница Примерна ЕООД", "200000019"), card(company_id, "Ферма Примерна", "200000026")]
    assert asyncio.run(suppliers_router.insert_new(made)) is False
    names = sorted(c["name"] for c in asyncio.run(server.db.suppliers.find({"company_id": company_id}).to_list(10)))
    assert names == ["Мелница Примерна ЕООД", "Ферма Примерна"]
    # Another company, or a supplier without an EIK, is its own.
    asyncio.run(server.db.suppliers.insert_one(card(other_id, "Мелница Примерна ЕООД", "200000019")))
    asyncio.run(server.db.suppliers.insert_many([card(company_id, "Пазар", None), card(company_id, "Сергия", None)]))
    # Given by hand, an EIK another card has is refused with a reason.
    target = asyncio.run(server.db.suppliers.find_one({"company_id": company_id, "name": "Пазар"}))
    taken = client.put(f"/api/suppliers/{target['id']}", headers=owner, json={"eik": "200000026"})
    assert taken.status_code == 409


def test_an_expired_sign_in_is_refused(client):
    company_id, _, _ = _company()
    user_id, headers = _user(company_id, "staff", [], "Мила Примерова")
    token = headers["Authorization"].split()[1]
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    asyncio.run(server.db.user_sessions.update_one(
        {"session_token": token}, {"$set": {"expires_at": server.datetime(2020, 1, 1, tzinfo=server.timezone.utc)}}))
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_a_sign_in_is_remembered_on_the_account_and_the_panel_keeps_it_once_swept(client, monkeypatch):
    from tests import test_operator as op
    from tests.conftest import pin_business_day

    registered = client.post("/api/auth/register", json={
        "email": f"pamet.{uuid.uuid4().hex[:6]}@primer.test", "password": "Passw0rd1", "name": "Пламен Примеров"})
    assert registered.status_code == 200
    user = asyncio.run(server.db.users.find_one({"user_id": registered.json()["user"]["user_id"]}))
    assert user.get("last_sign_in_at") is not None

    pin_business_day(monkeypatch, op.DAY)
    delta = op._run(op._company("Употреба Делта ООД"))
    home = op._run(op._company("Пулт Дом ООД"))
    operator = op._run(op._person(home, second_step=True))
    monkeypatch.setattr(server, "ADMIN_EMAIL", operator["email"])
    worker = op._run(op._person(delta, role="staff"))

    async def swept():
        await server.db.user_sessions.delete_many({"user_id": worker["user_id"]})
        await server.db.users.update_one(
            {"user_id": worker["user_id"]}, {"$set": {"last_sign_in_at": op._at(date(2031, 3, 10))}})
    op._run(swept())
    rows = {r["id"]: r for r in client.get("/api/operator/companies", headers=operator["headers"]).json()["companies"]}
    assert rows[delta]["last_activity"].startswith("2031-03-10")
