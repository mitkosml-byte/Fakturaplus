"""Each person's own money (routers/my_money) is kept sealed in the
database: what they enter is locked with AES-GCM before it is stored, bound
to its person, so a copy of the database, a log or a stray export shows
ciphertext - and one person's record cannot be passed off as another's.

The key comes from MY_MONEY_KEY in the server's environment, kept apart from
the database: 32 bytes in base64 (Render's "Generate"), or any text of at
least 32 characters, taken through SHA-256. Without it, a key the server made
once is kept in the database (app_settings) - weaker: it guards against a
stray collection, not a copy of the whole database - and the server says so
in its log. Every value names the key that sealed it, so a key set later
does not lock out what was sealed before it; new values take the stronger
one."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from typing import Any, Dict

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger(__name__)

ENV_KEY = "MY_MONEY_KEY"
SETTINGS_ID = "my_money_key"
PREFIX = "mm1"
NONCE_BYTES = 12

# The database's own key, by database (tests swap the database).
_kept: Dict[int, bytes] = {}
_warned = False


class Unreadable(ValueError):
    """A value that is not one of ours, or not this person's."""


def _env_key() -> bytes | None:
    text = os.environ.get(ENV_KEY, "").strip()
    if not text:
        return None
    try:
        raw = base64.b64decode(text, validate=True)
    except ValueError:
        raw = b""
    if len(raw) == 32:
        return raw
    if len(text) >= 32:
        return hashlib.sha256(text.encode("utf-8")).digest()
    logger.error(f"{ENV_KEY} is too short (32 characters at least) - the database's own key is used")
    return None


async def _db_key(db) -> bytes:
    global _warned
    kept = _kept.get(id(db))
    if kept:
        return kept
    doc = await db.app_settings.find_one({"_id": SETTINGS_ID})
    if not doc:
        try:
            await db.app_settings.insert_one({"_id": SETTINGS_ID, "key": base64.b64encode(os.urandom(32)).decode("ascii")})
        except DuplicateKeyError:
            pass  # another server made it a moment before
        doc = await db.app_settings.find_one({"_id": SETTINGS_ID})
    key = base64.b64decode(doc["key"])
    _kept[id(db)] = key
    if not _env_key() and not _warned:
        _warned = True
        logger.warning(f"{ENV_KEY} is not set: personal money is sealed with a key kept in the database")
    return key


async def _keys(db) -> Dict[str, bytes]:
    keys = {"d": await _db_key(db)}
    env = _env_key()
    if env:
        keys["e"] = env
    return keys


def _bound(user_id: str) -> bytes:
    return f"my-money:{user_id}".encode("utf-8")


async def seal(db, user_id: str, value: Any) -> str:
    keys = await _keys(db)
    kid = "e" if "e" in keys else "d"
    nonce = os.urandom(NONCE_BYTES)
    body = AESGCM(keys[kid]).encrypt(nonce, json.dumps(value, ensure_ascii=False).encode("utf-8"), _bound(user_id))
    return f"{PREFIX}:{kid}:{base64.b64encode(nonce + body).decode('ascii')}"


async def open_sealed(db, user_id: str, text: Any) -> Any:
    if not isinstance(text, str) or not text.startswith(f"{PREFIX}:"):
        raise Unreadable("not sealed")
    try:
        _, kid, payload = text.split(":", 2)
        raw = base64.b64decode(payload)
    except ValueError as error:
        raise Unreadable("broken") from error
    key = (await _keys(db)).get(kid)
    if key is None:
        raise Unreadable(f"no key {kid!r} - {ENV_KEY} was taken away")
    try:
        data = AESGCM(key).decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _bound(user_id))
    except InvalidTag as error:
        raise Unreadable("not this person's, or altered") from error
    return json.loads(data.decode("utf-8"))
