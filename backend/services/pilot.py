"""The closed pilot the board set: companies come in only with a code - one
for each channel the owner of the program hands it to (an accountant, their
own circle, a business group) - up to a number of places. Each pilot company
gets PILOT_CREDITS AI credits a month for PILOT_MONTHS months; after that
comes the founders' offer. Registration can be closed to anyone without a
code. From the sixth week the owner of each pilot company is asked whether
they will go on at the founders' price: the board's early signal.

A code is "P" and seven letters and digits that cannot be misread (no 0/O,
1/I/L) - never a team invitation's, whose codes are hexadecimal. A use of a
code and a place in the pilot are each taken in one atomic step, so two
registrations at the same moment never both get the last one.

A company's place in the pilot is kept apart from the company itself
(pilot_members), so the channel it came through - the owner of the
program's own label - never reaches the company's app with its details.
Nothing here reads what is in a company."""
import secrets
import uuid
from calendar import monthrange
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from pymongo.errors import DuplicateKeyError

from services import codes
from services.business_calendar import BUSINESS_TZ, add_months

PILOT_MONTHS = 3
PILOT_CREDITS = 80
DEFAULT_PLACES = 30
FOUNDER_PRICE_EUR = 5.90
FOUNDER_MONTHS = 12
# The sixth week: the owner is asked from its first day until they answer.
QUESTION_FROM_DAY = 35
ANSWERS = ("yes", "maybe", "no")
# The pilot agreement's version a company accepts by joining with a code
# (frontend/app/pilot-agreement.tsx) - change both together.
AGREEMENT_VERSION = "2026-12-09"

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
SETTINGS_ID = "pilot"
# What the company's own credits history says the program did.
BY_PROGRAM = "Фактура+"

INVITE_ONLY = "Регистрацията в момента е само с покана. Въведете кода, който сте получили."
CODE_USED_UP = "Този код за покана вече е използван докрай или е спрян."
PILOT_FULL = "Местата в пилота вече са заети."
ALREADY_IN_PILOT = "Фирмата ви вече е в пилота."
OWNER_ONLY = "Само собственикът на фирмата може да я включи в пилота."


