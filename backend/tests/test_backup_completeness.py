"""A copy of the company's data holds all of it (Г): every collection the
program has is in the copy or left out for a stated reason - a new one is
stopped here until that is decided - and what the copy lacked before
(write-offs and stock counts, supplier cards, cash and bank balances, the
money in from bank statements, orders to suppliers) comes back on a restore,
once, with the company's own details where the company has them empty.
Invented businesses only."""
import asyncio
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import server
from services import backup_service
from tests.test_whole_program_fixes import _company, _user, no_rate_limit  # noqa: F401 - the fixture

BACKEND = Path(__file__).resolve().parent.parent
# db.<name> and db["<name>"], not the database's own methods.
USE = re.compile(r"\bdb\.([a-z_][a-z0-9_]*)\b|\bdb\[\"([a-z_][a-z0-9_]*)\"\]")
NOT_COLLECTIONS = {"command", "list_collection_names", "get_collection", "client", "name", "drop_collection",
                   "create_collection", "with_options", "codec_options"}


def _collections_in_code() -> set:
    found = set()
    for path in BACKEND.rglob("*.py"):
        parts = path.relative_to(BACKEND).parts
        if parts[0] in {"tests", "venv", ".venv"} or "site-packages" in parts:
            continue
        for match in USE.finditer(path.read_text(encoding="utf-8")):
            found.add(match.group(1) or match.group(2))
    return found - NOT_COLLECTIONS


def test_every_collection_is_in_the_copy_or_out_for_a_reason():
    used = _collections_in_code()
    sections = set(backup_service.SECTIONS_BY_NAME)
    out = set(backup_service.NOT_IN_BACKUP)
    header = set(backup_service.BACKUP_HEADER)
    undecided = sorted(used - sections - out - header)
    assert not undecided, (
        "Decide for each: into backup_service.SECTIONS (the company's records) "
        f"or into NOT_IN_BACKUP with the reason: {undecided}"
    )
    assert not sections & out and not header & (sections | out)
    assert all(reason.strip() for reason in backup_service.NOT_IN_BACKUP.values())
    # And no name in the lists that the program does not have.
    assert not sorted((sections | out | header) - used)


def _seed_source(client, company_id, owner):
    """One of each record the copy lacked before."""
    assert client.post("/api/write-offs", headers=owner, json={
        "date": "2026-10-03", "item_name": "Мляко 1 л", "quantity": 4, "unit": "бр.", "value": 7.2,
        "reason": "Изтекъл срок",
    }).status_code == 200
    assert client.post("/api/stock-counts", headers=owner, json={"date": "2026-10-31", "value": 1840.5}).status_code == 200
    assert client.post("/api/cash-flow/position", headers=owner, json={"cash": 420, "bank": 9100}).status_code == 200
    now = datetime.now(timezone.utc)
    order_id = str(uuid.uuid4())

    async def seed():
        await server.db.suppliers.insert_one({
            "id": str(uuid.uuid4()), "company_id": company_id, "name": "Мелница Примерна ЕООД", "eik": "200000019",
            "vat_number": None, "address": "гр. Примерно, ул. Житна 2", "phone": "0888 000 111",
            "email": "orders@primer.test", "iban": "BG00PRIM00000000000000", "notes": "Доставка вторник",
            "created_at": now,
        })
        await server.db.bank_inflows.insert_one({
            "company_id": company_id, "id": "a1b2c3d4e5f6a7b8c9d0", "date": "2026-10-07", "amount": 512.4,
            "counterparty": "Картови плащания", "description": "POS 06.10", "reference": "REF-1", "card": True,
            "imported_at": now,
        })
        await server.db.bank_statement_spans.insert_one(
            {"company_id": company_id, "from": "2026-10-01", "to": "2026-10-31", "imported_at": now})
        await server.db.reorder_orders.insert_one({
            "id": order_id, "company_id": company_id, "supplier": "Мелница Примерна ЕООД",
            "supplier_key": "мелница примерна", "item_keys": ["брашно"], "ordered_at": now, "ordered_by": "x",
            "ordered_by_name": "Радка",
        })
        await server.db.reorder_marks.insert_one({
            "company_id": company_id, "item_key": "брашно", "ordered_at": now, "ordered_by": "x",
            "ordered_by_name": "Радка", "supplier_key": "мелница примерна", "delivery": None, "order_id": order_id,
        })
    asyncio.run(seed())
    return order_id


NEW = ("write_offs", "stock_counts", "suppliers", "cash_positions", "bank_inflows", "bank_statement_spans",
       "reorder_orders", "reorder_marks")


