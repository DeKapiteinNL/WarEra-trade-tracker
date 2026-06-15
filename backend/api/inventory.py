from fastapi import APIRouter
from pydantic import BaseModel
from db.database import get_db
from scripts.import_json import save_inventory_count, load_inventory_counts

router = APIRouter(prefix="/api/inventory", tags=["inventory"])


class CountItem(BaseModel):
    item_code: str
    actual_qty: float


class CountRequest(BaseModel):
    items: list[CountItem] = []


class CountResponse(BaseModel):
    items_saved: int
    counted_at: str | None = None


@router.post("/count", response_model=CountResponse)
def set_count(body: CountRequest):
    """
    Werkelijke voorraadtelling opslaan om de buy-lot inkoopvoorraad te reconciliëren.
    Op het telmoment worden de buy-lots per item teruggebracht tot deze aantallen
    (overschot = onregistreerd fabrieksverbruik, FIFO van de oudste lots afgeboekt).
    """
    n = save_inventory_count([{"item_code": i.item_code, "actual_qty": i.actual_qty} for i in body.items])
    counts = load_inventory_counts()
    counted_at = next(iter(counts.values()))[0] if counts else None
    return CountResponse(items_saved=n, counted_at=counted_at)


@router.get("/count")
def get_count():
    """Huidige telling als lijst {item_code, actual_qty, counted_at}."""
    counts = load_inventory_counts()
    return [
        {"item_code": code, "actual_qty": qty, "counted_at": ts}
        for code, (ts, qty) in counts.items()
    ]
