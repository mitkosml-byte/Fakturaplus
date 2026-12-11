"""An item's price change in Statistics, and the items that got dearer and
cheaper the most: the first purchase of the period against the last, by
date, in the unit the item is bought in most. One purchase is unknown -
not 0%, which it used to read as (as did anything bought under four times).

Invented supplier, items and prices."""
import uuid

from tests.test_whole_program_fixes import _company

PERIOD = "start_date=2026-10-01&end_date=2026-10-31"


def _buy(client, owner, day, *lines, supplier="Доставчик Цени"):
    """One invoice of the given lines: (name, quantity, unit, unit price)."""
    items = [{"name": name, "quantity": qty, "unit": unit, "unit_price": price, "total_price": round(qty * price, 2)}
             for name, qty, unit, price in lines]
    net = round(sum(i["total_price"] for i in items), 2)
    reply = client.post("/api/invoices", headers=owner, json={
        "supplier": supplier, "invoice_number": uuid.uuid4().hex[:8], "date": day,
        "amount_without_vat": net, "vat_amount": round(net * 0.2, 2), "total_amount": round(net * 1.2, 2),
        "payment_method": "cash", "items": items,
    })
    assert reply.status_code == 200, reply.text


def _stats(client, owner):
    return client.get(f"/api/statistics/items?{PERIOD}", headers=owner).json()


def _by_name(stats):
    return {i["item_name"]: i for i in stats["top_by_value"]}


def test_first_against_last_purchase_by_date(client):
    _, _, owner = _company()
    # Entered out of order: the dates decide, not the order they were typed.
    _buy(client, owner, "2026-10-20", ("Сирене", 10, "кг", 12.0), ("Мляко", 20, "л", 1.0))
    _buy(client, owner, "2026-10-02", ("Сирене", 10, "кг", 10.0), ("Мляко", 20, "л", 1.25))
    _buy(client, owner, "2026-10-11", ("Сирене", 10, "кг", 11.0), ("Хляб", 30, "бр", 1.1))
    items = _by_name(_stats(client, owner))
    assert items["сирене"]["price_change_percent"] == 20.0
    assert (items["сирене"]["first_price"], items["сирене"]["last_price"]) == (10.0, 12.0)
    assert (items["сирене"]["first_date"], items["сирене"]["last_date"]) == ("2026-10-02", "2026-10-20")
    assert items["мляко"]["price_change_percent"] == -20.0
    # Bought once: its change is not known - never a made-up 0%.
    assert items["хляб"]["price_change_percent"] is None and items["хляб"]["trend_percent"] == 0


def test_the_rise_and_drop_rankings(client):
    _, _, owner = _company()
    _buy(client, owner, "2026-10-03", ("Олио", 5, "л", 3.0), ("Захар", 10, "кг", 1.5), ("Ориз", 10, "кг", 2.0))
    _buy(client, owner, "2026-10-25", ("Олио", 5, "л", 3.6), ("Захар", 10, "кг", 1.2), ("Ориз", 10, "кг", 2.0))
    stats = _stats(client, owner)
    assert [i["item_name"] for i in stats["top_by_price_rise"]] == ["олио"]
    assert stats["top_by_price_rise"][0]["price_change_percent"] == 20.0
    assert [i["item_name"] for i in stats["top_by_price_drop"]] == ["захар"]
    # Unchanged: in neither, its change 0% - and known.
    assert _by_name(stats)["ориз"]["price_change_percent"] == 0.0


def test_a_pack_is_never_compared_with_a_piece(client):
    _, _, owner = _company()
    # Mostly by the piece; once a pack of 6 - the pack's price is no change.
    _buy(client, owner, "2026-10-04", ("Айран", 6, "бр", 0.8))
    _buy(client, owner, "2026-10-12", ("Айран", 1, "стек", 4.8))
    _buy(client, owner, "2026-10-21", ("Айран", 6, "бр", 0.88))
    item = _by_name(_stats(client, owner))["айран"]
    assert item["price_unit"] == "бр." and item["price_change_percent"] == 10.0


def test_the_item_card_says_the_same(client):
    _, _, owner = _company()
    _buy(client, owner, "2026-10-02", ("Масло", 4, "кг", 10.0))
    _buy(client, owner, "2026-10-20", ("Масло", 4, "кг", 12.5))
    _buy(client, owner, "2026-10-09", ("Брашно", 25, "кг", 1.2))
    card = client.get("/api/items/price-history/Масло", headers=owner).json()["statistics"]
    # Two purchases are enough - it used to take six to say anything but 0%.
    assert card["price_change_percent"] == 25.0 and card["trend_percent"] == 25.0
    assert (card["first_date"], card["last_date"], card["price_unit"]) == ("2026-10-02", "2026-10-20", "кг")
    ranked = _by_name(_stats(client, owner))["масло"]
    assert ranked["price_change_percent"] == card["price_change_percent"]
    once = client.get("/api/items/price-history/брашно", headers=owner).json()["statistics"]
    assert once["price_change_percent"] is None and once["first_price"] == 1.2
