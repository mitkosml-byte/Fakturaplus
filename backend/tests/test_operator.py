"""Пулт на програмата: the program owner's panel, apart from every company.
Only the owner of the program gets in - with the second step, in a session
opened with it - and what they see is how the program is used, never what
is in a company. Invented data only."""
import asyncio
import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import server
from routers import operator as operator_module
from services.business_calendar import BUSINESS_TZ
from services.scan_credit_service import FREE_SCANS_PER_MONTH

from .conftest import auth_headers as h
from .conftest import pin_business_day

DAY = date(2031, 3, 15)

COMPANY_KEYS = {
    "id", "name", "created_at", "owner_name", "owner_email", "members", "last_activity",
    "documents_month", "documents_total", "credits_used_month", "ai_calls_month", "ai_cost_month_eur",
    "credits_monthly", "credits_free", "credits_purchased", "pilot",
}


def _run(coro):
    return asyncio.run(coro)


def _at(day: date, hour: int = 12) -> datetime:
    return datetime.combine(day, time(hour), tzinfo=BUSINESS_TZ).astimezone(timezone.utc)


async def _company(name: str, created: Optional[datetime] = None) -> str:
    company = server.Company(name=name, eik="200000002", address="ул. Примерна 1")
    if created:
        company.created_at = created
    await server.db.companies.insert_one(company.model_dump())
    return company.id


async def _session(user_id: str) -> dict:
    token = uuid.uuid4().hex
    await server.db.user_sessions.insert_one({
        "user_id": user_id, "session_token": token,
        "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
        "created_at": datetime.now(timezone.utc),
    })
    return h(token)


async def _person(company_id: Optional[str], role: str = "owner", second_step: bool = False) -> dict:
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    email = f"pult_{uuid.uuid4().hex[:8]}@test.com"
    doc = {
        "user_id": user_id, "email": email, "name": "Тест Пулт", "picture": None,
        "role": role, "permissions": server.resolve_permissions(role, None),
        "company_id": company_id, "password_hash": None, "auth_provider": "email",
        "created_at": datetime.now(timezone.utc),
    }
    if second_step:
        doc["two_factor"] = _second_step(datetime.now(timezone.utc) - timedelta(days=1))
    await server.db.users.insert_one(doc)
    return {"user_id": user_id, "email": email, "company_id": company_id, "headers": await _session(user_id)}


def _second_step(enabled_at: datetime) -> dict:
    return {"method": "totp", "secret": "JBSWY3DPEHPK3PXP", "last_step": None,
            "recovery_codes": [], "enabled_at": enabled_at}


def _code(reply) -> Optional[str]:
    detail = reply.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


def test_only_the_owner_of_the_program_with_the_second_step_gets_in(client, monkeypatch):
    company_id = _run(_company("Пулт Оператор ООД"))
    operator = _run(_person(company_id))
    other = _run(_person(_run(_company("Пулт Друга ООД"))))
    monkeypatch.setattr(server, "ADMIN_EMAIL", operator["email"])

    assert client.get("/api/operator/me").status_code == 401

    # Another company's owner: no matter what they hold, not the panel.
    for path in ("/api/operator/me", "/api/operator/ai", "/api/operator/companies"):
        reply = client.get(path, headers=other["headers"])
        assert reply.status_code == 403 and _code(reply) == "not_operator"

    # The owner of the program, without the second step.
    reply = client.get("/api/operator/me", headers=operator["headers"])
    assert reply.status_code == 403 and _code(reply) == "operator_two_factor_required"

    # The second step turned on now: the session opened before it does not count.
    _run(server.db.users.update_one(
        {"user_id": operator["user_id"]}, {"$set": {"two_factor": _second_step(datetime.now(timezone.utc))}},
    ))
    reply = client.get("/api/operator/me", headers=operator["headers"])
    assert reply.status_code == 403 and _code(reply) == "operator_sign_in_again"

    # Signed in again, with it.
    fresh = _run(_session(operator["user_id"]))
    me = client.get("/api/operator/me", headers=fresh)
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == operator["email"]
    assert set(body["features"]) == {"ai", "email", "payments", "push", "storage"}
    assert body["ai_budget_eur"] == operator_module.AI_BUDGET_EUR > 0

    # Nobody, when the program has no owner set.
    monkeypatch.setattr(server, "ADMIN_EMAIL", "")
    reply = client.get("/api/operator/me", headers=fresh)
    assert reply.status_code == 403 and _code(reply) == "not_operator"


