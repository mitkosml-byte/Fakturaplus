"""An issued invoice's payment term set by hand - by bank, or in cash later -
and the attributes the VAT Act asks of it (чл. 114 ЗДДС) that the invoice
did not carry: the customer's VAT number, the date of the tax event when it
is not the issue date, and the basis for a line at 0% VAT of a business
registered for VAT.

Invented business, customers and numbers."""
import asyncio

import pytest

import server
from services import export_service
from tests.test_whole_program_fixes import _company

BASE = {
    "doc_type": "invoice", "customer_name": "Клиент Проба ООД", "customer_eik": "131071587",
    "customer_address": "гр. Проба, ул. Първа 1", "issue_date": "2026-11-10",
    "items": [{"name": "Услуга", "quantity": 1, "unit_price": 100, "vat_rate": 20}],
}


def _issue(client, owner, **fields):
    return client.post("/api/billing-documents", headers=owner, json={**BASE, **fields})


def _listed(client, owner, doc_id):
    return next(d for d in client.get("/api/billing-documents", headers=owner).json() if d["id"] == doc_id)


def _registered(company_id):
    asyncio.run(server.db.companies.update_one(
        {"id": company_id}, {"$set": {"vat_registered": True, "vat_number": "BG203040506"}},
    ))


def _pdf_texts(monkeypatch, document, company):
    """Every text the invoice's PDF would print, read before it is laid out."""
    built = []
    monkeypatch.setattr(export_service.SimpleDocTemplate, "build", lambda self, flowables, *a, **k: built.extend(flowables))
    server.ExportService.generate_issued_invoice_pdf(document, company)
    texts = []
    for item in built:
        if isinstance(item, export_service.Paragraph):
            texts.append(item.text)
        for row in getattr(item, "_cellvalues", []) or []:
            for cell in row:
                texts.append(cell.text if isinstance(cell, export_service.Paragraph) else str(cell))
    return "\n".join(texts)


def test_by_bank_the_due_date_is_the_one_given(client):
    _, _, owner = _company()
    made = _issue(client, owner, payment_method="bank_transfer", due_date="2026-12-31")
    assert made.status_code == 200, made.text
    doc = made.json()
    assert doc["due_date"] == "2026-12-31"
    receivable = asyncio.run(server.db.receivables.find_one({"id": doc["receivable_id"]}))
    assert receivable["due_date"] == "2026-12-31"
    # Left out, it is 14 days on, as before.
    default = _issue(client, owner, payment_method="bank_transfer").json()
    assert default["due_date"] == "2026-11-24"


def test_in_cash_now_or_later(client):
    _, _, owner = _company()
    now = _issue(client, owner, payment_method="cash").json()
    assert now["due_date"] is None and now["receivable_id"] is None
    assert _listed(client, owner, now["id"])["payment_status"] == "paid"

    later = _issue(client, owner, payment_method="cash", due_date="2026-11-30", in_till=True).json()
    assert later["due_date"] == "2026-11-30" and later["receivable_id"]
    # Not paid yet, so not on the day's fiscal receipts either.
    assert later["in_till"] is False
    listed = _listed(client, owner, later["id"])
    assert listed["payment_status"] in ("owed", "overdue") and listed["amount_left"] == 120

    # By card it is always paid when issued.
    card = _issue(client, owner, payment_method="card", due_date="2026-11-30").json()
    assert card["due_date"] is None and card["receivable_id"] is None


def test_a_due_date_before_the_issue_date_is_refused(client):
    _, _, owner = _company()
    refused = _issue(client, owner, payment_method="bank_transfer", due_date="2026-11-01")
    assert refused.status_code == 400 and "преди датата на издаване" in refused.json()["detail"]


def test_the_date_of_the_tax_event(client):
    _, _, owner = _company()
    earlier = _issue(client, owner, tax_event_date="2026-11-07").json()
    assert earlier["tax_event_date"] == "2026-11-07"
    # The same day as the issue date: nothing more to say.
    same = _issue(client, owner, tax_event_date="2026-11-10").json()
    assert same["tax_event_date"] is None
    after = _issue(client, owner, tax_event_date="2026-11-12")
    assert after.status_code == 400 and "след датата на издаване" in after.json()["detail"]


def test_a_line_at_zero_needs_its_basis_when_registered(client):
    company_id, _, owner = _company()
    _registered(company_id)
    zero = [{"name": "Доставка в ЕС", "quantity": 1, "unit_price": 500, "vat_rate": 0}]
    refused = _issue(client, owner, items=zero)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "vat_basis_required"
    made = _issue(client, owner, items=zero, vat_basis="чл. 53, ал. 1 от ЗДДС").json()
    assert made["vat_basis"] == "чл. 53, ал. 1 от ЗДДС" and made["vat_amount"] == 0
    # No line at 0%: no basis kept.
    plain = _issue(client, owner, vat_basis="чл. 53, ал. 1 от ЗДДС").json()
    assert plain["vat_basis"] is None


def test_the_customers_vat_number_is_kept_and_remembered(client):
    company_id, _, owner = _company()
    made = _issue(client, owner, customer_vat_number="bg131071587").json()
    assert made["customer_vat_number"] == "BG131071587"
    customer = asyncio.run(server.db.customers.find_one({"id": made["customer_id"]}))
    assert customer["vat_number"] == "BG131071587"


def test_the_pdf_prints_them(client, monkeypatch):
    company_id, _, owner = _company()
    _registered(company_id)
    made = _issue(
        client, owner, payment_method="cash", due_date="2026-11-30", tax_event_date="2026-11-07",
        customer_vat_number="BG131071587", vat_basis="чл. 53, ал. 1 от ЗДДС",
        items=[{"name": "Доставка в ЕС", "quantity": 2, "unit_price": 50, "vat_rate": 0}],
    ).json()
    company = asyncio.run(server.db.companies.find_one({"id": company_id}, {"_id": 0}))
    printed = _pdf_texts(monkeypatch, made, company)
    assert "ДДС №: BG131071587" in printed
    assert "Дата на данъчното събитие: 07.11.2026" in printed
    assert "Основание за неначисляване на ДДС: чл. 53, ал. 1 от ЗДДС" in printed
    assert "Начин на плащане: В брой" in printed
    assert "Срок за плащане: 30.11.2026" in printed


@pytest.mark.parametrize("method", ["bank_transfer", "cash"])
def test_a_credit_note_keeps_the_customers_vat_number(client, method):
    _, _, owner = _company()
    invoice = _issue(client, owner, payment_method=method, customer_vat_number="BG131071587").json()
    note = client.post("/api/billing-documents", headers=owner, json={
        "doc_type": "credit_note", "credited_document_id": invoice["id"], "customer_name": invoice["customer_name"],
        "issue_date": "2026-11-12", "notes": "Отстъпка", "items": [{"name": "Отстъпка", "quantity": 1, "unit_price": 10, "vat_rate": 20}],
    })
    assert note.status_code == 200, note.text
    assert note.json()["customer_vat_number"] == "BG131071587"
