from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from db.database import get_db
from services.market_service import get_cached_prices
from scripts.import_json import load_snapshot_items, load_snapshot_timestamp

router = APIRouter(prefix="/api/positions", tags=["positions"])


class Position(BaseModel):
    item_code: str
    qty: float
    avg_cost: float
    realized_pnl: float
    last_updated: str
    market_price: Optional[float] = None
    unrealized_pnl: Optional[float] = None


class DriftInput(BaseModel):
    item_code: str
    actual_qty: float


class DriftResult(BaseModel):
    item_code: str
    calculated_qty: float
    actual_qty: float
    drift: float          # calculated - actual; positief = niet-bijgehouden verbruik
    counted_at: str


@router.get("", response_model=list[Position])
def get_positions():
    prices = get_cached_prices()

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT item_code, qty, avg_cost, realized_pnl, last_updated "
            "FROM positions ORDER BY realized_pnl DESC"
        )
        rows = cur.fetchall()

    result = []
    for r in rows:
        pos = dict(r)
        market_price = prices.get(pos["item_code"])
        if market_price is not None and pos["qty"] > 0:
            pos["market_price"] = market_price
            pos["unrealized_pnl"] = pos["qty"] * (market_price - pos["avg_cost"])
        result.append(Position(**pos))

    return result


@router.post("/drift", response_model=list[DriftResult], status_code=200)
def submit_actual_inventory(entries: list[DriftInput]):
    """
    Sla de werkelijk getelde voorraad op en geef per item het verschil terug.
    drift = calculated_qty - actual_qty
      positief → we denken meer te hebben dan werkelijk (ongetrackt verbruik)
      negatief → we denken minder te hebben (bijv. ongeboekte ontvangst)
    """
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO drift_inventory (item_code, actual_qty, counted_at) VALUES (?, ?, ?)",
            [(e.item_code, e.actual_qty, now) for e in entries],
        )
        conn.commit()

        cur = conn.cursor()
        cur.execute("SELECT item_code, qty FROM positions")
        calc = {r["item_code"]: r["qty"] for r in cur.fetchall()}

    results = []
    for e in entries:
        calc_qty = calc.get(e.item_code, 0.0)
        results.append(DriftResult(
            item_code=e.item_code,
            calculated_qty=calc_qty,
            actual_qty=e.actual_qty,
            drift=round(calc_qty - e.actual_qty, 4),
            counted_at=now,
        ))
    return results


class MutationBreakdown(BaseModel):
    item_code: str
    snapshot_qty: float
    buy_in: float
    production_in: float
    craft_in: float
    sell_out: float
    craft_consume_out: float
    production_consume_out: float
    other_out: float
    expected_qty: float


@router.get("/mutations", response_model=list[MutationBreakdown])
def get_mutations():
    """
    Voorraadmutaties per item sinds de laatste snapshot, uitgesplitst naar bron
    (GROUP BY side). Verklaart waar de 'verwachte' voorraad vandaan komt:
      verwacht = snapshot + buy + productie + craft-output
                 − sell − craft-verbruik − productie-verbruik − overig-verbruik
    """
    snapshot_qty = {it["item_code"]: it["qty"] for it in load_snapshot_items()}
    snapshot_ts = load_snapshot_timestamp()

    params: list = []
    where = ""
    if snapshot_ts:
        where = "WHERE timestamp >= ?"
        params.append(snapshot_ts)

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT item_code, side, SUM(qty) AS q FROM trades {where} "
            f"GROUP BY item_code, side",
            params,
        )
        rows = cur.fetchall()

    items: dict[str, dict] = {}

    def _row(code: str) -> dict:
        if code not in items:
            items[code] = {
                "buy_in": 0.0, "production_in": 0.0, "craft_in": 0.0,
                "sell_out": 0.0, "craft_consume_out": 0.0,
                "production_consume_out": 0.0, "other_out": 0.0,
            }
        return items[code]

    for r in rows:
        code, side, q = r["item_code"], r["side"], r["q"] or 0.0
        m = _row(code)
        if side == "buy":
            m["buy_in"] += q
        elif side == "production":
            m["production_in"] += q
        elif side == "craft_output":
            m["craft_in"] += q
        elif side == "sell":
            m["sell_out"] += q
        elif side == "craft_consume":
            m["craft_consume_out"] += q
        elif side == "production_consume":
            m["production_consume_out"] += q
        elif side in ("battle_consume", "upgrade_consume"):
            m["other_out"] += q

    # snapshot-only items zonder mutaties tonen we ook
    for code in snapshot_qty:
        _row(code)

    result = []
    for code, m in items.items():
        snap = snapshot_qty.get(code, 0.0)
        expected = (snap + m["buy_in"] + m["production_in"] + m["craft_in"]
                    - m["sell_out"] - m["craft_consume_out"]
                    - m["production_consume_out"] - m["other_out"])
        result.append(MutationBreakdown(
            item_code=code, snapshot_qty=snap, expected_qty=expected, **m,
        ))

    result.sort(key=lambda x: x.item_code)
    return result


@router.get("/drift", response_model=list[DriftResult])
def get_drift():
    """Haal de laatste drift-telling op voor alle items met een opgeslagen telling."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT d.item_code, d.actual_qty, d.counted_at, COALESCE(p.qty, 0) AS calc_qty
            FROM drift_inventory d
            LEFT JOIN positions p ON p.item_code = d.item_code
            ORDER BY ABS(p.qty - d.actual_qty) DESC
        """)
        rows = cur.fetchall()

    return [
        DriftResult(
            item_code=r["item_code"],
            calculated_qty=r["calc_qty"],
            actual_qty=r["actual_qty"],
            drift=round(r["calc_qty"] - r["actual_qty"], 4),
            counted_at=r["counted_at"],
        )
        for r in rows
    ]
