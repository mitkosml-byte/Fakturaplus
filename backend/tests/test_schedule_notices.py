"""A person is told when a shift of theirs changes or is cancelled: a note
kept until they have seen it (on their schedule and their Home) and a push,
in their language and on their clock. Not of a new shift, a note or a rate,
nor of their own change; a person of the team without an account cannot be
told, and the one who changed it hears so. November 2026, so the clock
never matters. Invented people only."""
import asyncio

import pytest

import server
from services import push_service
from tests.test_whole_program_fixes import _company, _user

FRIDAY = "2026-11-06"
SATURDAY = "2026-11-07"


@pytest.fixture(autouse=True)
def _no_limits(monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)


@pytest.fixture()
def pushes(monkeypatch):
    sent = []

    async def capture(db, user_id, title, body, data=None):
        sent.append({"user_id": user_id, "title": title, "body": body, "data": data})
    monkeypatch.setattr(push_service, "send_to_user", capture)
    return sent


def _shift(client, owner, key, day=FRIDAY, start="08:45", end="14:00", **more):
    reply = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": key, "date": day, "start_time": start, "end_time": end, **more})
    assert reply.status_code == 200, reply.text
    return reply.json()


def _notices(client, headers, english=False):
    reply = client.get("/api/schedule/notices", headers={**headers, "X-App-Language": "en" if english else "bg"})
    assert reply.status_code == 200, reply.text
    return reply.json()["notices"]


