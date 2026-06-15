from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone, timedelta
from db.database import get_db

router = APIRouter(prefix="/api/trades", tags=["trades"])


class Trade(BaseModel):
    id: str
    timestamp: str
    side: str
    item_code: str
    qty: float
    price_per_unit: float
    total: float
    fee: float


class TradesResponse(BaseModel):
    items: list[Trade]
    total: int
    limit: int
    offset: int


@router.get("", response_model=TradesResponse)
def get_trades(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    item: Optional[str] = None,
    side: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
):
    filters = []
    params: list = []

    if item:
        filters.append("item_code = ?")
        params.append(item)
    if side:
        filters.append("side = ?")
        params.append(side)
    if from_date:
        filters.append("timestamp >= ?")
        params.append(from_date)
    if to_date:
        filters.append("timestamp <= ?")
        params.append(to_date)

    where = f"WHERE {' AND '.join(filters)}" if filters else ""

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(f"SELECT COUNT(*) FROM trades {where}", params)
        total = cur.fetchone()[0]

        cur.execute(
            f"SELECT id, timestamp, side, item_code, qty, price_per_unit, total, fee "
            f"FROM trades {where} ORDER BY timestamp DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        )
        rows = cur.fetchall()

    return TradesResponse(
        items=[Trade(**dict(r)) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


class FlowEntry(BaseModel):
    item_code: str
    buy_qty: float
    buy_avg_price: Optional[float]
    buy_total: float
    sell_qty: float
    sell_avg_price: Optional[float]
    sell_total: float
    net_qty: float


@router.get("/flow", response_model=list[FlowEntry])
def get_flow(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (weglaten = all-time)")):
    """
    Gekocht/verkocht per product over een periode — alleen markt-trades (buy/sell),
    GEEN fabrieks-/craft-stromen. Gemiddelde prijs = SUM(total)/SUM(qty).
    """
    params: list = []
    where = "WHERE side IN ('buy','sell')"
    if days is not None:
        date_from = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()
        where += " AND timestamp >= ?"
        params.append(date_from)

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT item_code,
                   SUM(CASE WHEN side='buy'  THEN qty   ELSE 0 END) AS buy_qty,
                   SUM(CASE WHEN side='buy'  THEN total ELSE 0 END) AS buy_total,
                   SUM(CASE WHEN side='sell' THEN qty   ELSE 0 END) AS sell_qty,
                   SUM(CASE WHEN side='sell' THEN total ELSE 0 END) AS sell_total
            FROM trades {where}
            GROUP BY item_code
            ORDER BY item_code
            """,
            params,
        )
        rows = cur.fetchall()

    result = []
    for r in rows:
        buy_qty = r["buy_qty"] or 0.0
        sell_qty = r["sell_qty"] or 0.0
        if buy_qty == 0 and sell_qty == 0:
            continue
        buy_total = r["buy_total"] or 0.0
        sell_total = r["sell_total"] or 0.0
        result.append(FlowEntry(
            item_code=r["item_code"],
            buy_qty=buy_qty,
            buy_avg_price=(buy_total / buy_qty) if buy_qty > 0 else None,
            buy_total=buy_total,
            sell_qty=sell_qty,
            sell_avg_price=(sell_total / sell_qty) if sell_qty > 0 else None,
            sell_total=sell_total,
            net_qty=buy_qty - sell_qty,
        ))
    return result
