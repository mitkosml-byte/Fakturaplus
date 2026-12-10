"""The closed pilot the board set: a code for each channel, a number of
places, registration by invitation only, 80 AI credits a month for three
months, the question of the sixth week, and the panel's funnel and
thresholds. Invented data only."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

import server
from routers import operator as operator_module
from routers import operator_pilot
from services import pilot

from .test_operator import _company, _person

PASSWORD = "Passw0rd1"
# Apart from the dates other tests use: what is put in here is taken out again.
NOW = datetime(2034, 5, 17, 10, 0, tzinfo=timezone.utc)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clean_pilot(client, monkeypatch):
    """Every test starts with the pilot as it is before anyone touches it:
    registration open, 30 places, no codes - and leaves it so."""
    monkeypatch.setattr(server.limiter, "enabled", False)

    def clear():
        _run(server.db.app_settings.delete_many({"_id": pilot.SETTINGS_ID}))
        _run(server.db.pilot_members.delete_many({}))
        _run(server.db.pilot_codes.delete_many({}))
        client.cookies.clear()

    clear()
    yield
    clear()


@pytest.fixture
def operator(monkeypatch):
    person = _run(_person(_run(_company("Пилот Оператор ООД")), second_step=True))
    monkeypatch.setattr(server, "ADMIN_EMAIL", person["email"])
    return person


def _register(client, code=None):
    email = f"pilot_{uuid.uuid4().hex[:10]}@primer.test"
    body = {"email": email, "password": PASSWORD, "name": "Мария Примерова"}
    if code is not None:
        body["invitation_code"] = code
    reply = client.post("/api/auth/register", json=body)
    client.cookies.clear()
    return reply


def _company_of(reply) -> str:
    return reply.json()["user"]["company_id"]


def _new_code(client, operator, channel="Счетоводител Иванова", uses=5) -> dict:
    reply = client.post("/api/operator/pilot/codes", headers=operator["headers"], json={"channel": channel, "uses": uses})
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_the_owner_of_the_program_makes_a_code_for_each_channel(client, operator):
    other = _run(_person(_run(_company("Пилот Друга ООД"))))
    assert client.post("/api/operator/pilot/codes", headers=other["headers"],
                       json={"channel": "Група", "uses": 5}).status_code == 403
    assert client.get("/api/operator/pilot", headers=other["headers"]).status_code == 403

    code = _new_code(client, operator, "  Счетоводител   Иванова ", 5)
    assert code["channel"] == "Счетоводител Иванова"
    assert pilot.looks_like_pilot_code(code["code"]) and code["code"].startswith("P")
    # Never misread, and never a team's invitation (those are hexadecimal).
    assert not set(code["code"]) & set("01OIL")
    assert code["link"] == f"{server.FRONTEND_URL}/login?code={code['code']}"
    assert (code["uses"], code["max_uses"], code["active"]) == (0, 5, True)

    stopped = client.put(f"/api/operator/pilot/codes/{code['id']}", headers=operator["headers"], json={"active": False})
    assert stopped.status_code == 200 and stopped.json()["active"] is False
    assert client.put("/api/operator/pilot/codes/nyama", headers=operator["headers"],
                      json={"active": True}).status_code == 404
    assert client.post("/api/operator/pilot/codes", headers=operator["headers"],
                       json={"channel": " ", "uses": 5}).status_code in (400, 422)

    report = client.get("/api/operator/pilot", headers=operator["headers"]).json()
    assert report["settings"] == {"invite_only": False, "places": 30, "places_left": 30, "joined": 0, "free": 30}
    assert [c["code"] for c in report["codes"]] == [code["code"]]
    logged = _run(server.db.operator_actions.find({"kind": "pilot"}, {"_id": 0}).to_list(50))
    assert {"code", "stopped"} <= {a["what"] for a in logged}


def test_a_code_brings_a_new_company_into_the_pilot_for_three_months(client, operator):
    code = _new_code(client, operator, "Лични познати", 2)

    # Typed in small letters with a space, as people do.
    reply = _register(client, code["code"].lower()[:4] + " " + code["code"].lower()[4:])
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert "invite_error" not in body and body["pilot_until"]
    company_id = _company_of(reply)

    member = _run(server.db.pilot_members.find_one({"company_id": company_id}, {"_id": 0}))
    assert member["channel"] == "Лични познати" and member["code"] == code["code"]
    # Joining with the code accepted the pilot agreement - which version, and when.
    assert member["agreement"]["version"] == pilot.AGREEMENT_VERSION
    assert pilot._utc(member["agreement"]["accepted_at"]) == pilot._utc(member["joined_at"])
    joined = pilot._utc(member["joined_at"])
    assert pilot._utc(member["until"]) == pilot.months_later(joined, 3)

    balance = _run(server.scan_credit_service.get_balance_summary(company_id, ""))
    assert (balance["free_quota"], balance["free_remaining"]) == (80, 80)
    notes = [t["description"] for t in _run(server.db.scan_transactions.find({"scope_id": company_id}).to_list(20))]
    assert any(n.startswith("Пилот: 80 AI кредита на месец до ") for n in notes)

    # The channel stays with the owner of the program.
    headers = {"Authorization": f"Bearer {body['session_token']}"}
    status = client.get("/api/pilot/status", headers=headers).json()
    assert status["in_pilot"] is True and status["credits"] == 80 and status["ask"] is False
    assert "channel" not in status and "Лични" not in str(status)
    company = client.get("/api/company", headers=headers)
    assert "Лични" not in company.text
    # The credits screen says until when the credits are the pilot's.
    credits = client.get("/api/scan-credits", headers=headers).json()
    assert credits["free_quota"] == 80 and credits["pilot_until"]

    report = client.get("/api/operator/pilot", headers=operator["headers"]).json()
    assert report["settings"]["joined"] == 1 and report["settings"]["places_left"] == 29
    assert report["codes"][0]["uses"] == 1
    # Without a code, a company as before: 10 credits, no pilot.
    plain = _register(client)
    assert plain.status_code == 200 and plain.json()["pilot_until"] is None
    assert _run(server.db.pilot_members.find_one({"company_id": _company_of(plain)})) is None
    plain_headers = {"Authorization": f"Bearer {plain.json()['session_token']}"}
    assert client.get("/api/scan-credits", headers=plain_headers).json()["pilot_until"] is None


def test_a_used_up_or_stopped_code_and_a_full_pilot_while_registration_is_open(client, operator):
    one = _new_code(client, operator, "Бизнес група", 1)
    assert _register(client, one["code"]).status_code == 200
    users_before = _run(server.db.users.count_documents({}))
    # Used up: refused with why, and nothing is made - without the code the
    # person still signs up while registration is open.
    again = _register(client, one["code"])
    assert again.status_code == 400 and again.json()["detail"] == pilot.CODE_USED_UP

    stopped = _new_code(client, operator, "Бизнес група", 5)
    client.put(f"/api/operator/pilot/codes/{stopped['id']}", headers=operator["headers"], json={"active": False})
    halted = _register(client, stopped["code"])
    assert halted.status_code == 400 and halted.json()["detail"] == pilot.CODE_USED_UP

    # One place in all, and it is taken: the code's use is not spent.
    assert client.put("/api/operator/pilot/settings", headers=operator["headers"],
                      json={"places": 1}).json()["places_left"] == 0
    spare = _new_code(client, operator, "Счетоводител Петрова", 3)
    full = _register(client, spare["code"])
    assert full.status_code == 400 and full.json()["detail"] == pilot.PILOT_FULL
    assert _run(server.db.pilot_codes.find_one({"id": spare["id"]}))["uses"] == 0

    # An unknown code stays the team invitation's answer.
    unknown = _register(client, "PZZZZZZZ")
    assert unknown.status_code == 400 and unknown.json()["detail"] == "Невалиден или изтекъл код"
    assert _run(server.db.users.count_documents({})) == users_before
    assert _register(client).status_code == 200


def test_registration_by_invitation_only(client, operator):
    assert client.get("/api/auth/sign-up").json() == {"invite_only": False}
    changed = client.put("/api/operator/pilot/settings", headers=operator["headers"], json={"invite_only": True})
    assert changed.status_code == 200 and changed.json()["invite_only"] is True
    assert client.get("/api/auth/sign-up").json() == {"invite_only": True}
    assert client.put("/api/operator/pilot/settings", headers=operator["headers"], json={}).status_code == 400

    users_before = _run(server.db.users.count_documents({}))
    refused = _register(client)
    assert refused.status_code == 403 and refused.json()["detail"] == pilot.INVITE_ONLY
    unknown = _register(client, "ABCDEF12")
    assert unknown.status_code == 400 and unknown.json()["detail"] == "Невалиден или изтекъл код"
    one = _new_code(client, operator, "Счетоводител Иванова", 1)
    assert _register(client, one["code"]).status_code == 200
    used_up = _register(client, one["code"])
    assert used_up.status_code == 403 and used_up.json()["detail"] == pilot.CODE_USED_UP
    # Nothing is left behind by a refusal: one new account, for the good code.
    assert _run(server.db.users.count_documents({})) == users_before + 1

    # A team's invitation still opens it.
    team_id = _run(_company("Пилот Екип ООД"))
    invitation = server.Invitation(company_id=team_id, invited_by="x", role="staff")
    _run(server.db.invitations.insert_one(invitation.model_dump()))
    joined = _register(client, invitation.code)
    assert joined.status_code == 200 and _company_of(joined) == team_id

    client.put("/api/operator/pilot/settings", headers=operator["headers"], json={"invite_only": False})
    assert _register(client).status_code == 200


def test_two_sign_ups_at_once_never_both_take_the_last_place():
    async def go():
        await pilot.update_settings(server.db, places=1)
        code = await pilot.create_code(server.db, "Група", 5, "test")
        results = await asyncio.gather(
            pilot.take_place(server.db, code["code"]), pilot.take_place(server.db, code["code"]),
            return_exceptions=True,
        )
        return code, results

    code, results = _run(go())
    taken = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, pilot.PilotRefused)]
    assert len(taken) == 1 and len(refused) == 1 and refused[0].message == pilot.PILOT_FULL
    assert _run(server.db.pilot_codes.find_one({"id": code["id"]}))["uses"] == 1
    assert _run(pilot.get_settings(server.db))["places_left"] == 0


def test_an_owner_brings_an_existing_company_in_later(client, operator):
    code = _new_code(client, operator, "Лични познати", 3)
    company_id = _run(_company("Пилот По-късно ООД"))
    owner = _run(_person(company_id))
    staff = _run(_person(company_id, role="staff"))

    refused = client.post("/api/invitations/accept", headers=staff["headers"], json={"code": code["code"]})
    assert refused.status_code == 403 and refused.json()["detail"] == pilot.OWNER_ONLY
    joined = client.post("/api/invitations/accept", headers=owner["headers"], json={"code": code["code"]})
    assert joined.status_code == 200 and "в пилота до" in joined.json()["message"]
    later = _run(server.db.pilot_members.find_one({"company_id": company_id}))
    assert later["agreement"]["version"] == pilot.AGREEMENT_VERSION
    assert _run(server.scan_credit_service.get_balance_summary(company_id, ""))["free_quota"] == 80
    again = client.post("/api/invitations/accept", headers=owner["headers"], json={"code": code["code"]})
    assert again.status_code == 400 and again.json()["detail"] == pilot.ALREADY_IN_PILOT
    assert _run(server.db.pilot_codes.find_one({"id": code["id"]}))["uses"] == 1


def test_the_question_of_the_sixth_week(client, operator):
    code = _new_code(client, operator, "Лични познати", 3)
    reply = _register(client, code["code"])
    company_id = _company_of(reply)
    owner = {"Authorization": f"Bearer {reply.json()['session_token']}"}
    staff = _run(_person(company_id, role="staff"))

    assert client.get("/api/pilot/status", headers=owner).json()["ask"] is False
    # Five weeks in: the owner is asked, the staff is not.
    _run(server.db.pilot_members.update_one(
        {"company_id": company_id},
        {"$set": {"joined_at": datetime.now(timezone.utc) - timedelta(days=pilot.QUESTION_FROM_DAY + 1)}},
    ))
    status = client.get("/api/pilot/status", headers=owner).json()
    assert status["ask"] is True and status["price_eur"] == 5.90 and status["months"] == 12
    assert client.get("/api/pilot/status", headers=staff["headers"]).json()["ask"] is False
    assert client.post("/api/pilot/answer", headers=staff["headers"], json={"answer": "yes"}).status_code == 403
    assert client.post("/api/pilot/answer", headers=owner, json={"answer": "later"}).status_code == 422

    answered = client.post("/api/pilot/answer", headers=owner, json={"answer": "maybe", "note": "  Зависи от цената на ведомостите. "})
    assert answered.status_code == 200 and answered.json()["answer"] == "maybe" and answered.json()["ask"] is False
    saved = _run(server.db.pilot_members.find_one({"company_id": company_id}))["answer"]
    assert (saved["value"], saved["note"]) == ("maybe", "Зависи от цената на ведомостите.")

    # A company outside the pilot has nothing to answer.
    plain = _register(client)
    plain_owner = {"Authorization": f"Bearer {plain.json()['session_token']}"}
    assert client.get("/api/pilot/status", headers=plain_owner).json() == {"in_pilot": False}
    assert client.post("/api/pilot/answer", headers=plain_owner, json={"answer": "yes"}).status_code == 404


def test_shares_and_cost_in_green_yellow_and_red(monkeypatch):
    assert operator_pilot.share_status(None, 0.6) == "early"
    assert operator_pilot.share_status(0.6, 0.6) == "green"
    assert operator_pilot.share_status(0.3, 0.6) == "yellow"   # half the target: the board's band
    assert operator_pilot.share_status(0.29, 0.6) == "red"
    monkeypatch.setattr(operator_pilot, "AI_BUDGET_EUR", 80.0)
    assert operator_pilot.cost_status(None, 30) == "early"
    assert operator_pilot.cost_status(1.5, 30) == "green"
    assert operator_pilot.cost_status(2.6, 30) == "yellow"
    # 2.70 EUR for each of 30 places goes past the 80 EUR a month.
    assert operator_pilot.cost_status(2.7, 30) == "red"


async def _member(name: str, channel: str, days_in: int, answer=None) -> str:
    company_id = await _company(name)
    joined = NOW - timedelta(days=days_in)
    record = {"company_id": company_id, "code_id": "x", "code": "PTESTKOD", "channel": channel,
              "joined_at": joined, "until": pilot.months_later(joined, 3)}
    if answer:
        record["answer"] = {"value": answer, "note": None, "at": NOW, "by": "x"}
    await server.db.pilot_members.insert_one(record)
    return company_id


async def _work(company_id: str, days_in: int, on_day: int, documents: int = 0, actions: int = 0) -> None:
    moment = NOW - timedelta(days=days_in - on_day) + timedelta(hours=1)
    for _ in range(documents):
        await server.db.invoices.insert_one({"id": uuid.uuid4().hex, "company_id": company_id, "created_at": moment})
    for _ in range(actions):
        await server.db.audit_logs.insert_one({"id": uuid.uuid4().hex, "company_id": company_id, "created_at": moment})


def test_the_funnel_by_channel_and_the_boards_thresholds(client, operator):
    accountant, circle = "Счетоводител Иванова", "Лични познати"

    async def setup():
        await pilot.create_code(server.db, accountant, 10, "test")
        await pilot.create_code(server.db, circle, 10, "test")
        a = await _member("Пилот А ООД", accountant, 20)
        for day in range(1, 13):                       # 12 documents in the first two weeks
            await _work(a, 20, day, documents=1)
        b = await _member("Пилот Б ООД", accountant, 20)
        await _work(b, 20, 1, documents=5)             # 5: not started
        c = await _member("Пилот В ООД", circle, 3)
        await _work(c, 3, 1, documents=2)              # still in its first two weeks
        d = await _member("Пилот Г ООД", circle, 3)
        await _work(d, 3, 1, documents=11)             # started already
        e = await _member("Пилот Д ООД", accountant, 95, answer="yes")
        for day in (62, 70, 76, 85, 94):               # every week of the third month, and yesterday
            await _work(e, 95, day, actions=1)
        f = await _member("Пилот Е ООД", circle, 95, answer="no")
        for day in (62, 70, 85):                       # missed one week of the third month
            await _work(f, 95, day, actions=1)
        g = await _member("Пилот Ж ООД", circle, 70, answer="maybe")
        await _work(g, 70, 63, actions=1)              # the one week done so far
        for company_id in (a, e):
            await server.db.ai_usage_log.insert_one({
                "id": uuid.uuid4().hex, "company_id": company_id, "endpoint": "ocr_scan", "model": "claude-haiku-5-5",
                "input_tokens": 400_000, "output_tokens": 100_000, "created_at": NOW - timedelta(days=2),
            })
        return {"a": a, "e": e}

    ids = _run(setup())
    try:
        _check_report(client, operator, ids, accountant, circle)
    finally:
        async def clean():
            members = [m["company_id"] for m in await server.db.pilot_members.find({}, {"company_id": 1}).to_list(50)]
            for collection in ("invoices", "audit_logs", "ai_usage_log"):
                await server.db[collection].delete_many({"company_id": {"$in": members}})
        _run(clean())


def _check_report(client, operator, ids, accountant, circle):
    report = _run(operator_pilot.build_report(NOW))
    thresholds = {t["key"]: t for t in report["thresholds"]}

    # Activation: А and Г started; Б, Д, Е and Ж did not in their first two
    # weeks; В is still in them and does not count yet.
    assert thresholds["activation"]["basis"] == 6
    assert round(thresholds["activation"]["value"], 3) == round(2 / 6, 3) and thresholds["activation"]["status"] == "yellow"
    # Retention: Д every week, Е missed one, Ж every week so far.
    assert thresholds["retention"]["basis"] == 3 and thresholds["retention"]["status"] == "green"
    # The early signal: one "yes" of the three asked.
    assert thresholds["early_yes"]["basis"] == 3 and thresholds["early_yes"]["status"] == "yellow"
    # AI: what the two calls cost, over the seven companies that worked this month.
    call = {"model": "claude-haiku-5-5", "input_tokens": 400_000, "output_tokens": 100_000}
    cost = 2 * operator_module.call_cost_usd(call) * operator_module.EUR_PER_USD
    assert thresholds["ai_cost"]["basis"] == 7
    assert thresholds["ai_cost"]["value"] == round(cost / 7, 2) and thresholds["ai_cost"]["status"] == "green"
    # Founders: Д and Е are past their pilot; "later" while payments are not open.
    assert thresholds["founders"]["basis"] == 2 and thresholds["founders"]["status"] == "later"

    channels = {row["channel"]: row for row in report["funnel"]["channels"]}
    assert {k: channels[accountant][k] for k in ("codes", "registered", "activated", "first_weeks", "active_week", "retained", "yes")} == \
        {"codes": 1, "registered": 3, "activated": 1, "first_weeks": 0, "active_week": 1, "retained": 1, "yes": 1}
    assert {k: channels[circle][k] for k in ("codes", "registered", "activated", "first_weeks", "active_week", "retained", "no", "maybe")} == \
        {"codes": 1, "registered": 4, "activated": 1, "first_weeks": 1, "active_week": 2, "retained": 1, "no": 1, "maybe": 1}
    assert report["funnel"]["total"]["registered"] == 7

    # Counts, dates, channels and the answer - nothing from inside a company.
    rows = {row["company_id"]: row for row in report["companies"]}
    assert rows[ids["a"]]["documents_first_weeks"] == 12 and rows[ids["a"]]["activated"] is True
    assert set(rows[ids["e"]]) == {
        "company_id", "name", "channel", "joined_at", "until", "days_in", "documents_first_weeks", "activated",
        "activation_known", "active_week", "active_month", "month3_weeks_done", "retained", "asked",
        "answer", "answer_note", "answered_at", "ended", "founder", "paid_until",
    }

    # The panel's list of companies says which came through the pilot.
    companies = {row["id"]: row for row in client.get("/api/operator/companies", headers=operator["headers"]).json()["companies"]}
    assert companies[ids["a"]]["pilot"]["channel"] == accountant
    assert companies[operator["company_id"]]["pilot"] is None
