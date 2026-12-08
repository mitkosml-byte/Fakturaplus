"""Every AI action a person starts costs one credit - a scanned invoice or Z
report, a question to the assistant, a payroll file, new advice - taken
before the AI is asked and given back when nothing comes of it. What the
program does by itself costs none. A company's monthly credits are its own;
the program's owner sets them. Invented data only."""
import asyncio
import base64
import io
from types import SimpleNamespace

from PIL import Image

import server
from routers import payroll, roi_wallet, scan_credits
from routers.z_report import ClaudeZReportExtraction
from tests.test_whole_program_fixes import _company

svc = server.scan_credit_service


def _run(coro):
    return asyncio.run(coro)


def _balance(company_id: str) -> dict:
    return _run(svc.get_balance_summary(company_id, ""))


def _set(company_id: str, free: int, purchased: int = 0) -> None:
    async def go():
        await svc.get_or_create_balance(company_id, "")
        await server.db.scan_balances.update_one(
            {"_id": company_id}, {"$set": {"free_remaining": free, "purchased_balance": purchased}})
    _run(go())


def _history(company_id: str) -> list:
    return _run(server.db.scan_transactions.find({"scope_id": company_id}, {"_id": 0}).to_list(100))


def _photo() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (60, 80), (240, 240, 240)).save(buffer, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _parse(result=None, error=None, stop_reason="end_turn"):
    async def parse(**_kwargs):
        if error:
            raise error
        return SimpleNamespace(parsed_output=result, stop_reason=stop_reason, model="claude-opus-5-5",
                               usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    return parse


def test_a_credit_is_held_free_ones_first_and_given_back_whole():
    company_id, _, _ = _company()
    _set(company_id, free=1, purchased=1)

    first = _run(svc.hold(company_id, "u", "Проба", "ocr_scan"))
    second = _run(svc.hold(company_id, "u", "Проба", "ask_my_numbers"))
    assert (first.source, second.source) == ("free", "purchased")
    assert _run(svc.hold(company_id, "u", "Проба", "ask_my_numbers")) is None
    assert sorted(t["description"] for t in _history(company_id)) == ["Въпрос към асистента", "Сканиране на фактура"]

    _run(svc.give_back(second))
    balance = _balance(company_id)
    assert (balance["free_remaining"], balance["purchased_balance"]) == (0, 1)
    assert [t["description"] for t in _history(company_id)] == ["Сканиране на фактура"]

    _run(svc.describe(first, "Доставчик Проба ООД"))
    assert _history(company_id)[0]["description"] == "Сканиране на фактура (Доставчик Проба ООД)"


def test_two_actions_at_the_same_moment_never_both_take_the_last_credit():
    company_id, _, _ = _company()
    _set(company_id, free=1)

    async def at_once():
        return await asyncio.gather(*(svc.hold(company_id, "u", "Проба", "ocr_scan") for _ in range(5)))

    holds = _run(at_once())
    assert sum(hold is not None for hold in holds) == 1
    assert _balance(company_id)["total_remaining"] == 0


class _Runner:
    def __init__(self, mode):
        self.mode = mode

    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        if self.mode == "error":
            raise RuntimeError("the AI is away")
        content = [SimpleNamespace(type="text", text="Вчера продадохте 1 200 €.")] if self.mode == "answer" else []
        yield SimpleNamespace(model="claude-opus-5-5", usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                              stop_reason="end_turn", content=content)


def test_a_question_costs_one_credit_and_none_when_no_answer_comes(client, monkeypatch):
    company_id, _, owner = _company()
    mode = {"now": "answer"}
    asked = []

    def tool_runner(**kwargs):
        asked.append(kwargs)
        return _Runner(mode["now"])

    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    monkeypatch.setattr(server.limiter, "enabled", False)
    monkeypatch.setattr(server, "anthropic_client", SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(tool_runner=tool_runner))))

    def ask():
        return client.post("/api/ai/ask-my-numbers", headers=owner,
                           json={"question": "Колко продадох вчера?", "history": [], "language": "bg"})

    first = ask()
    assert first.status_code == 200
    assert _balance(company_id)["total_remaining"] == 9
    assert [t["description"] for t in _history(company_id)] == ["Въпрос към асистента"]
    # What the answer - and the AI - see as left already counts this question.
    assert first.json()["digest"]["scan_credits"]["total_remaining"] == 9
    assert '"scan_credits": {"total_remaining": 9' in asked[0]["messages"][-1]["content"]

    # No answer put together, or the AI away: the credit comes back.
    mode["now"] = "nothing"
    reply = ask()
    assert reply.status_code == 200 and reply.json()["answer"].startswith("Не успях")
    assert reply.json()["digest"]["scan_credits"]["total_remaining"] == 9
    mode["now"] = "error"
    assert ask().status_code >= 500
    assert _balance(company_id)["total_remaining"] == 9

    # None left: refused plainly, and the AI is not asked at all.
    _set(company_id, free=0)
    calls = len(asked)
    reply = ask()
    assert reply.status_code == 402 and reply.json()["detail"] == server.NO_AI_CREDITS
    assert len(asked) == calls

    # Credits paused: nothing is taken.
    monkeypatch.setattr(server, "SCAN_CREDITS_ENFORCED", False)
    mode["now"] = "answer"
    assert ask().status_code == 200
    assert _balance(company_id)["total_remaining"] == 0


