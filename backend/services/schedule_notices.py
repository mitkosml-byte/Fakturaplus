"""What a person is told when a shift of theirs changes or is cancelled -
the words of the note, in their language and on their clock (24 hours or
12 with AM/PM). The same words go in the push, in the note on their own
schedule and on their Home.

A notice keeps the shift as it was and as it is now (date, hours, how it
repeats); its words are written when it is shown, so they follow the
person's language and clock as they are then.

The pay for a period of theirs marked as paid - or no longer - is told the
same way; the amount only inside the app, never on a locked phone."""
from datetime import date, datetime, timezone
from typing import Any, Dict, Optional

from services.money_text import fmt_eur
from services.month_names import MONTHS_EN

# The kinds of notice besides a shift changed or cancelled ("change"): one's
# pay for a period marked as paid, and that mark taken back.
PAID = "paid"
PAID_UNDONE = "paid_undone"
PAY_KINDS = (PAID, PAID_UNDONE)


def kind(notice: Dict[str, Any]) -> str:
    return notice.get("kind") or "change"


def about_pay(notice: Dict[str, Any]) -> bool:
    return kind(notice) in PAY_KINDS

# When the person works: a change to anything else (a note, a rate) is not
# theirs to be told of.
WHEN_FIELDS = ("date", "start_time", "end_time", "repeat_pattern", "repeat_until")

WEEKDAYS_BG = ["понеделник", "вторник", "сряда", "четвъртък", "петък", "събота", "неделя"]
WEEKDAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# "всяка сряда", "всеки петък": сряда, събота and неделя are feminine.
FEMININE_WEEKDAYS = {2, 5, 6}


def shape(shift: Dict[str, Any]) -> Dict[str, Any]:
    """When the shift is: its date, hours and how it repeats."""
    pattern = shift.get("repeat_pattern") or "none"
    return {
        "date": shift.get("date"),
        "start_time": shift.get("start_time"),
        "end_time": shift.get("end_time"),
        "repeat_pattern": pattern,
        "repeat_until": shift.get("repeat_until") if pattern != "none" else None,
    }


def when_made(value: Any) -> Any:
    """The moment a change was made, marked as UTC - the store gives its
    times back without a zone, and the app shows them on its own clock."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    return value


def changed(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    return any(before.get(field) != after.get(field) for field in WHEN_FIELDS)


def link_date(notice: Dict[str, Any]) -> str:
    """The day to open the schedule on: the shift as it is now, or as it was;
    for pay, the first day of its period."""
    if about_pay(notice):
        return notice["period_start"]
    return (notice.get("after") or notice["before"])["date"]


def route(notice: Dict[str, Any]) -> str:
    """Where the notice opens: the week of the shift, or one's hours and pay."""
    if about_pay(notice):
        return "/work-schedule?tab=pay"
    return f"/work-schedule?date={link_date(notice)}"


def _clock(hhmm: str, twelve: bool) -> str:
    if not twelve:
        return hhmm
    hour, minute = (int(part) for part in hhmm.split(":"))
    return f"{hour % 12 or 12}:{minute:02d} {'PM' if hour >= 12 else 'AM'}"


def _hours(shift: Dict[str, Any], twelve: bool) -> str:
    return f"{_clock(shift['start_time'], twelve)}–{_clock(shift['end_time'], twelve)}"


def _short_date(iso: str) -> str:
    day = date.fromisoformat(iso)
    return f"{day.day}.{day.month:02d}"


def _day(iso: str, english: bool) -> str:
    """"петък, 18.12" - "Friday 18 December"."""
    day = date.fromisoformat(iso)
    if english:
        return f"{WEEKDAYS_EN[day.weekday()]} {day.day} {MONTHS_EN[day.month - 1]}"
    return f"{WEEKDAYS_BG[day.weekday()]}, {_short_date(iso)}"


def _on_day(iso: str, english: bool) -> str:
    """"в петък, 18.12", "във вторник, 15.12" - "on Friday 18 December"."""
    if english:
        return f"on {_day(iso, True)}"
    preposition = "във" if date.fromisoformat(iso).weekday() == 1 else "в"
    return f"{preposition} {_day(iso, False)}"


def _ordinal_bg(number: int) -> str:
    """The day of a month as "на 18-о число": "1-во", "2-ро", "7-мо", "18-то"."""
    if number % 100 in (11, 12, 17, 18):
        return f"{number}-то"
    return f"{number}-" + {1: "во", 2: "ро", 7: "мо", 8: "мо"}.get(number % 10, "то")


