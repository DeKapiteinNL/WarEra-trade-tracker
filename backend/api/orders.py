from fastapi import APIRouter
from pydantic import BaseModel
from datetime import datetime, timezone
from db.database import get_db

router = APIRouter(prefix="/api/orders", tags=["orders"])


class OpenOrder(BaseModel):
    id: str
    item_code: str
    side: str
    qty: float
    price: float
    placed_at: str
    source: str = "api"


class OrdersSummary(BaseModel):
    buy_orders: list[OpenOrder]
    sell_orders: list[OpenOrder]
    total_buy_value: float
    total_sell_value: float


class ManualOrder(BaseModel):
    item_code: str
    side: str          # 'buy' of 'sell'
    qty: float
    price: float


class ManualOrdersResult(BaseModel):
    saved: int
    message: str


@router.get("", response_model=OrdersSummary)
def get_open_orders():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, item_code, side, qty, price, placed_at, source "
            "FROM open_orders ORDER BY item_code, price"
        )
        rows = [OpenOrder(**dict(r)) for r in cur.fetchall()]

    buy_orders = [r for r in rows if r.side == "buy"]
    sell_orders = [r for r in rows if r.side == "sell"]

    return OrdersSummary(
        buy_orders=buy_orders,
        sell_orders=sell_orders,
        total_buy_value=sum(o.qty * o.price for o in buy_orders),
        total_sell_value=sum(o.qty * o.price for o in sell_orders),
    )


@router.post("/manual", response_model=ManualOrdersResult)
def set_manual_orders(orders: list[ManualOrder]):
    """
    Vervangt de VOLLEDIGE set handmatige orders (source='manual') door de
    aangeleverde lijst ("wis & herplak"). Auto-gesyncte orders (source='api')
    blijven onaangeroerd.
    """
    placed_at = datetime.now(timezone.utc).isoformat()
    rows = [
        (
            f"manual_{o.side}_{o.item_code}_{i}",
            o.item_code, o.side, o.qty, o.price, placed_at, placed_at,
        )
        for i, o in enumerate(orders)
    ]
    with get_db() as conn:
        conn.execute("DELETE FROM open_orders WHERE source = 'manual'")
        if rows:
            conn.executemany(
                "INSERT INTO open_orders "
                "(id, item_code, side, qty, price, placed_at, synced_at, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'manual')",
                rows,
            )
        conn.commit()

    return ManualOrdersResult(
        saved=len(rows),
        message=f"{len(rows)} handmatige order(s) opgeslagen.",
    )
