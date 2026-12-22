"""The work schedule as a week is filled in: one shift for a person on
several days at once, last week's shifts again, one day of a repeating
shift changed or removed alone, clock times checked, the person's own
24-hour or 12-hour clock - and a shift is only ever the one person's it was
made for. Weeks in November 2026, so the clock never matters. Invented
people only."""
import asyncio

import pytest

import server
from tests.test_whole_program_fixes import _company

WEEK = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-07", "2026-11-08"]
NEXT_WEEK = ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15"]


@pytest.fixture(autouse=True)
def _no_limits(monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)


def _person(client, owner, name):
    reply = client.post("/api/employees", headers=owner, json={"name": name})
    assert reply.status_code == 200, reply.text
    return f"person:{reply.json()['id']}", reply.json()["id"]


def _week(client, owner, start, end, key=None):
    query = f"/api/schedule/shifts?start={start}&end={end}" + (f"&user_id={key}" if key else "")
    reply = client.get(query, headers=owner)
    assert reply.status_code == 200, reply.text
    return reply.json()["occurrences"]


def test_one_shift_on_several_days_for_one_person_only(client):
    _, _, owner = _company()
    maria, _ = _person(client, owner, "Мария Примерова")
    mila, _ = _person(client, owner, "Мила Примерова")

    reply = client.post("/api/schedule/shifts/bulk", headers=owner, json={
        "user_ids": [maria], "dates": WEEK[:5], "start_time": "08:00", "end_time": "16:00"})
    assert reply.status_code == 200, reply.text
    assert (len(reply.json()["created"]), reply.json()["skipped"]) == (5, 0)

    # Hers, on each of the five days - and nobody else's.
    seen = _week(client, owner, WEEK[0], WEEK[-1])
    assert sorted((o["user_id"], o["date"], o["start_time"], o["end_time"]) for o in seen) == [
        (maria, day, "08:00", "16:00") for day in WEEK[:5]]
    assert _week(client, owner, WEEK[0], WEEK[-1], key=mila) == []

    # A second tap makes no second, identical shift; another time does.
    again = client.post("/api/schedule/shifts/bulk", headers=owner, json={
        "user_ids": [maria], "dates": WEEK[:2], "start_time": "08:00", "end_time": "16:00"}).json()
    assert (again["created"], again["skipped"]) == ([], 2)
    evening = client.post("/api/schedule/shifts/bulk", headers=owner, json={
        "user_ids": [maria], "dates": [WEEK[0]], "start_time": "18:00", "end_time": "22:00"}).json()
    assert len(evening["created"]) == 1

    # Each is a shift of its own: removed one by one.
    tuesday = next(o for o in _week(client, owner, WEEK[1], WEEK[1]))
    assert client.delete(f"/api/schedule/shifts/{tuesday['shift_id']}", headers=owner).status_code == 200
    assert sorted(o["date"] for o in _week(client, owner, WEEK[0], WEEK[-1], key=maria)) == [
        WEEK[0], WEEK[0], WEEK[2], WEEK[3], WEEK[4]]


def test_any_week_is_read_past_or_ahead(client):
    _, _, owner = _company()
    maria, _ = _person(client, owner, "Мария Примерова")
    for day in ("2026-01-05", "2026-11-30", "2027-06-07"):
        assert client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": maria, "date": day, "start_time": "09:00", "end_time": "17:00"}).status_code == 200
    for day in ("2026-01-05", "2026-11-30", "2027-06-07"):
        assert [o["date"] for o in _week(client, owner, day, day)] == [day]


