"""The team: one record for each person who works in the business.

Before, a person could be two records that hardly knew of each other - an
account in "Потребители" (who signs in) and a card in "Ведомост" (who is
paid) - and every screen read only one of them: leave and sick leave saw
no one with only an account, the schedule no one without one, the pay run
listed the same person twice. Now every person who works here is one
record (the employees collection): one with an account gets theirs by
itself, tied to the card with their name if there is one; one without an
account is in it all the same. Access (an account and its role) and pay
(a salary) are things a person has, not lists of their own.

The schedule's shifts, its payments and the notes about a person name
them by a key: their account when they have one (as always), and
"person:<id>" when they do not. Given an account later, everything under
the old key moves to it (link_account) - and back, if the account leaves.

An accountant from outside is not a person of the team: they have access,
not shifts, leave or pay."""
import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from pymongo.errors import DuplicateKeyError

PERSON_PREFIX = "person:"
OUTSIDE_ROLES = ("accountant",)
# What names a person by their key besides their record.
KEYED = ("work_shifts", "schedule_payments", "team_notes")
# What names a person by their record.
BY_RECORD = ("payroll_entries", "employee_leave", "employee_holiday_work")
PAY_FIELDS = ("base_salary", "agreement_type", "food_vouchers", "additional_insurance", "hourly_rate", "hourly_basis")
# Paid by the hour on the payroll: the rate on the person's card.
HOURLY = "hourly"

_locks: Dict[str, asyncio.Lock] = {}


def person_key(person: Dict[str, Any]) -> str:
    return person.get("linked_user_id") or f"{PERSON_PREFIX}{person['id']}"


def paid_by_the_hour(person: Optional[Dict[str, Any]]) -> bool:
    """On the payroll by the hour: the hours in the schedule at the rate on
    their card, paid through the payroll - not by the schedule."""
    if not person:
        return False
    return person.get("agreement_type") == HOURLY and float(person.get("hourly_rate") or 0) > 0


def has_pay(person: Optional[Dict[str, Any]]) -> bool:
    """On the payroll at all: a monthly salary, or a rate per hour."""
    if not person:
        return False
    if person.get("agreement_type") == HOURLY:
        return paid_by_the_hour(person)
    return float(person.get("base_salary") or 0) > 0


def person_id_of(key: Optional[str]) -> Optional[str]:
    """The record a key of a person without an account names; None for an account."""
    if key and key.startswith(PERSON_PREFIX):
        return key[len(PERSON_PREFIX):] or None
    return None


def same_name(a: Optional[str], b: Optional[str]) -> bool:
    def norm(text: Optional[str]) -> str:
        return " ".join(str(text or "").split()).casefold()
    return bool(norm(a)) and norm(a) == norm(b)


async def members(db, company_id: str) -> List[Dict[str, Any]]:
    """The accounts that work here: who is in the company now (their own
    company or a membership of it), without an accountant from outside."""
    users = await db.users.find(
        {"company_id": company_id}, {"_id": 0, "user_id": 1, "name": 1, "role": 1, "email": 1, "picture": 1},
    ).to_list(1000)
    by_id = {u["user_id"]: u for u in users}
    memberships = await db.company_memberships.find(
        {"company_id": company_id}, {"_id": 0, "user_id": 1, "role": 1},
    ).to_list(1000)
    elsewhere = {m["user_id"]: m.get("role") for m in memberships if m["user_id"] not in by_id}
    if elsewhere:
        for user in await db.users.find(
            {"user_id": {"$in": list(elsewhere)}}, {"_id": 0, "user_id": 1, "name": 1, "email": 1, "picture": 1},
        ).to_list(1000):
            by_id[user["user_id"]] = {**user, "role": elsewhere.get(user["user_id"])}
    return [u for u in by_id.values() if u.get("role") not in OUTSIDE_ROLES]


def _new_person(company_id: str, account: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(uuid.uuid4()), "user_id": account["user_id"], "company_id": company_id,
        "name": account.get("name") or "", "position": None, "hire_date": None,
        "base_salary": 0.0, "agreement_type": "gross", "food_vouchers": 0.0, "additional_insurance": 0.0,
        "hourly_rate": None, "hourly_basis": "gross", "active": True, "linked_user_id": account["user_id"], "location_id": None,
        "annual_leave_days": 20.0, "leave_carryover": None,
        "created_at": datetime.now(timezone.utc), "from_account": True,
    }