def test_a_changed_shift_is_told_to_its_person_until_seen(client, pushes):
    company_id, _, owner = _company()
    mila_id, mila = _user(company_id, "staff", [], "Мила Примерова")
    shift = _shift(client, owner, mila_id)
    # A new shift is not a change.
    assert _notices(client, mila) == [] and pushes == []

    changed = client.put(f"/api/schedule/shifts/{shift['id']}", headers=owner, json={"start_time": "09:00", "end_time": "15:00"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["notice"] == "sent"
    [notice] = _notices(client, mila)
    assert notice["text"] == "Смяната Ви в петък, 6.11 е променена: 08:45–14:00 → 09:00–15:00."
    assert (notice["by_name"], notice["date"]) == ("Собственик", FRIDAY)
    # In English, and on her own 12-hour clock.
    asyncio.run(server.db.users.update_one({"user_id": mila_id}, {"$set": {"time_format": "12h"}}))
    assert _notices(client, mila, english=True)[0]["text"] == (
        "Your shift on Friday 6 November has changed: 8:45 AM–2:00 PM → 9:00 AM–3:00 PM.")
    asyncio.run(server.db.users.update_one({"user_id": mila_id}, {"$set": {"time_format": "24h"}}))
    # A push to her devices, that opens her schedule on that week.
    [push] = pushes
    assert (push["user_id"], push["title"]) == (mila_id, "Промяна в графика")
    assert push["body"] == notice["text"] and push["data"] == {"type": "schedule", "route": f"/work-schedule?date={FRIDAY}"}

    # A note or a rate is not hers to be told of.
    quiet = client.put(f"/api/schedule/shifts/{shift['id']}", headers=owner, json={"note": "каса", "hourly_rate": 9})
    assert quiet.json()["notice"] is None and len(_notices(client, mila)) == 1

    # Moved to another day: from where to where.
    moved = client.put(f"/api/schedule/shifts/{shift['id']}", headers=owner, json={"date": SATURDAY})
    assert moved.json()["notice"] == "sent"
    assert _notices(client, mila)[0]["text"] == (
        "Смяната Ви в петък, 6.11 (09:00–15:00) е преместена в събота, 7.11 (09:00–15:00).")

    # On her Home too, the newest first.
    signals = client.get("/api/proactive/signals?lang=bg", headers=mila).json()["signals"]
    [card] = [s for s in signals if s["key"] == "schedule_changes"]
    assert card["title"] == "Графикът Ви е променен" and card["route"] == f"/work-schedule?date={SATURDAY}"
    assert card["detail"].startswith("Смяната Ви в петък, 6.11 (09:00–15:00) е преместена") and card["detail"].endswith("И още 1 промяна.")

    # The moment of each change, marked as UTC for the app's own clock.
    shown = [n["id"] for n in _notices(client, mila)]
    assert all(n["created_at"].endswith("+00:00") for n in _notices(client, mila))
    # Seen: those she was shown - nobody else can mark hers.
    assert client.post("/api/schedule/notices/seen", headers=owner, json={"ids": shown}).json() == {"seen": 0}
    assert client.post("/api/schedule/notices/seen", headers=mila, json={"ids": shown[:1]}).json() == {"seen": 1}
    assert [n["id"] for n in _notices(client, mila)] == shown[1:]
    assert client.post("/api/schedule/notices/seen", headers=mila, json={"ids": shown}).json() == {"seen": 1}
    assert _notices(client, mila) == []
    signals = client.get("/api/proactive/signals?lang=bg", headers=mila).json()["signals"]
    assert not [s for s in signals if s["key"] == "schedule_changes"]

    # Cancelled.
    gone = client.delete(f"/api/schedule/shifts/{shift['id']}", headers=owner)
    assert gone.status_code == 200 and gone.json()["notice"] == "sent"
    assert _notices(client, mila)[0]["text"] == "Смяната Ви в събота, 7.11 (09:00–15:00) е отменена."
    # Nobody else's.
    assert _notices(client, owner) == []


def test_one_day_of_a_series_and_the_whole_series(client, pushes):
    company_id, _, owner = _company()
    ivan_id, ivan = _user(company_id, "staff", [], "Иван Почасов")
    series = _shift(client, owner, ivan_id, day="2026-11-04", start="12:00", end="19:00",
                    repeat_pattern="weekly", repeat_until="2026-11-25")

    # Only this Wednesday: the day made a shift of its own, then changed.
    one = client.post(f"/api/schedule/shifts/{series['id']}/occurrences/2026-11-11/detach", headers=owner).json()
    assert _notices(client, ivan) == []
    client.put(f"/api/schedule/shifts/{one['id']}", headers=owner, json={"start_time": "13:00"})
    assert _notices(client, ivan)[0]["text"] == "Смяната Ви в сряда, 11.11 е променена: 12:00–19:00 → 13:00–19:00."

    # The whole series: was and is now.
    client.put(f"/api/schedule/shifts/{series['id']}", headers=owner, json={"end_time": "18:00"})
    assert _notices(client, ivan)[0]["text"] == (
        "Смяната Ви е променена. Беше: всяка сряда от 4.11 до 10.11, 12:00–19:00. "
        "Сега: всяка сряда от 4.11 до 10.11, 12:00–18:00.")
    client.delete(f"/api/schedule/shifts/{series['id']}", headers=owner)
    assert _notices(client, ivan)[0]["text"] == "Смяната Ви всяка сряда от 4.11 до 10.11 (12:00–18:00) е отменена."


def test_no_account_and_ones_own_change(client, pushes):
    company_id, owner_id, owner = _company()
    person = client.post("/api/employees", headers=owner, json={"name": "Петя Почасова"})
    assert person.status_code == 200, person.text
    shift = _shift(client, owner, f"person:{person.json()['id']}")
    # A person of the team without an account: nobody to tell - and said so.
    reply = client.put(f"/api/schedule/shifts/{shift['id']}", headers=owner, json={"start_time": "10:00"})
    assert reply.json()["notice"] == "no_account"
    assert client.delete(f"/api/schedule/shifts/{shift['id']}", headers=owner).json()["notice"] == "no_account"

    # One's own shift: no note to oneself.
    own = _shift(client, owner, owner_id)
    assert client.put(f"/api/schedule/shifts/{own['id']}", headers=owner, json={"start_time": "10:00"}).json()["notice"] is None
    assert _notices(client, owner) == [] and pushes == []
    assert asyncio.run(server.db.schedule_notices.count_documents({"company_id": company_id})) == 0


def test_a_deleted_account_leaves_no_name_behind(client, pushes):
    company_id, _, owner = _company()
    mila_id, mila = _user(company_id, "staff", [], "Мила Примерова")
    ivan_id, ivan = _user(company_id, "manager", ["manage_budget"], "Иван Почасов")
    shift = _shift(client, owner, mila_id)
    changed = client.put(f"/api/schedule/shifts/{shift['id']}", headers=ivan, json={"end_time": "15:00"})
    assert changed.status_code == 200 and changed.json()["notice"] == "sent", changed.text
    assert _notices(client, mila)[0]["by_name"] == "Иван Почасов"

    # The one who changed it goes: the change stays for her, without his name.
    gone = client.post("/api/auth/delete-account", headers=ivan, json={})
    assert gone.status_code == 200, gone.text
    [notice] = _notices(client, mila)
    assert notice["by_name"] == "" and notice["text"] == "Смяната Ви в петък, 6.11 е променена: 08:45–14:00 → 08:45–15:00."

    # Hers go with her own account.
    assert client.post("/api/auth/delete-account", headers=mila, json={}).status_code == 200
    assert asyncio.run(server.db.schedule_notices.count_documents({"user_id": mila_id})) == 0
