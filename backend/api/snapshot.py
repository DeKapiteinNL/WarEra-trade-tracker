from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from db.database import get_db
from services.pnl import rebuild_positions
from scripts.import_json import (
    purge_pre_snapshot, load_snapshot_items,
    save_positions, save_pnl_history, save_trade_pnl,
)

router = APIRouter(prefix="/api/snapshot", tags=["snapshot"])


class SnapshotItem(BaseModel):
    item_code: str
    qty: float
    open_avg_cost: float


class SnapshotRequest(BaseModel):
    cash: float = 0.0
    notes: Optional[str] = None
    items: list[SnapshotItem] = []


class SnapshotResponse(BaseModel):
    id: int
    timestamp: str
    cash: float
    items_count: int


@router.post("", response_model=SnapshotResponse, status_code=201)
def create_snapshot(body: SnapshotRequest):
    now = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO inventory_snapshot (timestamp, cash, notes) VALUES (?, ?, ?)",
            (now, body.cash, body.notes),
        )
        snapshot_id = cur.lastrowid

        conn.executemany(
            "INSERT INTO snapshot_items (snapshot_id, item_code, qty, open_avg_cost) VALUES (?, ?, ?, ?)",
            [(snapshot_id, item.item_code, item.qty, item.open_avg_cost) for item in body.items],
        )
        conn.commit()

    # Snapshot = 'dag nul': gooi alle transactie-data van vóór dit moment weg en
    # herbouw de posities vanaf de zojuist ingevoerde openingsbalans. Vanaf nu houdt
    # de tool alles vanaf dit punt bij.
    purge_pre_snapshot(now)
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, timestamp, side, item_code, qty, price_per_unit, fee "
            "FROM trades WHERE timestamp >= ? ORDER BY timestamp",
            (now,),
        )
        post_trades = [dict(r) for r in cur.fetchall()]
    positions, sell_pnl = rebuild_positions(load_snapshot_items(), post_trades)
    save_trade_pnl(sell_pnl)
    save_positions(positions)
    save_pnl_history(positions)

    return SnapshotResponse(
        id=snapshot_id,
        timestamp=now,
        cash=body.cash,
        items_count=len(body.items),
    )


@router.get("", response_model=list[SnapshotResponse])
def list_snapshots():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT s.id, s.timestamp, s.cash, COUNT(i.id) AS items_count "
            "FROM inventory_snapshot s "
            "LEFT JOIN snapshot_items i ON i.snapshot_id = s.id "
            "GROUP BY s.id ORDER BY s.timestamp DESC"
        )
        rows = cur.fetchall()
    return [SnapshotResponse(**dict(r)) for r in rows]