async def _rekey(db, company_id: str, old: str, new: str) -> None:
    for collection in KEYED:
        await db[collection].update_many({"company_id": company_id, "user_id": old}, {"$set": {"user_id": new}})


async def link_account(db, company_id: str, person_id: str, user_id: str) -> bool:
    """A person given their account: what was under their own key moves to it.
    False when the card is someone's already - or the account already is a
    person here (one person per account: a second server may have made it
    a moment before)."""
    try:
        result = await db.employees.update_one(
            {"id": person_id, "company_id": company_id, "linked_user_id": None},
            {"$set": {"linked_user_id": user_id}},
        )
    except DuplicateKeyError:
        return False
    if not result.matched_count:
        return False
    await _rekey(db, company_id, f"{PERSON_PREFIX}{person_id}", user_id)
    return True


class JoinError(Exception):
    """Why a card and an account cannot be made one person."""


async def take_card(db, company_id: str, card_id: str, user_id: str) -> None:
    """The card an invitation was for gets the account - and if the account
    already became a person here by itself (a moment before, on another
    request), that one gives way to the card, as when the two are joined by
    hand. Never two people for one account."""
    if await link_account(db, company_id, card_id, user_id):
        return
    try:
        await join_account(db, company_id, card_id, user_id)
    except JoinError:
        pass


async def _add_person(db, company_id: str, account: Dict[str, Any]) -> None:
    """A new person for the account - unless another server just made it."""
    try:
        await db.employees.insert_one(_new_person(company_id, account))
    except DuplicateKeyError:
        pass


async def join_account(db, company_id: str, card_id: str, user_id: str) -> bool:
    """A card without an account and an account of the team that are the
    same person - "Мария" in payroll, "Мария Примерова" signing in - made
    one: the person made by itself for the account gives way (its leave,
    holiday work and payroll entries, and its salary if only it had one,
    move to the card), and the card gets the account with what was under
    its own key. False when there is no such card."""
    lock = _locks.setdefault(company_id, asyncio.Lock())
    async with lock:
        card = await db.employees.find_one({"id": card_id, "company_id": company_id, "active": True}, {"_id": 0})
        if not card:
            return False
        if card.get("linked_user_id"):
            raise JoinError("Този човек вече има профил в приложението.")
        if user_id not in {m["user_id"] for m in await members(db, company_id)}:
            raise JoinError("Профилът не е от този екип.")
        own = await db.employees.find_one({"company_id": company_id, "linked_user_id": user_id}, {"_id": 0})
        if own:
            # A card someone tied to the account is a person already.
            if not own.get("from_account"):
                raise JoinError("Този профил вече е свързан с друга карта в екипа.")
            own_paid = has_pay(own)
            if own_paid and has_pay(card):
                raise JoinError("И двамата имат заплата - махнете едната във „Ведомост“ и опитайте пак.")
            moved: Dict[str, Any] = {field: own.get(field) for field in PAY_FIELDS} if own_paid else {}
            if not card.get("position") and own.get("position"):
                moved["position"] = own["position"]
            for collection in BY_RECORD:
                await db[collection].update_many({"employee_id": own["id"]}, {"$set": {"employee_id": card_id}})
            await db.employees.delete_one({"id": own["id"], "company_id": company_id})
            if moved:
                await db.employees.update_one({"id": card_id, "company_id": company_id}, {"$set": moved})
        await link_account(db, company_id, card_id, user_id)
        await db.invitations.update_many(
            {"company_id": company_id, "employee_id": card_id, "status": "pending"}, {"$set": {"status": "cancelled"}},
        )
        return True


async def unlink_account(db, company_id: str, person: Dict[str, Any]) -> None:
    """An account that left the company: the person stays, with their history."""
    user_id = person.get("linked_user_id")
    if not user_id:
        return
    await db.employees.update_one({"id": person["id"], "company_id": company_id}, {"$set": {"linked_user_id": None}})
    await _rekey(db, company_id, user_id, f"{PERSON_PREFIX}{person['id']}")