def test_last_weeks_shifts_again(client):
    _, _, owner = _company()
    maria, _ = _person(client, owner, "Мария Примерова")
    mila, mila_id = _person(client, owner, "Мила Примерова")
    gone, gone_id = _person(client, owner, "Петър Напуснал")
    radka, _ = _person(client, owner, "Радка Сутрешна")

    def add(key, day, start="08:00", end="16:00", **extra):
        reply = client.post("/api/schedule/shifts", headers=owner, json={
            "user_id": key, "date": day, "start_time": start, "end_time": end, **extra})
        assert reply.status_code == 200, reply.text

    add(maria, WEEK[0], hourly_rate=12, note="каса")
    add(maria, WEEK[0], "17:00", "21:00")            # a split shift: both come along
    add(maria, WEEK[2])
    add(mila, WEEK[1], "16:00", "00:00")             # over midnight
    add(mila, WEEK[3])
    add(gone, WEEK[4])
    # Every day of both weeks, repeating: the new week has it already.
    add(radka, WEEK[0], "06:00", "10:00", repeat_pattern="daily", repeat_until=NEXT_WEEK[-1])
    # Already in the new week: Mila's Thursday stays as it is.
    add(mila, NEXT_WEEK[3], "10:00", "14:00")
    # Mila is on leave on the new Tuesday.
    assert client.post("/api/employees/leave", headers=owner, json={
        "employee_id": mila_id, "leave_type": "paid", "start_date": NEXT_WEEK[1], "end_date": NEXT_WEEK[1]}).status_code == 200
    # Petar left the team.
    assert client.put(f"/api/employees/{gone_id}", headers=owner, json={"active": False}).status_code == 200

    reply = client.post("/api/schedule/copy-week", headers=owner, json={"from_start": WEEK[0], "to_start": NEXT_WEEK[0]})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"created": 3, "skipped_busy": 8, "skipped_leave": 1}

    copied = _week(client, owner, NEXT_WEEK[0], NEXT_WEEK[-1])
    assert sorted((o["user_id"], o["date"], o["start_time"], o["end_time"], o["hourly_rate"], o["note"])
                  for o in copied if o["repeat_pattern"] == "none") == sorted([
        (maria, NEXT_WEEK[0], "08:00", "16:00", 12, "каса"),
        (maria, NEXT_WEEK[0], "17:00", "21:00", None, None),
        (maria, NEXT_WEEK[2], "08:00", "16:00", None, None),
        (mila, NEXT_WEEK[3], "10:00", "14:00", None, None),
    ])
    # Radka's repeating shift is not doubled.
    assert len([o for o in copied if o["user_id"] == radka]) == 7

    # A second copy finds every day taken.
    second = client.post("/api/schedule/copy-week", headers=owner, json={"from_start": WEEK[0], "to_start": NEXT_WEEK[0]}).json()
    assert second["created"] == 0

    # Only for the people chosen.
    only = client.post("/api/schedule/copy-week", headers=owner, json={
        "from_start": WEEK[0], "to_start": "2026-11-16", "user_ids": [mila]}).json()
    assert only["created"] == 2
    assert {o["user_id"] for o in _week(client, owner, "2026-11-16", "2026-11-22") if o["repeat_pattern"] == "none"} == {mila}

    assert client.post("/api/schedule/copy-week", headers=owner, json={"from_start": WEEK[0], "to_start": WEEK[0]}).status_code == 400


def test_one_day_of_a_repeating_shift_alone(client):
    _, _, owner = _company()
    maria, _ = _person(client, owner, "Мария Примерова")
    series = client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": maria, "date": "2026-11-02", "start_time": "08:00", "end_time": "16:00",
        "repeat_pattern": "weekly", "repeat_until": "2026-11-30"}).json()
    mondays = ["2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"]
    # Corrected hours on two Mondays stay with their days.
    for day, hours in (("2026-11-16", 6), ("2026-11-23", 7)):
        assert client.put(f"/api/schedule/shifts/{series['id']}/occurrences/{day}/adjustment", headers=owner, json={
            "actual_hours": hours, "reason": "по-рано"}).status_code == 200

    reply = client.post(f"/api/schedule/shifts/{series['id']}/occurrences/2026-11-16/detach", headers=owner)
    assert reply.status_code == 200, reply.text
    day_only = reply.json()
    assert (day_only["date"], day_only["repeat_pattern"], day_only["user_id"]) == ("2026-11-16", "none", maria)

    seen = _week(client, owner, "2026-11-01", "2026-11-30", key=maria)
    assert [o["date"] for o in seen] == mondays
    assert {o["date"]: o["hours"] for o in seen} == {
        "2026-11-02": 8, "2026-11-09": 8, "2026-11-16": 6, "2026-11-23": 7, "2026-11-30": 8}
    assert next(o for o in seen if o["date"] == "2026-11-16")["shift_id"] == day_only["id"]

    # That Monday changed alone, then removed alone.
    assert client.put(f"/api/schedule/shifts/{day_only['id']}", headers=owner, json={"start_time": "10:00"}).status_code == 200
    assert [(o["date"], o["start_time"]) for o in _week(client, owner, "2026-11-16", "2026-11-16")] == [("2026-11-16", "10:00")]
    assert client.delete(f"/api/schedule/shifts/{day_only['id']}", headers=owner).status_code == 200
    assert [o["date"] for o in _week(client, owner, "2026-11-01", "2026-11-30", key=maria)] == [
        "2026-11-02", "2026-11-09", "2026-11-23", "2026-11-30"]
    # Its corrected hours went with it.
    assert asyncio.run(server.db.shift_adjustments.count_documents({"shift_id": day_only["id"]})) == 0
    assert asyncio.run(server.db.shift_adjustments.count_documents({"date": "2026-11-23"})) == 1

    # The first day of a series: the series begins with the next.
    first = client.post(f"/api/schedule/shifts/{series['id']}/occurrences/2026-11-02/detach", headers=owner).json()
    assert first["date"] == "2026-11-02"
    assert [o["date"] for o in _week(client, owner, "2026-11-01", "2026-11-30", key=maria)] == [
        "2026-11-02", "2026-11-09", "2026-11-23", "2026-11-30"]

    # A day that is not one of the shift's.
    assert client.post(f"/api/schedule/shifts/{series['id']}/occurrences/2026-11-04/detach", headers=owner).status_code == 400
    # A one-off is its own already.
    assert client.post(f"/api/schedule/shifts/{first['id']}/occurrences/2026-11-02/detach", headers=owner).json()["id"] == first["id"]


