from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Literal, Optional
from datetime import datetime, timezone
from db.database import get_db
from scripts.import_json import (
    load_snapshot_items, load_snapshot_timestamp,
    save_trade_pnl, save_positions, save_pnl_history,
)
from services.pnl import rebuild_positions

router = APIRouter(prefix="/api/consume", tags=["consume"])

ConsumeReason = Literal["battle", "upgrade", "other"]

SIDE_MAP: dict[str, str] = {
    "battle":  "battle_consume",
    "upgrade": "upgrade_consume",
    "other":   "battle_consume",   # valt terug op battle_consume voor rebuild
}


class ConsumeEntry(BaseModel):
    item_code: str
    qty: float
    reason: ConsumeReason
    note: Optional[str] = None
    consumed_at: Optional[str] = None


class ConsumeResponse(BaseModel):
    id: str
    item_code: str
    qty: float
    reason: str
    note: Optional[str]
    consumed_at: str


@router.post("", response_model=ConsumeResponse, status_code=201)
def add_consumption(entry: ConsumeEntry):
    if entry.qty <= 0:
        raise HTTPException(status_code=422, detail="qty moet groter zijn dan 0")

    consumed_at = entry.consumed_at or datetime.now(timezone.utc).isoformat()
    side = SIDE_MAP[entry.reason]
    trade_id = f"consume_{entry.reason}_{entry.item_code}_{consumed_at}"

    with get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO trades
                (id, timestamp, side, item_code, qty, price_per_unit, total, fee, raw_json)
            VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?)
        """, (trade_id, consumed_at, side, entry.item_code, entry.qty,
              f'{{"reason":"{entry.reason}","note":"{entry.note or ""}"}}'))
        conn.commit()

    _rebuild()
    return ConsumeResponse(
        id=trade_id,
        item_code=entry.item_code,
        qty=entry.qty,
        reason=entry.reason,
        note=entry.note,
        consumed_at=consumed_at,
    )


@router.get("", response_model=list[ConsumeResponse])
def list_consumption():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT id, item_code, qty, timestamp AS consumed_at,
                   CASE side
                       WHEN 'battle_consume'  THEN 'battle'
                       WHEN 'upgrade_consume' THEN 'upgrade'
                       ELSE 'other'
                   END AS reason,
                   raw_json AS note
            FROM trades
            WHERE side IN ('battle_consume', 'upgrade_consume')
            ORDER BY timestamp DESC
        """)
        rows = cur.fetchall()
    return [ConsumeResponse(**dict(r)) for r in rows]


@router.delete("/{trade_id}", status_code=204)
def delete_consumption(trade_id: str):
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM trades WHERE id = ? AND side IN ('battle_consume','upgrade_consume')",
            (trade_id,)
        )
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Consumptie-invoer niet gevonden")
        conn.execute("DELETE FROM trades WHERE id = ?", (trade_id,))
        conn.commit()
    _rebuild()


def _rebuild():
    snapshot = load_snapshot_items()
    snapshot_ts = load_snapshot_timestamp()
    with get_db() as conn:
        cur = conn.cursor()
        if snapshot_ts:
            cur.execute(
                "SELECT id, timestamp, side, item_code, qty, price_per_unit, fee "
                "FROM trades WHERE timestamp >= ? ORDER BY timestamp",
                (snapshot_ts,),
            )
        else:
            cur.execute(
                "SELECT id, timestamp, side, item_code, qty, price_per_unit, fee "
                "FROM trades ORDER BY timestamp"
            )
        trades = [dict(r) for r in cur.fetchall()]

    positions, sell_pnl = rebuild_positions(snapshot, trades)
    save_trade_pnl(sell_pnl)
    save_positions(positions)
    save_pnl_history(positions)
