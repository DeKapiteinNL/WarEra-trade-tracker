from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from db.database import get_db
from scripts.import_json import load_snapshot_items, load_snapshot_timestamp, save_trade_pnl, save_positions, save_pnl_history
from services.pnl import rebuild_positions
from services.production_service import PRODUCTION_RECIPES
from services.market_service import get_cached_prices

router = APIRouter(prefix="/api/production", tags=["production"])


class RoiEntry(BaseModel):
    item_code: str
    pp_per_unit: float
    input_code: Optional[str]
    input_qty: float
    output_price: Optional[float]
    input_cost: Optional[float]      # commodity-kost van de inputs per outputeenheid
    margin_per_unit: Optional[float]  # output_price - input_cost (excl. arbeid/PP)
    margin_pct: Optional[float]       # margin / input_cost (None bij grondstof zonder input)
    value_per_pp: Optional[float]     # margin_per_unit / pp_per_unit — winst per productiepunt
    raw_input_value: Optional[float]  # opbrengst als je de input ipv het product zou verkopen
    worth_processing: Optional[bool]  # loont verwerken t.o.v. input direct verkopen?


class RoiResponse(BaseModel):
    items: list[RoiEntry]
    note: str


@router.get("/roi", response_model=RoiResponse)
def get_production_roi():
    """
    Productie-rendement per recept op basis van huidige marktprijzen: wat levert
    elk product op per productiepunt (PP — de schaarse resource), en loont het om
    een grondstof te verwerken i.p.v. direct te verkopen.

    Arbeid/PP zelf heeft geen €-kost in het spel; 'margin' is dus excl. arbeid en
    'value_per_pp' (winst per PP) is de eerlijke efficiëntiemaat om op te sturen.
    """
    prices = get_cached_prices()
    items = []
    for code, rec in PRODUCTION_RECIPES.items():
        pp = rec["pp_per_unit"]
        out_price = prices.get(code)
        in_code = rec.get("input_code")
        in_qty = rec.get("input_qty", 0) or 0
        in_cost = None
        if in_code:
            in_price = prices.get(in_code)
            in_cost = in_qty * in_price if in_price is not None else None
        else:
            in_cost = 0.0   # grondstof: geen commodity-input

        margin = None
        if out_price is not None and in_cost is not None:
            margin = out_price - in_cost
        margin_pct = (margin / in_cost) if (margin is not None and in_cost and in_cost > 0) else None
        value_per_pp = (margin / pp) if (margin is not None and pp > 0) else None

        # Verwerken vs input direct verkopen: bij in_qty input krijg je 1 output.
        raw_input_value = None
        worth_processing = None
        if in_code and in_qty > 0 and in_code in prices and out_price is not None:
            raw_input_value = in_qty * prices[in_code]
            worth_processing = out_price > raw_input_value

        items.append(RoiEntry(
            item_code=code, pp_per_unit=pp, input_code=in_code, input_qty=in_qty,
            output_price=out_price, input_cost=in_cost, margin_per_unit=margin,
            margin_pct=margin_pct, value_per_pp=value_per_pp,
            raw_input_value=raw_input_value, worth_processing=worth_processing,
        ))

    # Sorteer op winst per PP (hoogste eerst); items zonder prijs achteraan.
    items.sort(key=lambda x: (x.value_per_pp is None, -(x.value_per_pp or 0)))
    return RoiResponse(
        items=items,
        note="Winst per PP = output-prijs − inputkosten, gedeeld door PP/stuk. Excl. arbeidskost (PP heeft geen €-prijs).",
    )


class ProductionEntry(BaseModel):
    item_code: str
    qty: float
    produced_at: Optional[str] = None


class ProductionResponse(BaseModel):
    id: str
    item_code: str
    qty: float
    produced_at: str


@router.post("", response_model=ProductionResponse, status_code=201)
def add_production(entry: ProductionEntry):
    if entry.qty <= 0:
        raise HTTPException(status_code=422, detail="qty moet groter zijn dan 0")

    produced_at = entry.produced_at or datetime.now(timezone.utc).isoformat()
    trade_id = f"prod_{entry.item_code}_{produced_at}"

    with get_db() as conn:
        conn.execute("""
            INSERT OR REPLACE INTO trades
                (id, timestamp, side, item_code, qty, price_per_unit, total, fee, raw_json)
            VALUES (?, ?, 'production', ?, ?, 0, 0, 0, NULL)
        """, (trade_id, produced_at, entry.item_code, entry.qty, entry.qty))
        conn.commit()

    _rebuild_and_save()

    return ProductionResponse(id=trade_id, item_code=entry.item_code,
                              qty=entry.qty, produced_at=produced_at)


@router.get("", response_model=list[ProductionResponse])
def list_production():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, item_code, qty, timestamp AS produced_at "
            "FROM trades WHERE side = 'production' ORDER BY timestamp DESC"
        )
        rows = cur.fetchall()
    return [ProductionResponse(**dict(r)) for r in rows]


@router.delete("/{trade_id}", status_code=204)
def delete_production(trade_id: str):
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM trades WHERE id = ? AND side = 'production'", (trade_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="Productie-invoer niet gevonden")
        conn.execute("DELETE FROM trades WHERE id = ?", (trade_id,))
        conn.commit()
    _rebuild_and_save()


def _rebuild_and_save():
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
            cur.execute("SELECT id, timestamp, side, item_code, qty, price_per_unit, fee FROM trades ORDER BY timestamp")
        trades = [dict(r) for r in cur.fetchall()]

    positions, sell_pnl = rebuild_positions(snapshot, trades)
    save_trade_pnl(sell_pnl)
    save_positions(positions)
    save_pnl_history(positions)