async def sync_company(db, company_id: Optional[str]) -> None:
    """Every account that works here has its person - the card with its
    name when there is exactly one not yet taken, else a new one - and a
    person whose account left keeps their record without it. Cheap when
    nothing is missing; one company at a time."""
    if not company_id:
        return
    lock = _locks.setdefault(company_id, asyncio.Lock())
    async with lock:
        accounts = await members(db, company_id)
        people = await db.employees.find(
            {"company_id": company_id}, {"_id": 0, "id": 1, "name": 1, "linked_user_id": 1, "active": 1},
        ).to_list(5000)
        account_ids = {a["user_id"] for a in accounts}
        taken = {p["linked_user_id"] for p in people if p.get("linked_user_id")}
        for person in people:
            if person.get("linked_user_id") and person["linked_user_id"] not in account_ids:
                outside = await db.company_memberships.find_one(
                    {"company_id": company_id, "user_id": person["linked_user_id"], "role": {"$in": list(OUTSIDE_ROLES)}},
                    {"_id": 1},
                )
                # An outside accountant tied to a card by hand before keeps it.
                if not outside:
                    await unlink_account(db, company_id, person)
                    taken.discard(person["linked_user_id"])
                    person["linked_user_id"] = None
        for account in accounts:
            if account["user_id"] in taken:
                continue
            namesakes = [
                p for p in people
                if not p.get("linked_user_id") and p.get("active", True) and same_name(p.get("name"), account.get("name"))
            ]
            if len(namesakes) == 1 and await link_account(db, company_id, namesakes[0]["id"], account["user_id"]):
                namesakes[0]["linked_user_id"] = account["user_id"]
            else:
                await _add_person(db, company_id, account)
            taken.add(account["user_id"])


async def person_for_key(db, company_id: Optional[str], key: Optional[str], active_only: bool = False) -> Optional[Dict[str, Any]]:
    """The person a key names in this company - by their record, or by their account."""
    if not company_id or not key:
        return None
    query: Dict[str, Any] = {"company_id": company_id}
    person_id = person_id_of(key)
    if person_id:
        query["id"] = person_id
    else:
        query["linked_user_id"] = key
    if active_only:
        query["active"] = True
    return await db.employees.find_one(query, {"_id": 0})


async def key_in_company(db, company_id: Optional[str], key: Optional[str]) -> Optional[Dict[str, Any]]:
    """{"key", "name"} when the key names someone of this company: an
    account in it, or an active person without one; else None."""
    if not company_id or not key:
        return None
    if person_id_of(key):
        person = await person_for_key(db, company_id, key, active_only=True)
        return {"key": key, "name": person.get("name") or ""} if person else None
    user = await db.users.find_one({"user_id": key, "company_id": company_id}, {"_id": 0, "user_id": 1, "name": 1})
    if not user and await db.company_memberships.find_one({"user_id": key, "company_id": company_id}, {"_id": 1}):
        user = await db.users.find_one({"user_id": key}, {"_id": 0, "user_id": 1, "name": 1})
    return {"key": key, "name": user.get("name") or ""} if user else None