def test_a_call_is_priced_by_its_model_and_the_unknown_as_the_dearest():
    cost = operator_module.call_cost_usd
    assert cost({"model": "claude-opus-5-5", "input_tokens": 1_000_000, "output_tokens": 1_000_000}) == 24.0
    assert cost({"model": "claude-haiku-5-5", "input_tokens": 1_000_000, "output_tokens": 1_000_000}) == 0.6
    assert cost({"model": "claude-opus-5-5-20261001", "cache_read_input_tokens": 1_000_000}) == 0.2
    assert cost({"model": "claude-mystery-9", "cache_creation_input_tokens": 1_000_000}) == 5.0
    assert cost({}) == 0.0


def test_ai_spend_by_day_feature_company_and_model_against_the_budget(client, monkeypatch):
    pin_business_day(monkeypatch, DAY)
    alpha = _run(_company("AI Алфа ООД"))
    beta = _run(_company("AI Бета ООД"))
    operator = _run(_person(alpha, second_step=True))
    monkeypatch.setattr(server, "ADMIN_EMAIL", operator["email"])
    eur = operator_module.EUR_PER_USD

    _run(server.db.ai_usage_log.insert_many([
        # Today: an Opus scan - $0.40 + $0.20.
        {"company_id": alpha, "endpoint": "ocr_scan", "model": "claude-opus-5-5",
         "input_tokens": 100_000, "output_tokens": 10_000, "created_at": _at(DAY)},
        # This month: a Haiku day line - $0.10 + $0.05.
        {"company_id": beta, "endpoint": "day_line", "model": "claude-haiku-5-5",
         "input_tokens": 1_000_000, "output_tokens": 100_000, "created_at": _at(DAY.replace(day=2))},
        # This month: a model the panel does not know, priced as Opus - $1.00 + $0.20.
        {"company_id": alpha, "endpoint": "ask_my_numbers", "model": "claude-mystery-9",
         "cache_creation_input_tokens": 200_000, "cache_read_input_tokens": 1_000_000,
         "created_at": _at(DAY.replace(day=10))},
        # Last month, still inside the 30 days: by day only - $0.40.
        {"company_id": beta, "endpoint": "ocr_scan", "model": "claude-opus-5-5",
         "input_tokens": 100_000, "created_at": _at(date(2031, 2, 20))},
        # Long ago: nowhere.
        {"company_id": alpha, "endpoint": "ocr_scan", "model": "claude-opus-5-5",
         "input_tokens": 5_000_000, "created_at": _at(date(2030, 12, 1))},
    ]))

    reply = client.get("/api/operator/ai?days=30", headers=operator["headers"])
    assert reply.status_code == 200
    ai = reply.json()
    month_usd = 0.60 + 0.15 + 1.20

    assert ai["today"] == {"cost_eur": round(0.60 * eur, 2), "calls": 1}
    assert ai["month"]["cost_eur"] == round(month_usd * eur, 2) and ai["month"]["calls"] == 3
    assert (ai["month"]["days_elapsed"], ai["month"]["days_in_month"]) == (15, 31)
    assert ai["month"]["forecast_eur"] == round(month_usd * eur / 15 * 31, 2)

    days = {d["day"]: d for d in ai["by_day"]}
    assert len(ai["by_day"]) == 30
    assert (ai["by_day"][0]["day"], ai["by_day"][-1]["day"]) == ("2031-02-14", "2031-03-15")
    assert days["2031-02-20"] == {"day": "2031-02-20", "cost_eur": round(0.40 * eur, 2), "calls": 1}
    assert days["2031-03-10"]["calls"] == 1 and days["2031-03-11"]["calls"] == 0

    assert [f["feature"] for f in ai["by_feature"]] == ["ask_my_numbers", "ocr_scan", "day_line"]
    companies = {c["name"]: c for c in ai["by_company"]}
    assert companies["AI Алфа ООД"]["calls"] == 2
    assert companies["AI Алфа ООД"]["cost_eur"] == round(1.80 * eur, 2)
    assert companies["AI Бета ООД"]["cost_eur"] == round(0.15 * eur, 2)
    models = {m["model"]: m for m in ai["by_model"]}
    assert models["claude-mystery-9"]["cost_eur"] == round(1.20 * eur, 2)
    assert ai["budget"]["level"] == "ok"

    # Over half of the budget: amber; over four fifths: red.
    monkeypatch.setattr(operator_module, "AI_BUDGET_EUR", month_usd * eur / 0.6)
    assert client.get("/api/operator/ai", headers=operator["headers"]).json()["budget"]["level"] == "watch"
    monkeypatch.setattr(operator_module, "AI_BUDGET_EUR", month_usd * eur / 0.9)
    budget = client.get("/api/operator/ai", headers=operator["headers"]).json()["budget"]
    assert budget["level"] == "alert" and budget["forecast_share"] > 1


