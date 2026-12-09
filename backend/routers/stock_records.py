"""Брак и наличности: the goods written off - spoiled, broken, past their
date, short - each as its protocol has it (the item, how much, its value
at the purchase price, why), and the stock counted at a date, by its value
at the purchase prices. Kept by whoever handles the purchases; read by
Финансово здраве, which compares the write-offs with the purchases and
the stock with what is bought, each against the business's own normal.

The value is the owner's (at the price the goods were bought for). Both
pick the goods from what the business bought (GET /price-list/purchase-
items): a write-off is valued at the item's last purchase price, which the
owner can change, and a count can go item by item, each at its last
purchase price - the count's value is then their sum."""
from fastapi import APIRouter
from server import *
import server

router = APIRouter(prefix="/api")

# How far back the lists go.
LIST_DAYS = 400


class WriteOffCreate(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    item_name: str = Field(min_length=1, max_length=120)
    quantity: float = Field(gt=0, le=1_000_000)
    unit: str = Field(default="бр.", min_length=1, max_length=20)
    # At the price the goods were bought for, without VAT.
    value: float = Field(ge=0, le=10_000_000)
    reason: str = Field(min_length=1, max_length=300)
    # The purchase price per unit it was valued at, when picked from what was bought.
    unit_price: Optional[float] = Field(default=None, ge=0, le=10_000_000)


class StockLine(BaseModel):
    # An item of what was bought, as many of it as were counted, at its price.
    item_name: str = Field(min_length=1, max_length=120)
    quantity: float = Field(gt=0, le=1_000_000)
    unit: Optional[str] = Field(default=None, max_length=20)
    unit_price: float = Field(ge=0, le=10_000_000)


class StockCountCreate(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    # All the stock at the prices it was bought for, without VAT.
    value: float = Field(ge=0, le=100_000_000)
    note: Optional[str] = Field(default=None, max_length=300)
    # Counted item by item - the value is then what they come to.
    lines: Optional[List[StockLine]] = Field(default=None, max_length=500)


def _require(user: User) -> None:
    if "manage_invoices" not in set(user.permissions or []):
        raise HTTPException(status_code=403, detail="Нямате права за тази операция")


def _past_day(text: str) -> date:
    day = business_day(text)
    if day is None:
        raise HTTPException(status_code=400, detail="Невалидна дата")
    if day > today_local():
        raise HTTPException(status_code=400, detail="Записът не може да е с бъдеща дата")
    return day


async def _listed(collection: str, scope: dict) -> List[dict]:
    since = (today_local() - timedelta(days=LIST_DAYS)).isoformat()
    rows = await server.db[collection].find(
        {"$and": [scope, {"date": {"$gte": since}}]}, {"_id": 0, "company_id": 0},
    ).sort([("date", -1), ("created_at", -1)]).to_list(ALL_ROWS)
    for row in rows:
        row.pop("created_at", None)
    return rows


@router.get("/write-offs")
async def list_write_offs(current_user: User = Depends(get_current_user)):
    _require(current_user)
    _, scope = await get_company_scope(current_user)
    return await _listed("write_offs", scope)


@router.post("/write-offs")
async def create_write_off(payload: WriteOffCreate, current_user: User = Depends(get_current_user)):
    _require(current_user)
    company_id, _ = await get_company_scope(current_user)
    day = _past_day(payload.date)
    doc = {
        "id": str(uuid.uuid4()), "company_id": company_id, "user_id": current_user.user_id, "date": day.isoformat(),
        "item_name": payload.item_name.strip(), "quantity": round(payload.quantity, 3), "unit": payload.unit.strip(),
        "value": round(payload.value, 2), "reason": payload.reason.strip(),
        "unit_price": round(payload.unit_price, 4) if payload.unit_price is not None else None,
        "created_at": datetime.now(timezone.utc),
    }
    await server.db.write_offs.insert_one(dict(doc))
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="create", entity_type="write_off",
        entity_id=doc["id"], company_id=company_id,
        details={"item": doc["item_name"], "quantity": doc["quantity"], "unit": doc["unit"], "value": doc["value"]},
    )
    doc.pop("created_at")
    doc.pop("company_id")
    return doc


@router.delete("/write-offs/{record_id}")
async def delete_write_off(record_id: str, current_user: User = Depends(get_current_user)):
    _require(current_user)
    company_id, scope = await get_company_scope(current_user)
    gone = await server.db.write_offs.find_one_and_delete({"$and": [scope, {"id": record_id}]})
    if not gone:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="delete", entity_type="write_off",
        entity_id=record_id, company_id=company_id, details={"item": gone.get("item_name"), "value": gone.get("value")},
    )
    return {"message": "OK"}


@router.get("/stock-counts")
async def list_stock_counts(current_user: User = Depends(get_current_user)):
    _require(current_user)
    _, scope = await get_company_scope(current_user)
    return await _listed("stock_counts", scope)


@router.post("/stock-counts")
async def create_stock_count(payload: StockCountCreate, current_user: User = Depends(get_current_user)):
    _require(current_user)
    company_id, _ = await get_company_scope(current_user)
    day = _past_day(payload.date)
    lines: List[Dict[str, Any]] = [
        {"item_name": line.item_name.strip(), "quantity": round(line.quantity, 3), "unit": (line.unit or "").strip() or None,
         "unit_price": round(line.unit_price, 4), "value": round(line.quantity * line.unit_price, 2)}
        for line in payload.lines or []
    ]
    doc = {
        "id": str(uuid.uuid4()), "company_id": company_id, "user_id": current_user.user_id, "date": day.isoformat(),
        "value": round(sum(float(line["value"]) for line in lines), 2) if lines else round(payload.value, 2),
        "note": (payload.note or "").strip() or None, "lines": lines or None,
        "created_at": datetime.now(timezone.utc),
    }
    await server.db.stock_counts.insert_one(dict(doc))
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="create", entity_type="stock_count",
        entity_id=doc["id"], company_id=company_id,
        details={"date": doc["date"], "value": doc["value"], "items": len(lines)},
    )
    doc.pop("created_at")
    doc.pop("company_id")
    return doc


@router.delete("/stock-counts/{record_id}")
async def delete_stock_count(record_id: str, current_user: User = Depends(get_current_user)):
    _require(current_user)
    company_id, scope = await get_company_scope(current_user)
    gone = await server.db.stock_counts.find_one_and_delete({"$and": [scope, {"id": record_id}]})
    if not gone:
        raise HTTPException(status_code=404, detail="Записът не е намерен")
    await audit_service.log_action(
        user_id=current_user.user_id, user_name=current_user.name, action="delete", entity_type="stock_count",
        entity_id=record_id, company_id=company_id, details={"date": gone.get("date"), "value": gone.get("value")},
    )
    return {"message": "OK"}