def test_a_scan_names_its_supplier_and_a_failed_one_costs_nothing(client, monkeypatch):
    company_id, _, owner = _company()
    extraction = server.ClaudeInvoiceExtraction(
        supplier="Доставчик Проба ЕООД", invoice_number="0000000124", invoice_date="2026-11-12",
        amount_without_vat=50, vat_amount=10, total_amount=60,
    )

    async def no_log(*_args, **_kwargs):
        return None

    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    monkeypatch.setattr(scan_credits, "log_ai_usage", no_log)

    def scan(parse):
        monkeypatch.setattr(scan_credits, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(parse=parse)), raising=False)
        return client.post("/api/ocr/scan", headers=owner, json={"image_base64s": [_photo()]})

    assert scan(_parse(extraction)).status_code == 200
    assert [t["description"] for t in _history(company_id)] == ["Сканиране на фактура (Доставчик Проба ЕООД)"]
    assert scan(_parse(error=RuntimeError("the AI is away"))).status_code == 500
    assert _balance(company_id)["total_remaining"] == 9


def test_a_z_report_costs_one_credit_unless_it_could_not_be_read(client, monkeypatch):
    company_id, _, owner = _company()
    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)

    def scan(parse):
        monkeypatch.setattr(server, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(parse=parse)))
        return client.post("/api/daily-revenue/scan", headers=owner, json={"image_base64s": [_photo()]})

    assert scan(_parse(ClaudeZReportExtraction(total=120, cash=70, card=50))).status_code == 200
    assert [t["description"] for t in _history(company_id)] == ["Сканиране на Z-отчет"]
    assert scan(_parse(None)).status_code == 500
    assert _balance(company_id)["total_remaining"] == 9


def test_a_payroll_file_costs_one_credit_and_nothing_when_nobody_is_found(client, monkeypatch):
    company_id, _, owner = _company()
    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    person = server.ClaudePayrollImportEntry(
        name="Иван Пробов", gross_amount=1500, insurance_base=1500, employee_contributions=206.85,
        employer_contributions=284.4, income_tax=129.32, net_amount=1163.83,
    )

    def upload(result):
        monkeypatch.setattr(payroll, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(parse=_parse(result))), raising=False)
        return client.post("/api/payroll/import/preview", headers=owner,
                           files={"file": ("vedomost.pdf", b"%PDF-1.4 proba", "application/pdf")})

    found = upload(server.ClaudePayrollImportExtraction(period_month=11, period_year=2026, entries=[person]))
    assert found.status_code == 200 and found.json()["entries"][0]["name"] == "Иван Пробов"
    assert [t["description"] for t in _history(company_id)] == ["Внос на ведомост"]
    assert upload(server.ClaudePayrollImportExtraction(period_month=11, period_year=2026, entries=[])).status_code == 422
    assert _balance(company_id)["total_remaining"] == 9


def test_new_advice_costs_one_credit_and_kept_advice_costs_none(client, monkeypatch):
    company_id, _, owner = _company()
    profit = {"value": 900}

    async def analysis(*_args, **_kwargs):
        return {"visibility": {"profit": True}, "analysis": {
            "payback": {"invested": 5000, "profit": profit["value"], "coverage": 0.18, "months": 6},
            "month": {"personal": 0, "profit": profit["value"], "partial": False, "through_day": None},
            "movers": [], "actions": [], "notes": [],
        }}

    monkeypatch.setattr(server, "AI_FEATURES_ENABLED", True)
    monkeypatch.setattr(roi_wallet, "build_roi_analysis", analysis)

    def advise(result, stop_reason="end_turn"):
        monkeypatch.setattr(server, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(
            parse=_parse(result, stop_reason=stop_reason))))
        return client.get("/api/roi/advice?generate=true&month=11&year=2026", headers=owner)

    advice = roi_wallet.RoiAdvice(headline="Печалбата връща вложеното за около 3 години.", points=["Пазете цените."])
    assert advise(advice).json()["cached"] is False
    assert advise(advice).json()["cached"] is True
    assert [t["description"] for t in _history(company_id)] == ["Съвет за инвестициите"]

    profit["value"] = 1200
    assert advise(None, stop_reason="refusal").status_code == 422
    assert _balance(company_id)["total_remaining"] == 9


def test_a_company_gets_its_own_monthly_credits_and_given_ones_keep():
    company_id, _, _ = _company()
    _run(svc.get_or_create_balance(company_id, ""))
    for _ in range(3):
        _run(svc.hold(company_id, "u", "Проба", "ocr_scan"))

    # Raised to 80 mid-month: the three spent stay spent.
    assert _run(svc.set_monthly(company_id, 80, "Пилот: 80 на месец", "Пулт")) == {"monthly": 80, "free_remaining": 77}
    assert _balance(company_id)["free_quota"] == 80
    assert _run(svc.set_monthly(company_id, 5, "По-малко", "Пулт"))["free_remaining"] == 2
    assert _run(svc.set_monthly(company_id, 0, "Спрени", "Пулт"))["free_remaining"] == 0

    # The next month starts with the company's own number.
    _run(svc.set_monthly(company_id, 80, "Пилот: 80 на месец", "Пулт"))
    _run(server.db.scan_balances.update_one({"_id": company_id}, {"$set": {
        "free_reset_at": server.datetime.now(server.timezone.utc) - server.timedelta(days=1)}}))
    assert _balance(company_id)["free_remaining"] == 80

    # Given credits stay until spent; taken back, never below zero.
    assert _run(svc.add_credits(company_id, 50, "Подарък за пилота", "Пулт")) == 50
    assert _run(svc.add_credits(company_id, -70, "Върнати", "Пулт")) == -50
    assert _balance(company_id)["purchased_balance"] == 0
    notes = [t["description"] for t in _history(company_id) if t["type"] == "operator"]
    assert "Подарък за пилота" in notes and "Върнати" in notes