def test_companies_show_how_the_program_is_used_never_what_is_in_it(client, monkeypatch):
    pin_business_day(monkeypatch, DAY)
    gamma = _run(_company("Употреба Гама ООД", created=_at(DAY.replace(day=3))))
    quiet = _run(_company("Употреба Тиха ООД", created=_at(date(2031, 1, 5))))
    operator = _run(_person(gamma, second_step=True))
    _run(_person(gamma, role="staff"))
    monkeypatch.setattr(server, "ADMIN_EMAIL", operator["email"])

    async def seed():
        await server.db.invoices.insert_many([
            {"id": uuid.uuid4().hex, "company_id": gamma, "supplier_name": "Тайна Доставка ООД",
             "total_amount": 1234.56, "created_at": _at(DAY)},
            {"id": uuid.uuid4().hex, "company_id": gamma, "supplier_name": "Тайна Доставка ООД",
             "total_amount": 99.99, "created_at": _at(date(2031, 2, 10))},
        ])
        await server.db.daily_revenue.insert_one(
            {"id": uuid.uuid4().hex, "company_id": gamma, "fiscal_revenue": 987.65, "created_at": _at(DAY.replace(day=4))})
        await server.db.expenses.insert_one(
            {"id": uuid.uuid4().hex, "company_id": gamma, "amount": 432.1, "created_at": _at(DAY.replace(day=5))})
        await server.db.scan_transactions.insert_many([
            {"scope_id": gamma, "company_id": gamma, "type": "scan_used", "delta": -1, "created_at": _at(DAY)},
            {"scope_id": gamma, "company_id": gamma, "type": "scan_used", "delta": -1, "created_at": _at(DAY.replace(day=6))},
            {"scope_id": gamma, "company_id": gamma, "type": "scan_used", "delta": -1, "created_at": _at(date(2031, 2, 27))},
            {"scope_id": gamma, "company_id": gamma, "type": "purchase", "delta": 50, "created_at": _at(DAY)},
        ])
        await server.db.scan_balances.insert_one({
            "_id": gamma, "company_id": gamma, "free_remaining": 3, "purchased_balance": 40,
            "free_reset_at": _at(date(2031, 4, 1), 0),
        })
        await server.db.ai_usage_log.insert_one({
            "company_id": gamma, "endpoint": "ocr_scan", "model": "claude-opus-5-5",
            "input_tokens": 100_000, "created_at": _at(DAY.replace(day=6)),
        })
    _run(seed())

    reply = client.get("/api/operator/companies", headers=operator["headers"])
    assert reply.status_code == 200
    data = reply.json()
    rows = {row["id"]: row for row in data["companies"]}

    row = rows[gamma]
    assert row["name"] == "Употреба Гама ООД"
    assert row["owner_email"] == operator["email"]
    assert row["members"] == 2
    assert (row["documents_month"], row["documents_total"]) == (3, 4)
    assert row["credits_used_month"] == 2
    assert (row["credits_monthly"], row["credits_free"], row["credits_purchased"]) == (FREE_SCANS_PER_MONTH, 3, 40)
    assert row["ai_calls_month"] == 1
    assert row["ai_cost_month_eur"] == round(0.40 * operator_module.EUR_PER_USD, 2)
    assert row["last_activity"].startswith("2031-03-15")

    # Never touched: still listed, with nothing in it and its free scans whole.
    untouched = rows[quiet]
    assert untouched["owner_email"] is None and untouched["members"] == 0
    assert untouched["last_activity"] is None
    assert (untouched["documents_total"], untouched["credits_used_month"], untouched["ai_cost_month_eur"]) == (0, 0, 0.0)
    assert untouched["credits_free"] == FREE_SCANS_PER_MONTH

    assert data["summary"]["companies"] >= 2 and data["summary"]["new_this_month"] >= 1

    # The use of the program, never what is in it - for every company.
    for listed in data["companies"]:
        assert set(listed) == COMPANY_KEYS
    text = json.dumps(row, ensure_ascii=False)
    for secret in ("1234.56", "99.99", "987.65", "432.1", "Тайна Доставка", "200000002", "Примерна"):
        assert secret not in text