def test_what_the_copy_lacked_comes_back_once_in_another_company(client, no_rate_limit):  # noqa: F811
    company_id, _, owner = _company()
    order_id = _seed_source(client, company_id, owner)
    backup = client.post("/api/backup/create", headers=owner).json()
    for name in NEW:
        assert len(backup["collections"].get(name) or []) == 1, name

    other_id, other_owner_id, other_owner = _company()
    # The other company already has the supplier's card - made again from an
    # invoice, without the details the copy has.
    asyncio.run(server.db.suppliers.insert_one({
        "id": str(uuid.uuid4()), "company_id": other_id, "name": "Мелница Примерна ЕООД", "eik": None,
        "vat_number": None, "address": None, "phone": None, "email": None, "iban": None, "notes": None,
    }))
    moved = client.post("/api/backup/restore", headers=other_owner, json=backup).json()
    by_section = {s["key"]: s for s in moved["sections"]}
    for name in NEW:
        if name != "suppliers":
            assert by_section[name]["restored"] == 1, name
    assert by_section["suppliers"]["already_present"] == 1 and by_section["suppliers"]["completed"] == 1
    assert moved["completed"] == 1

    def one(name):
        return asyncio.run(server.db[name].find({"company_id": other_id}, {"_id": 0}).to_list(10))

    cards = one("suppliers")
    assert len(cards) == 1
    assert cards[0]["eik"] == "200000019" and cards[0]["phone"] == "0888 000 111" and cards[0]["notes"] == "Доставка вторник"
    # The bank movement keeps its own id: reading the same statement again finds it.
    assert one("bank_inflows")[0]["id"] == "a1b2c3d4e5f6a7b8c9d0"
    # The marked item still points at its order, and whoever marked it is a
    # person of this company.
    order = one("reorder_orders")[0]
    mark = one("reorder_marks")[0]
    assert mark["order_id"] == order["id"] and order["id"] != order_id
    assert order["ordered_by"] == other_owner_id and mark["ordered_by"] == other_owner_id
    assert one("write_offs")[0]["user_id"] == other_owner_id
    assert one("cash_positions")[0]["bank"] == 9100

    # The same copy again: nothing doubles, nothing is missing any more.
    again = client.post("/api/backup/restore", headers=other_owner, json=backup).json()
    assert again["restored"]["total"] == 0 and again["completed"] == 0
    for name in NEW:
        assert len(one(name)) == 1, name


def test_a_copy_restored_into_a_new_company_brings_its_details_and_keeps_what_is_there(client, no_rate_limit):  # noqa: F811
    company_id, _, owner = _company()
    asyncio.run(server.db.companies.update_one({"id": company_id}, {"$set": {
        "name": "Пекарна Примерна ООД", "mol": "Радка Примерова", "bank_iban": "BG00PRIM00000000000001",
        "modules": {"till": True, "team": False}, "cash_flow": {"pay_day": 10},
    }}))
    backup = client.post("/api/backup/create", headers=owner).json()

    # A company made at sign-up: a stand-in name and EIK, nothing else.
    fresh_id, _, fresh_owner = _company()
    asyncio.run(server.db.companies.update_one(
        {"id": fresh_id}, {"$set": {"name": "Радка Company", "eik": "AUTO1A2B3C4D5"},
                           "$unset": {"address": ""}}))
    result = client.post("/api/backup/restore", headers=fresh_owner, json=backup).json()
    assert {"eik", "name", "address", "mol", "bank_iban", "modules", "cash_flow"} <= set(result["company_filled"])
    fresh = asyncio.run(server.db.companies.find_one({"id": fresh_id}, {"_id": 0}))
    assert fresh["name"] == "Пекарна Примерна ООД" and fresh["eik"] == "200000002"
    assert fresh["modules"] == {"till": True, "team": False} and fresh["cash_flow"] == {"pay_day": 10}

    # A company with its own details keeps them: only the empty are filled.
    own_id, _, own_owner = _company()
    asyncio.run(server.db.companies.update_one({"id": own_id}, {"$set": {"name": "Друга ЕООД", "mol": "Иван Примеров"}}))
    result = client.post("/api/backup/restore", headers=own_owner, json=backup).json()
    own = asyncio.run(server.db.companies.find_one({"id": own_id}, {"_id": 0}))
    assert own["name"] == "Друга ЕООД" and own["mol"] == "Иван Примеров" and own["eik"] == "200000002"
    assert "mol" not in result["company_filled"] and "bank_iban" in result["company_filled"]
    # Never the plan, credits or access.
    assert not set(result["company_filled"]) & {"plan", "owner_id", "id", "trial_ends_at"}