async def persons_for_keys(db, company_id: Optional[str], keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """The person each of these keys names in this company, by key - one
    look-up for many, where person_for_key is one for each."""
    keys = set(k for k in keys if k)
    if not company_id or not keys:
        return {}
    person_ids = {k: person_id_of(k) for k in keys}
    accounts = [k for k, pid in person_ids.items() if not pid]
    records = [pid for pid in person_ids.values() if pid]
    clauses: List[Dict[str, Any]] = []
    if accounts:
        clauses.append({"linked_user_id": {"$in": accounts}})
    if records:
        clauses.append({"id": {"$in": records}})
    found: Dict[str, Dict[str, Any]] = {}
    for person in await db.employees.find({"company_id": company_id, "$or": clauses}, {"_id": 0}).to_list(5000):
        if person.get("linked_user_id") in keys:
            found[person["linked_user_id"]] = person
        own_key = f"{PERSON_PREFIX}{person['id']}"
        if own_key in keys:
            found[own_key] = person
    return found


async def hourly_cards(db, company_id: Optional[str], keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """The people paid by the hour on the payroll among these keys, their
    card by key: the shifts without a rate of their own take its rate, and
    their hours are paid through the payroll."""
    keys = set(k for k in keys if k)
    if not company_id or not keys:
        return {}
    person_ids = {k: person_id_of(k) for k in keys}
    accounts = [k for k, pid in person_ids.items() if not pid]
    records = [pid for pid in person_ids.values() if pid]
    found: Dict[str, Dict[str, Any]] = {}
    clauses: List[Dict[str, Any]] = []
    if accounts:
        clauses.append({"linked_user_id": {"$in": accounts}})
    if records:
        clauses.append({"id": {"$in": records}})
    for person in await db.employees.find(
        {"company_id": company_id, "agreement_type": HOURLY, "$or": clauses}, {"_id": 0},
    ).to_list(5000):
        if not paid_by_the_hour(person):
            continue
        if person.get("linked_user_id") in keys:
            found[person["linked_user_id"]] = person
        own_key = f"{PERSON_PREFIX}{person['id']}"
        if own_key in keys:
            found[own_key] = person
    return found


async def names_for_keys(db, company_id: Optional[str], keys: Iterable[str]) -> Dict[str, str]:
    """The name for each key - the person's name in the team, the same as
    in its list; an account's own name only when it has no person."""
    keys = set(k for k in keys if k)
    person_ids = {k: person_id_of(k) for k in keys}
    accounts = [k for k, pid in person_ids.items() if not pid]
    names: Dict[str, str] = {}
    if accounts:
        for user in await db.users.find({"user_id": {"$in": accounts}}, {"_id": 0, "user_id": 1, "name": 1}).to_list(5000):
            names[user["user_id"]] = user.get("name") or ""
        if company_id:
            for person in await db.employees.find(
                {"company_id": company_id, "linked_user_id": {"$in": accounts}}, {"_id": 0, "linked_user_id": 1, "name": 1},
            ).to_list(5000):
                if person.get("name"):
                    names[person["linked_user_id"]] = person["name"]
    records = [pid for pid in person_ids.values() if pid]
    if records and company_id:
        for person in await db.employees.find(
            {"company_id": company_id, "id": {"$in": records}}, {"_id": 0, "id": 1, "name": 1},
        ).to_list(5000):
            names[f"{PERSON_PREFIX}{person['id']}"] = person.get("name") or ""
    return names


async def birthdays(db, company_id: Optional[str]) -> List[Dict[str, str]]:
    """The team's birthdays, day and month ("MM-DD") only, under the team's
    name: one with an account sets their own, one without has it on their
    record - one list for the day card and the calendar."""
    if not company_id:
        return []
    found: List[Dict[str, str]] = []
    ids = [account["user_id"] for account in await members(db, company_id)]
    if ids:
        names = await names_for_keys(db, company_id, ids)
        for user in await db.users.find({"user_id": {"$in": ids}}, {"_id": 0, "user_id": 1, "birthday": 1}).to_list(5000):
            if user.get("birthday"):
                found.append({"key": user["user_id"], "name": names.get(user["user_id"]) or "", "birthday": user["birthday"]})
    for person in await db.employees.find(
        {"company_id": company_id, "active": True, "linked_user_id": None}, {"_id": 0, "id": 1, "name": 1, "birthday": 1},
    ).to_list(5000):
        if person.get("birthday"):
            found.append({"key": f"{PERSON_PREFIX}{person['id']}", "name": person.get("name") or "", "birthday": person["birthday"]})
    return found


async def accountant_email(db, company_id: Optional[str]) -> Optional[str]:
    """The email of the company's accountant from outside, when it has one -
    so the accountant pack goes to them without typing it again."""
    if not company_id:
        return None
    membership = await db.company_memberships.find_one(
        {"company_id": company_id, "role": "accountant"}, {"_id": 0, "user_id": 1}, sort=[("created_at", 1)],
    )
    user_id = membership.get("user_id") if membership else None
    if not user_id:
        user = await db.users.find_one({"company_id": company_id, "role": "accountant"}, {"_id": 0, "email": 1})
        return (user or {}).get("email") or None
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "email": 1})
    return (user or {}).get("email") or None
