from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import Optional
from db.database import get_db
from services.market_service import get_cached_prices
from services.pnl import compute_fifo_trading
from datetime import datetime, timezone, timedelta

router = APIRouter(prefix="/api/pnl", tags=["pnl"])


class PnlSummary(BaseModel):
    realized_period: float
    realized_all_time: float
    unrealized_total: float
    open_positions: int
    last_sync: Optional[str]
    book_value: float


class PnlTimelineEntry(BaseModel):
    date: str
    item_code: str
    realized_pnl: float


@router.get("/summary", response_model=PnlSummary)
def get_pnl_summary(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (1=vandaag, 7=week). Weglaten = all-time.")):
    today = datetime.now(timezone.utc).date()

    with get_db() as conn:
        cur = conn.cursor()

        # Period P&L: rechtstreeks van sell-trades met tijdfilter op echte timestamp
        if days is not None:
            # day=1 -> vandaag (alles vanaf begin van vandaag UTC)
            date_from = (today - timedelta(days=days - 1)).isoformat()
            cur.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0) FROM trades "
                "WHERE side = 'sell' AND realized_pnl IS NOT NULL AND timestamp >= ?",
                (date_from,),
            )
        else:
            cur.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0) FROM trades "
                "WHERE side = 'sell' AND realized_pnl IS NOT NULL"
            )
        realized_period = cur.fetchone()[0]

        # All-time: van alle sell-trades (full-history rebuild)
        cur.execute(
            "SELECT COALESCE(SUM(realized_pnl), 0) FROM trades "
            "WHERE side = 'sell' AND realized_pnl IS NOT NULL"
        )
        realized_all_time = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM positions WHERE qty > 0")
        open_positions = cur.fetchone()[0]

        cur.execute("SELECT MAX(last_updated) FROM positions")
        last_sync = cur.fetchone()[0]

        cur.execute("SELECT item_code, qty, avg_cost FROM positions WHERE qty > 0")
        open_pos = cur.fetchall()

    prices = get_cached_prices()
    # book_value en unrealized_total over DEZELFDE positieset (alle open posities,
    # qty > 0) zodat de KPI's op elkaar aansluiten. Posities zonder marktprijs
    # dragen 0 bij aan unrealized (niet te waarderen) maar tellen wel in book_value.
    book_value = 0.0
    unrealized_total = 0.0
    for row in open_pos:
        book_value += row["qty"] * row["avg_cost"]
        if row["item_code"] in prices:
            unrealized_total += row["qty"] * (prices[row["item_code"]] - row["avg_cost"])

    return PnlSummary(
        realized_period=realized_period,
        realized_all_time=realized_all_time,
        unrealized_total=unrealized_total,
        open_positions=open_positions,
        last_sync=last_sync,
        book_value=book_value,
    )


@router.get("/timeline", response_model=list[PnlTimelineEntry])
def get_pnl_timeline(
    item: Optional[str] = None,
    granularity: str = Query("day", pattern="^(day|week)$"),
):
    """
    Per-dag of per-week gerealiseerde P&L, direct van sell-trades.
    Tijdfilter werkt op echte trade-timestamp, niet op sync-datum.
    """
    filters = ["side = 'sell'", "realized_pnl IS NOT NULL"]
    params: list = []

    if item:
        filters.append("item_code = ?")
        params.append(item)

    where = "WHERE " + " AND ".join(filters)
    if granularity == "week":
        date_expr = "strftime('%Y-W%W', timestamp)"
    else:
        date_expr = "date(timestamp)"

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT {date_expr} AS date, item_code, SUM(realized_pnl) AS realized_pnl "
            f"FROM trades {where} "
            f"GROUP BY {date_expr}, item_code "
            f"ORDER BY date ASC",
            params,
        )
        rows = cur.fetchall()
    return [PnlTimelineEntry(**dict(r)) for r in rows]