class PilotRefused(Exception):
    """A code that cannot bring a company into the pilot, and why."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _utc(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def normalize_code(raw: Optional[str]) -> str:
    # Typed on a Bulgarian keyboard or with a space in it: the same code.
    return codes.clean(raw)


def looks_like_pilot_code(code: str) -> bool:
    return len(code) == CODE_LENGTH and code.startswith("P") and all(ch in CODE_ALPHABET for ch in code)


def new_code() -> str:
    return "P" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH - 1))


def months_later(moment: datetime, months: int) -> datetime:
    """The same day that many months on - or the month's last, when it is
    shorter (30 November from 31 August)."""
    year, month = add_months(moment.year, moment.month, months)
    return moment.replace(year=year, month=month, day=min(moment.day, monthrange(year, month)[1]))


def local_date_text(moment: datetime) -> str:
    return moment.astimezone(BUSINESS_TZ).strftime("%d.%m.%Y")


# ---------- settings ----------

async def _joined(db) -> int:
    return await db.pilot_members.count_documents({})


async def get_settings(db) -> Dict[str, Any]:
    """Whether registration needs a code, and the pilot's places. Until the
    owner of the program changes anything, registration stays open as it
    was, with DEFAULT_PLACES places."""
    doc = await db.app_settings.find_one({"_id": SETTINGS_ID})
    if doc is None:
        await db.app_settings.update_one(
            {"_id": SETTINGS_ID},
            {"$setOnInsert": {
                "invite_only": False, "places": DEFAULT_PLACES,
                "places_left": DEFAULT_PLACES - await _joined(db),
            }},
            upsert=True,
        )
        doc = await db.app_settings.find_one({"_id": SETTINGS_ID}) or {}
    return {
        "invite_only": bool(doc.get("invite_only")),
        "places": int(doc.get("places") or 0),
        "places_left": int(doc.get("places_left") or 0),
    }


async def update_settings(db, invite_only: Optional[bool] = None, places: Optional[int] = None) -> Dict[str, Any]:
    await get_settings(db)
    change: Dict[str, Any] = {}
    if invite_only is not None:
        change["invite_only"] = invite_only
    if places is not None:
        # The places still free follow from the companies already in.
        change["places"] = places
        change["places_left"] = places - await _joined(db)
    if change:
        await db.app_settings.update_one({"_id": SETTINGS_ID}, {"$set": change})
    return await get_settings(db)


# ---------- codes ----------

async def create_code(db, channel: str, uses: int, by: str) -> Dict[str, Any]:
    code = new_code()
    for _ in range(5):
        if not await db.pilot_codes.find_one({"code": code}, {"_id": 1}):
            break
        code = new_code()
    doc = {
        "id": str(uuid.uuid4()), "code": code, "channel": channel, "max_uses": uses, "uses": 0,
        "uses_left": uses, "active": True, "created_at": datetime.now(timezone.utc), "created_by": by,
    }
    await db.pilot_codes.insert_one(dict(doc))
    return doc


async def set_code_active(db, code_id: str, active: bool) -> Optional[Dict[str, Any]]:
    await db.pilot_codes.update_one({"id": code_id}, {"$set": {"active": active}})
    return await db.pilot_codes.find_one({"id": code_id}, {"_id": 0})


async def usable_code(db, raw: Optional[str]) -> Optional[Dict[str, Any]]:
    """The code, when it could still bring a company in - read only."""
    code = normalize_code(raw)
    if not looks_like_pilot_code(code):
        return None
    return await db.pilot_codes.find_one({"code": code, "active": True, "uses_left": {"$gt": 0}}, {"_id": 0})


async def is_pilot_code(db, raw: Optional[str]) -> bool:
    code = normalize_code(raw)
    return looks_like_pilot_code(code) and bool(await db.pilot_codes.find_one({"code": code}, {"_id": 1}))


async def take_place(db, raw: Optional[str]) -> Dict[str, Any]:
    """One use of the code and one of the pilot's places; PilotRefused,
    with nothing taken, when either has run out."""
    await get_settings(db)
    # The code as it was before this use - what is needed of it (its id,
    # the code, the channel) the use does not change.
    taken = await db.pilot_codes.find_one_and_update(
        {"code": normalize_code(raw), "active": True, "uses_left": {"$gt": 0}},
        {"$inc": {"uses_left": -1, "uses": 1}, "$set": {"last_used_at": datetime.now(timezone.utc)}},
        projection={"_id": 0},
    )
    if taken is None:
        raise PilotRefused(CODE_USED_UP)
    place = await db.app_settings.find_one_and_update(
        {"_id": SETTINGS_ID, "places_left": {"$gt": 0}}, {"$inc": {"places_left": -1}},
    )
    if place is None:
        await db.pilot_codes.update_one({"id": taken["id"]}, {"$inc": {"uses_left": 1, "uses": -1}})
        raise PilotRefused(PILOT_FULL)
    return taken


async def give_place_back(db, taken: Dict[str, Any]) -> None:
    """When the company the place was taken for did not come to be."""
    await db.pilot_codes.update_one({"id": taken["id"]}, {"$inc": {"uses_left": 1, "uses": -1}})
    await db.app_settings.update_one({"_id": SETTINGS_ID}, {"$inc": {"places_left": 1}})


def pilot_record(taken: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    joined = now or datetime.now(timezone.utc)
    return {
        "code_id": taken["id"], "code": taken["code"], "channel": taken["channel"],
        "joined_at": joined, "until": months_later(joined, PILOT_MONTHS),
        # Joining with the code is accepting the pilot agreement.
        "agreement": {"version": AGREEMENT_VERSION, "accepted_at": joined},
    }


async def start(db, credits, company_id: str, record: Dict[str, Any]) -> None:
    """The company in the pilot: its place, and its credits a month. A
    company has one place at most (a unique index): a second at the same
    moment fails here."""
    await db.pilot_members.insert_one({"company_id": company_id, **record})
    await credits.set_monthly(
        company_id, PILOT_CREDITS,
        f"Пилот: {PILOT_CREDITS} AI кредита на месец до {local_date_text(record['until'])}", BY_PROGRAM,
    )


async def join_with_code(db, credits, company_id: str, raw: Optional[str]) -> Dict[str, Any]:
    """An existing company into the pilot with a code typed in later, by
    its owner. PilotRefused when it cannot be."""
    if await db.pilot_members.find_one({"company_id": company_id}, {"_id": 1}):
        raise PilotRefused(ALREADY_IN_PILOT)
    taken = await take_place(db, raw)
    record = pilot_record(taken)
    try:
        await start(db, credits, company_id, record)
    except DuplicateKeyError:
        await give_place_back(db, taken)
        raise PilotRefused(ALREADY_IN_PILOT)
    except BaseException:
        await give_place_back(db, taken)
        raise
    return record


# ---------- the company's own view ----------

async def status_for(db, company_id: Optional[str], can_answer: bool, now: Optional[datetime] = None) -> Dict[str, Any]:
    """What the app shows a pilot company: until when, and whether to ask
    its owner the question of the sixth week. The channel stays with the
    owner of the program."""
    now = now or datetime.now(timezone.utc)
    pilot = await db.pilot_members.find_one({"company_id": company_id}, {"_id": 0}) if company_id else None
    joined, until = _utc((pilot or {}).get("joined_at")), _utc((pilot or {}).get("until"))
    if not pilot or joined is None or until is None:
        return {"in_pilot": False}
    answer = (pilot.get("answer") or {}).get("value")
    return {
        "in_pilot": True,
        "until": until,
        "days_left": max(0, (until - now).days),
        "credits": PILOT_CREDITS,
        "ask": can_answer and answer is None and (now - joined).days >= QUESTION_FROM_DAY and now < until,
        "answer": answer,
        "price_eur": FOUNDER_PRICE_EUR,
        "months": FOUNDER_MONTHS,
    }


async def save_answer(db, company_id: str, value: str, note: Optional[str], user_id: str) -> bool:
    result = await db.pilot_members.update_one(
        {"company_id": company_id},
        {"$set": {"answer": {
            "value": value, "note": note or None, "at": datetime.now(timezone.utc), "by": user_id,
        }}},
    )
    return result.matched_count > 0