def test_the_panel_is_its_own_site_with_its_own_files_only(client):
    page = client.get("/pult")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "Пулт на програмата" in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert page.headers["x-frame-options"] == "DENY"
    assert "noindex" in page.headers["x-robots-tag"]

    for name, kind in (("panel.js", "text/javascript"), ("panel.css", "text/css"), ("icon.png", "image/png")):
        reply = client.get(f"/pult/{name}")
        assert reply.status_code == 200 and reply.headers["content-type"].startswith(kind)

    # Nothing else of the server is reachable through it.
    for path in ("/pult/index.htm", "/pult/server.py", "/pult/..%2Fserver.py", "/pult/%2e%2e%2frequirements.txt"):
        assert client.get(path).status_code == 404

    slash = client.get("/pult/", follow_redirects=False)
    assert slash.status_code == 307 and slash.headers["location"] == "/pult"


def test_the_owner_of_the_program_sets_and_gives_credits_with_a_reason(client, monkeypatch):
    pilot = _run(_company("Кредити Пилот ООД"))
    operator = _run(_person(_run(_company("Кредити Оператор ООД")), second_step=True))
    other = _run(_person(pilot))
    monkeypatch.setattr(server, "ADMIN_EMAIL", operator["email"])
    path = f"/api/operator/companies/{pilot}/credits"

    reply = client.put(path, headers=other["headers"], json={"monthly": 80, "reason": "Пилот"})
    assert reply.status_code == 403 and _code(reply) == "not_operator"
    assert client.put(path, headers=operator["headers"], json={"monthly": 80}).status_code == 422
    assert client.put(path, headers=operator["headers"], json={"add": 0, "reason": "Пилот"}).status_code == 400
    assert client.put(path, headers=operator["headers"], json={"monthly": 5000, "reason": "Пилот"}).status_code == 422
    unknown = client.put("/api/operator/companies/no-such-company/credits", headers=operator["headers"],
                         json={"monthly": 80, "reason": "Пилот"})
    assert unknown.status_code == 404

    reply = client.put(path, headers=operator["headers"],
                       json={"monthly": 80, "add": 20, "reason": "Пилот от декември"})
    assert reply.status_code == 200, reply.text
    balance = reply.json()["balance"]
    assert (balance["free_quota"], balance["free_remaining"], balance["purchased_balance"]) == (80, 80, 20)
    action = reply.json()["action"]
    assert action["monthly"] == {"from": FREE_SCANS_PER_MONTH, "to": 80} and action["added"] == 20

    # The company sees why, in its own history; the owner sees it in the log.
    history = client.get("/api/scan-credits/history", headers=other["headers"]).json()
    notes = [t["description"] for t in history]
    assert "Месечни AI кредити: 80 (Пилот от декември)" in notes
    assert "Добавени от Фактура+: Пилот от декември" in notes
    actions = client.get("/api/operator/credit-actions", headers=operator["headers"]).json()["actions"]
    assert actions[0]["company_name"] == "Кредити Пилот ООД" and actions[0]["reason"] == "Пилот от декември"
    # With its zone, so the panel shows it in the viewer's own time.
    assert actions[0]["at"].endswith(("Z", "+00:00"))

    # Taking back more than was given leaves zero, never less.
    taken = client.put(path, headers=operator["headers"], json={"add": -50, "reason": "Връщане"}).json()
    assert taken["action"]["added"] == -20 and taken["balance"]["purchased_balance"] == 0

    rows = {row["id"]: row for row in client.get("/api/operator/companies", headers=operator["headers"]).json()["companies"]}
    assert (rows[pilot]["credits_monthly"], rows[pilot]["credits_free"]) == (80, 80)