class TradingEntry(BaseModel):
    item_code: str
    bought_qty: float
    buy_avg: Optional[float]
    sold_qty: float
    matched_qty: float          # gematchte buy↔sell hoeveelheid (≤ totaal gekocht) = echte flips
    matched_buy_avg: Optional[float]   # gem. inkoopprijs van de gematchte lots
    matched_sell_avg: Optional[float]  # gem. verkoopprijs van de gematchte verkopen
    sell_avg: Optional[float]
    trading_pnl: float
    factory_sold_qty: float
    factory_revenue: float


class InkoopEntry(BaseModel):
    item_code: str
    qty: float
    avg_cost: Optional[float]
    value: float                      # boekwaarde tegen inkoopprijs
    market_price: Optional[float] = None
    unrealized: Optional[float] = None  # qty * (markt - inkoop), indien markt bekend


class TradingSummary(BaseModel):
    items: list[TradingEntry]
    total_trading_pnl: float
    total_factory_revenue: float
    inkoop: list[InkoopEntry]
    inkoop_total_value: float


@router.get("/trading", response_model=TradingSummary)
def get_trading_pnl(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (1=vandaag). Weglaten = all-time.")):
    """
    Buy-lot FIFO over de VOLLEDIGE markthistorie (cashflow-model):
    - **Trading-winst**: markt-buys gematcht tegen markt-sells (wat je geflipt hebt).
    - **Fabrieksinkomen**: bruto opbrengst van verkopen zonder koop-lot (= verkoop
      van fabrieks-/basisgoederen) — apart getoond, geen kostbasis.
    - **Inkoopvoorraad**: ingekochte goederen die nog niet verkocht/verbruikt zijn
      (resterende buy-lots) met gemiddelde inkoopprijs.

    Verbruik (crafting/fabriek/gevecht) boekt buy-lots FIFO af. Fabrieksoutput is
    geen koop-lot. Géén snapshot-seed: opening-/fabrieksverkoop = fabrieksinkomen.

    Met `days` zijn trading-winst/fabrieksinkomen periode-gevoelig (lots worden over
    de volledige historie opgebouwd; de inkoopvoorraad is altijd 'nu').
    """
    from scripts.import_json import load_inventory_counts

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT side, item_code, qty, price_per_unit, timestamp "
            "FROM trades ORDER BY timestamp"
        )
        trades = [dict(r) for r in cur.fetchall()]

    period_start = None
    if days is not None:
        today = datetime.now(timezone.utc).date()
        period_start = (today - timedelta(days=days - 1)).isoformat()

    reconciliations = load_inventory_counts()
    fifo = compute_fifo_trading(trades, None, period_start, reconciliations)
    prices = get_cached_prices()

    items = [
        TradingEntry(
            item_code=code,
            bought_qty=v["bought_qty"], buy_avg=v["buy_avg"],
            sold_qty=v["sold_qty"], matched_qty=v["matched_qty"],
            matched_buy_avg=v["matched_buy_avg"], matched_sell_avg=v["matched_sell_avg"],
            sell_avg=v["sell_avg"],
            trading_pnl=v["trading_pnl"],
            factory_sold_qty=v["factory_sold_qty"], factory_revenue=v["factory_revenue"],
        )
        for code, v in sorted(fifo.items(), key=lambda kv: kv[1]["trading_pnl"], reverse=True)
        if v["bought_qty"] > 0 or v["sold_qty"] > 0
    ]

    inkoop = []
    for code, v in sorted(fifo.items(), key=lambda kv: kv[1]["held_value"], reverse=True):
        if v["held_qty"] > 1e-9:
            mp = prices.get(code)
            unreal = v["held_qty"] * (mp - v["held_avg_cost"]) if (mp is not None and v["held_avg_cost"] is not None) else None
            inkoop.append(InkoopEntry(
                item_code=code, qty=v["held_qty"], avg_cost=v["held_avg_cost"],
                value=v["held_value"], market_price=mp, unrealized=unreal,
            ))

    return TradingSummary(
        items=items,
        total_trading_pnl=sum(i.trading_pnl for i in items),
        total_factory_revenue=sum(i.factory_revenue for i in items),
        inkoop=inkoop,
        inkoop_total_value=sum(i.value for i in inkoop),
    )