def test_clock_times_and_an_edit_that_takes_the_rate_away(client):
    _, _, owner = _company()
    maria, maria_id = _person(client, owner, "Мария Примерова")

    def shift(**body):
        return client.post("/api/schedule/shifts", headers=owner, json={"user_id": maria, "date": WEEK[0], **body})

    assert shift(start_time="25:00", end_time="16:00").status_code == 400
    assert shift(start_time="8:00", end_time="16:00").status_code == 400
    assert shift(start_time="08:00", end_time="08:00").status_code == 400
    assert client.post("/api/schedule/shifts", headers=owner, json={
        "user_id": maria, "date": "2026-13-01", "start_time": "08:00", "end_time": "16:00"}).status_code == 400
    assert client.post("/api/schedule/shifts/bulk", headers=owner, json={
        "user_ids": [maria], "dates": [WEEK[0]], "start_time": "08:00", "end_time": "24:00"}).status_code == 400
    assert client.post("/api/schedule/shifts/bulk", headers=owner, json={
        "user_ids": ["person:nobody"], "dates": [WEEK[0]], "start_time": "08:00", "end_time": "16:00"}).status_code == 404

    night = shift(start_time="22:00", end_time="06:00", hourly_rate=14, note="нощна").json()
    assert _week(client, owner, WEEK[0], WEEK[0])[0]["hours"] == 8

    # Paid by the hour on the card: the shift's own rate taken away, the card's applies.
    assert client.put(f"/api/employees/{maria_id}", headers=owner, json={
        "agreement_type": "hourly", "hourly_rate": 9}).status_code == 200
    assert _week(client, owner, WEEK[0], WEEK[0])[0]["hourly_rate"] == 14
    assert client.put(f"/api/schedule/shifts/{night['id']}", headers=owner, json={"hourly_rate": None, "note": None}).status_code == 200
    occurrence = _week(client, owner, WEEK[0], WEEK[0])[0]
    assert (occurrence["hourly_rate"], occurrence["rate_from_card"], occurrence["note"]) == (9, True, None)
    # Not sent: kept.
    assert client.put(f"/api/schedule/shifts/{night['id']}", headers=owner, json={"end_time": "07:00"}).status_code == 200
    assert _week(client, owner, WEEK[0], WEEK[0])[0]["hours"] == 9
    assert client.put(f"/api/schedule/shifts/{night['id']}", headers=owner, json={"end_time": "7:00"}).status_code == 400

    # A repeating shift made a single one forgets its end.
    weekly = shift(start_time="08:00", end_time="12:00", repeat_pattern="weekly", repeat_until=NEXT_WEEK[0]).json()
    assert client.put(f"/api/schedule/shifts/{weekly['id']}", headers=owner, json={"repeat_pattern": "none"}).json()["repeat_until"] is None


def test_the_persons_own_clock(client):
    _, _, owner = _company()
    assert client.get("/api/auth/me", headers=owner).json()["time_format"] is None
    assert client.put("/api/auth/me/time-format", headers=owner, json={"time_format": "12h"}).json() == {"time_format": "12h"}
    assert client.get("/api/auth/me", headers=owner).json()["time_format"] == "12h"
    assert client.put("/api/auth/me/time-format", headers=owner, json={"time_format": "AM"}).status_code == 422
