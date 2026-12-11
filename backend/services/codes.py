"""Codes people pass from one phone to another: a team's invitation, a code
for the pilot.

A code read off one screen and typed on another goes wrong in the same few
ways. A Bulgarian keyboard gives Cyrillic letters that look just like the
Latin ones (А, В, С, Е...) or sit on their keys (Б, Ц, Д, Ф). A space, a
dash or a dot comes along. An invitation's code has only the digits and
A-F, so an O typed for a 0 can only mean the 0. clean() and invitation()
take all of that away; the code a business made is never changed."""
from __future__ import annotations

import re
from typing import Optional

INVITATION_LENGTH = 8
_HEX = set("0123456789ABCDEF")

# Cyrillic capitals that look like Latin ones, and the ones on the keys of
# B, C, D and F of the phonetic keyboard.
_LATIN = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K", "М": "M", "О": "O",
    "Р": "P", "Т": "T", "Х": "X", "У": "Y", "Б": "B", "Ц": "C", "Д": "D", "Ф": "F",
})


def clean(raw: Optional[str]) -> str:
    """The code in capital Latin letters and digits, nothing else."""
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper().translate(_LATIN))


def invitation(raw: Optional[str]) -> str:
    """A team invitation's code as it was made: clean(), and an O, I or L
    read as the 0 or 1 it can only be - when that makes one."""
    code = clean(raw)
    fixed = code.replace("O", "0").replace("I", "1").replace("L", "1")
    return fixed if len(fixed) == INVITATION_LENGTH and set(fixed) <= _HEX else code
