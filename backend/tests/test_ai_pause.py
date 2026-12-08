"""The emergency pause of AI for the pilot's companies: by the owner of the
program with a reason, and by itself near the month's AI budget. Paused, a
trial company's AI actions are refused before a credit is taken or the AI
is asked, and the program's own AI leaves it out; a company outside the
pilot goes on. Invented data only."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import server
from routers import day_card
from services import ai_cost, ai_pause, pilot

from .test_operator import _company, _person


def _run(coro):
    return asyncio.run(coro)


class _Runner:
    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        yield SimpleNamespace(model="claude-opus-5-5", usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                              stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Отговор.")])


@pytest.fixture(autouse=True)
def _clean(client, monkeypatch):
    monkeypatch.setattr(server.limiter, "enabled", False)

    def clear():
        _run(server.db.app_settings.delete_many({"_id": ai_pause.PAUSE_ID}))
        _run(server.db.pilot_members.delete_many({}))
        ai_cost.forget()
        client.cookies.clear()

    clear()
    yield
    clear()


@pytest.fixture
def ai(monkeypatch):
    """The AI, answering every question; what it was asked is kept."""
    asked = []

    def tool_runner(**kwargs):
        asked.append(kwargs)
        return _Runner()

    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    monkeypatch.setattr(server, "anthropic_client", SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(tool_runner=tool_runner))))
    return asked


@pytest.fixture
def operator(monkeypatch):
    person = _run(_person(_run(_company("Пауза Оператор ООД")), second_step=True))
    monkeypatch.setattr(server, "ADMIN_EMAIL", person["email"])
    return person


def _in_pilot(company_id: str) -> None:
    joined = datetime.now(timezone.utc) - timedelta(days=10)
    _run(server.db.pilot_members.insert_one({
        "company_id": company_id, "code_id": "x", "code": "PTESTKOD", "channel": "Група",
        "joined_at": joined, "until": pilot.months_later(joined, 3),
    }))


def _ask(client, headers):
    return client.post("/api/ai/ask-my-numbers", headers=headers,
                       json={"question": "Колко продадох вчера?", "history": [], "language": "bg"})


def _left(company_id: str) -> int:
    return _run(server.scan_credit_service.get_balance_summary(company_id, ""))["total_remaining"]


def test_the_owner_pauses_the_pilots_ai_and_lets_it_run_again(client, operator, ai):
    trial_id = _run(_company("Пауза Пилот ООД"))
    _in_pilot(trial_id)
    trial = _run(_person(trial_id))
    own = _run(_person(_run(_company("Пауза Собствена ООД"))))

    path = "/api/operator/pilot/ai-pause"
    assert client.put(path, headers=trial["headers"], json={"paused": True, "reason": "Проверка"}).status_code == 403
    assert client.put(path, headers=operator["headers"], json={}).status_code == 400
    no_reason = client.put(path, headers=operator["headers"], json={"paused": True, "reason": " "})
    assert no_reason.status_code == 400 and no_reason.json()["detail"] == "Напишете защо спирате AI."

    paused = client.put(path, headers=operator["headers"], json={"paused": True, "reason": "Разходът расте"})
    assert paused.status_code == 200
    assert paused.json()["paused"] is True and paused.json()["in_effect"] is True
    assert paused.json()["reason"] == "Разходът расте"

    # The pilot's company: refused before a credit is taken or the AI asked.
    before, calls = _left(trial_id), len(ai)
    refused = _ask(client, trial["headers"])
    assert refused.status_code == 503 and refused.json()["detail"] == ai_pause.AI_PAUSED
    assert _left(trial_id) == before and len(ai) == calls
    assert client.get("/api/pilot/status", headers=trial["headers"]).json()["ai_paused"] is True
    # A company outside the pilot goes on.
    assert _ask(client, own["headers"]).status_code == 200

    # Shown in the panel, on every tab.
    me = client.get("/api/operator/me", headers=operator["headers"]).json()
    assert me["ai_pause"]["in_effect"] is True
    assert client.get("/api/operator/pilot", headers=operator["headers"]).json()["ai_pause"]["paused"] is True

    resumed = client.put(path, headers=operator["headers"], json={"paused": False})
    assert resumed.json()["paused"] is False and resumed.json()["reason"] is None
    assert _ask(client, trial["headers"]).status_code == 200
    assert _left(trial_id) == before - 1
    assert client.get("/api/pilot/status", headers=trial["headers"]).json()["ai_paused"] is False

    logged = [a["what"] for a in _run(server.db.operator_actions.find({"kind": "pilot"}).to_list(100))]
    assert "ai_paused" in logged and "ai_resumed" in logged


def test_it_pauses_by_itself_near_the_months_budget(client, operator, monkeypatch):
    trial_id = _run(_company("Пауза Сама ООД"))
    _in_pilot(trial_id)
    own_id = _run(_company("Пауза Извън ООД"))
    month = {"cost": 10.0}

    async def month_cost(db, fresh=False):
        return month["cost"]

    monkeypatch.setattr(ai_cost, "month_cost_eur", month_cost)
    monkeypatch.setattr(ai_cost, "AI_BUDGET_EUR", 80.0)
    assert ai_pause.auto_limit_eur() == 72.0

    assert _run(ai_pause.paused_for(server.db, trial_id)) is False
    month["cost"] = 72.0
    assert _run(ai_pause.paused_for(server.db, trial_id)) is True
    assert _run(ai_pause.paused_for(server.db, own_id)) is False
    state = _run(ai_pause.describe(server.db))
    assert state["auto_tripped"] is True and state["in_effect"] is True and state["paused"] is False

    # The owner turned the automatic pause off: the AI goes on.
    off = client.put("/api/operator/pilot/ai-pause", headers=operator["headers"], json={"auto": False})
    assert off.status_code == 200 and off.json()["auto"] is False and off.json()["in_effect"] is False
    assert _run(ai_pause.paused_for(server.db, trial_id)) is False

    # A founder is not a trial company (the founders come with payments).
    client.put("/api/operator/pilot/ai-pause", headers=operator["headers"], json={"paused": True, "reason": "Проверка"})
    assert _run(ai_pause.paused_for(server.db, trial_id)) is True
    _run(server.db.pilot_members.update_one({"company_id": trial_id}, {"$set": {"founder": True}}))
    assert _run(ai_pause.paused_for(server.db, trial_id)) is False


def test_the_programs_own_ai_leaves_a_paused_company_out(monkeypatch):
    trial_id = _run(_company("Пауза Линия ООД"))
    _in_pilot(trial_id)
    called = []

    async def create(**kwargs):
        called.append(kwargs)
        raise AssertionError("the AI must not be asked")

    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    monkeypatch.setattr(server, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(create=create, parse=create)))
    _run(ai_pause.set_state(server.db, paused=True, reason="Проверка", by="test"))

    async def line():
        result = await day_card._line(trial_id, datetime.now(timezone.utc).date(), None, False)
        await asyncio.sleep(0)
        return result

    assert _run(line())["source"] == "template"
    _run(server.db.item_price_history.insert_many([
        {"company_id": trial_id, "item_name": "Брашно тип 500"}, {"company_id": trial_id, "item_name": "брашно т.500"},
    ]))
    merged = _run(server.run_ai_item_merge(trial_id))
    assert merged["total_merged"] == 0 and merged["message"] == ai_pause.AI_PAUSED
    assert called == []


def test_the_months_cost_comes_from_the_logged_calls():
    async def go():
        base = await ai_cost.month_cost_eur(server.db, fresh=True)
        call = {"id": uuid.uuid4().hex, "company_id": "pause-cost", "endpoint": "ocr_scan", "model": "claude-haiku-5-5",
                "input_tokens": 1_000_000, "output_tokens": 1_000_000, "created_at": datetime.now(timezone.utc)}
        await server.db.ai_usage_log.insert_one(dict(call))
        try:
            kept = await ai_cost.month_cost_eur(server.db)        # read a moment ago: kept
            fresh = await ai_cost.month_cost_eur(server.db, fresh=True)
            return base, kept, fresh
        finally:
            await server.db.ai_usage_log.delete_many({"company_id": "pause-cost"})

    base, kept, fresh = _run(go())
    one_call = (0.10 + 0.50) * ai_cost.EUR_PER_USD
    assert kept == base
    assert round(fresh - base, 4) == round(one_call, 4)