def _ordinal_en(number: int) -> str:
    suffix = "th" if number % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _series(shift: Dict[str, Any], english: bool) -> str:
    """"всеки петък от 18.12 до 31.12" - "every Friday from 18.12 to 31.12"."""
    anchor = date.fromisoformat(shift["date"])
    pattern = shift.get("repeat_pattern")
    if pattern == "daily":
        every = "every day" if english else "всеки ден"
    elif pattern == "weekly":
        weekday = anchor.weekday()
        if english:
            every = f"every {WEEKDAYS_EN[weekday]}"
        else:
            every = f"{'всяка' if weekday in FEMININE_WEEKDAYS else 'всеки'} {WEEKDAYS_BG[weekday]}"
    else:
        every = (f"every month on the {_ordinal_en(anchor.day)}" if english
                 else f"всеки месец на {_ordinal_bg(anchor.day)} число")
    span = f"from {_short_date(shift['date'])}" if english else f"от {_short_date(shift['date'])}"
    if shift.get("repeat_until"):
        span += f" to {_short_date(shift['repeat_until'])}" if english else f" до {_short_date(shift['repeat_until'])}"
    return f"{every} {span}"


def _repeats(shift: Dict[str, Any]) -> bool:
    return (shift.get("repeat_pattern") or "none") != "none"


def _when(shift: Dict[str, Any], english: bool, twelve: bool) -> str:
    """"петък, 18.12, 08:45–14:00" or "всеки петък от 18.12 до 31.12, 08:45–14:00"."""
    days = _series(shift, english) if _repeats(shift) else _day(shift["date"], english)
    return f"{days}, {_hours(shift, twelve)}"


def _span(notice: Dict[str, Any]) -> str:
    """"1.12 – 7.12", "18.12"; with the years when they are not one."""
    start, end = date.fromisoformat(notice["period_start"]), date.fromisoformat(notice["period_end"])
    if start == end:
        return _short_date(notice["period_start"])
    if start.year != end.year:
        return f"{_short_date(notice['period_start'])}.{start.year} – {_short_date(notice['period_end'])}.{end.year}"
    return f"{_short_date(notice['period_start'])} – {_short_date(notice['period_end'])}"


def _pay_text(notice: Dict[str, Any], english: bool, amount: bool) -> str:
    span = _span(notice)
    if kind(notice) == PAID_UNDONE:
        return (f"Your pay for {span} is no longer marked as paid." if english
                else f"Заплащането Ви за {span} вече не е отбелязано като платено.")
    sum_text = f": {fmt_eur(notice.get('amount'), english)}." if amount else "."
    return (f"Your pay for {span} has been marked as paid{sum_text}" if english
            else f"Заплащането Ви за {span} е отбелязано като платено{sum_text}")


def text(notice: Dict[str, Any], english: bool = False, twelve: bool = False, amount: bool = True) -> str:
    """The note itself, e.g. "Смяната Ви в петък, 18.12 е променена:
    08:45–14:00 → 09:00–15:00." For pay, its amount only when asked for
    (amount=False for a push, which a locked phone shows to anyone)."""
    if about_pay(notice):
        return _pay_text(notice, english, amount)
    before: Dict[str, Any] = notice["before"]
    after: Optional[Dict[str, Any]] = notice.get("after")
    if after is None:
        if _repeats(before):
            return (f"Your shift {_series(before, True)} ({_hours(before, twelve)}) has been cancelled." if english
                    else f"Смяната Ви {_series(before, False)} ({_hours(before, twelve)}) е отменена.")
        return (f"Your shift {_on_day(before['date'], True)} ({_hours(before, twelve)}) has been cancelled." if english
                else f"Смяната Ви {_on_day(before['date'], False)} ({_hours(before, twelve)}) е отменена.")
    if not _repeats(before) and not _repeats(after):
        if before["date"] == after["date"]:
            return (f"Your shift {_on_day(after['date'], True)} has changed: "
                    f"{_hours(before, twelve)} → {_hours(after, twelve)}." if english
                    else f"Смяната Ви {_on_day(after['date'], False)} е променена: "
                    f"{_hours(before, twelve)} → {_hours(after, twelve)}.")
        return (f"Your shift {_on_day(before['date'], True)} ({_hours(before, twelve)}) has moved to "
                f"{_day(after['date'], True)} ({_hours(after, twelve)})." if english
                else f"Смяната Ви {_on_day(before['date'], False)} ({_hours(before, twelve)}) е преместена "
                f"{_on_day(after['date'], False)} ({_hours(after, twelve)}).")
    return (f"Your shift has changed. It was: {_when(before, True, twelve)}. Now: {_when(after, True, twelve)}." if english
            else f"Смяната Ви е променена. Беше: {_when(before, False, twelve)}. Сега: {_when(after, False, twelve)}.")
