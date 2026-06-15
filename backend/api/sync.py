import json
import os
import time
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
from config import WARERA_API_KEY
from db.database import get_db
from services.trade_service import fetch_all_transactions, parse_transactions
from services.pnl import rebuild_positions
from services.order_service import fetch_my_open_orders
from services.market_service import fetch_and_save_market_prices
from services.company_service import fetch_companies_with_production
from services.production_service import compute_production_summary
from scripts.import_json import (
    save_trades, save_trade_pnl, save_production_trades,
    save_positions, save_pnl_history,
    save_open_orders, save_craft_events, save_equipment_trades,
)

router = APIRouter(prefix="/api/sync", tags=["sync"])


class SyncResult(BaseModel):
    trades_saved: int
    craft_events_saved: int
    equipment_trades_saved: int
    production_entries_saved: int
    orders_found: int
    message: str


def _log_sync(result: dict, duration_ms: int, source: str) -> None:
    """Bewaart de uitkomst van een sync-poging in sync_log voor de status-badge."""
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO sync_log (ran_at, ok, duration_ms, trades_saved, orders_found, errors, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    datetime.now(timezone.utc).isoformat(),
                    1 if result["fetch_ok"] else 0,
                    duration_ms,
                    result["trades_saved"],
                    result["orders_found"],
                    json.dumps(result["errors"]) if result["errors"] else None,
                    source,
                ),
            )
            conn.commit()
    except Exception as e:
        print(f"[SYNC] sync_log schrijven mislukt: {e}")


def run_sync(source: str = "manual") -> dict:
    """
    Voert de volledige sync-keten uit met PER-STAP foutafhandeling en geeft een
    resultaat-dict terug. Gedeeld door de POST /api/sync endpoint en de
    autosync-loop in main.py zodat beide identiek werken. De uitkomst wordt in
    sync_log bewaard (voor de status-badge).

    De transactie-fetch is de enige kritieke stap: mislukt die, dan stopt de
    keten en is `fetch_ok=False`. Alle overige stappen falen "zacht" (gelogd in
    `errors`) zodat een tijdelijke deelstoring de rest niet blokkeert.

    Geeft terug:
      {fetch_ok, trades_saved, craft_events_saved, equipment_trades_saved,
       production_entries_saved, orders_found, errors: {stap: bericht}}
    """
    _started = time.monotonic()
    today = datetime.now(timezone.utc).date().isoformat()
    result = {
        "fetch_ok": False,
        "trades_saved": 0,
        "craft_events_saved": 0,
        "equipment_trades_saved": 0,
        "production_entries_saved": 0,
        "orders_found": 0,
        "errors": {},
    }

    # 1. Transacties ophalen — KRITIEK. Bij fout stoppen we de keten.
    #    Incrementeel: de volledige historie staat al in de DB; we halen alleen
    #    transacties op nieuwer dan de meest recente die we al hebben (API is
    #    nieuwste-eerst → vroeg stoppen). Eerste sync (lege DB) = volledige fetch.
    #    INSERT OR REPLACE dedupliceert de grens-transacties.
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT MAX(ts) FROM ("
            "  SELECT MAX(timestamp) ts FROM trades"
            "  UNION ALL SELECT MAX(timestamp) FROM equipment_trades"
            ")"
        )
        last_ts = cur.fetchone()[0]
    try:
        raw_items = fetch_all_transactions(since_ts=last_ts)
    except Exception as e:
        result["errors"]["transactions"] = str(e)
        _log_sync(result, int((time.monotonic() - _started) * 1000), source)
        return result
    result["fetch_ok"] = True

    # 2. Verwerken en opslaan
    commodity_trades, craft_events, equipment_trades = parse_transactions(raw_items)
    if commodity_trades:
        save_trades(commodity_trades)
    save_equipment_trades(equipment_trades)
    result["trades_saved"] = len(commodity_trades)
    result["craft_events_saved"] = len(craft_events)
    result["equipment_trades_saved"] = len(equipment_trades)

    # 3. Dagelijkse bedrijfsproductie (niet kritiek)
    try:
        companies = fetch_companies_with_production()
        production = compute_production_summary(companies, since=today)
        result["production_entries_saved"] = save_production_trades(production, today)
    except Exception as e:
        result["errors"]["production"] = str(e)
        print(f"[SYNC] Productieberekening mislukt (niet kritiek): {e}")

    # 4. Posities-rebuild (secundair, voor de fysieke voorraad-/orders-weergave) over
    #    de VOLLEDIGE historie, zonder snapshot-seed. De primaire trading-P&L draait
    #    on-demand via het buy-lot FIFO model (/api/pnl/trading).
    try:
        with get_db() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, timestamp, side, item_code, qty, price_per_unit, fee "
                "FROM trades ORDER BY timestamp"
            )
            all_trades = [dict(r) for r in cur.fetchall()]

        positions, sell_pnl = rebuild_positions([], all_trades)
        save_trade_pnl(sell_pnl)
        save_positions(positions)
        save_pnl_history(positions)
        save_craft_events(craft_events, positions)
    except Exception as e:
        result["errors"]["positions"] = str(e)
        print(f"[SYNC] Positie-rebuild mislukt: {e}")

    # 5. Open orders + marktprijzen (beide niet kritiek)
    try:
        orders = fetch_my_open_orders()
        save_open_orders(orders)
        result["orders_found"] = len(orders)
    except Exception as e:
        result["errors"]["orders"] = str(e)
        print(f"[SYNC] Open orders ophalen mislukt: {e}")

    try:
        fetch_and_save_market_prices()
    except Exception as e:
        result["errors"]["market_prices"] = str(e)
        print(f"[SYNC] Marktprijzen ophalen mislukt: {e}")

    _log_sync(result, int((time.monotonic() - _started) * 1000), source)
    return result


@router.post("", response_model=SyncResult)
def trigger_sync():
    if not WARERA_API_KEY:
        raise HTTPException(status_code=503, detail="Geen WARERA_API_KEY geconfigureerd.")

    r = run_sync()
    if not r["fetch_ok"]:
        raise HTTPException(
            status_code=502,
            detail=f"WarEra API onbereikbaar: {r['errors'].get('transactions', 'onbekend')}",
        )

    msg = (
        f"{r['trades_saved']} trades, {r['craft_events_saved']} crafts, "
        f"{r['production_entries_saved']} productie-entries, {r['orders_found']} orders bijgewerkt."
    )
    if r["errors"]:
        msg += f" Waarschuwingen: {', '.join(r['errors'].keys())}."

    return SyncResult(
        trades_saved=r["trades_saved"],
        craft_events_saved=r["craft_events_saved"],
        equipment_trades_saved=r["equipment_trades_saved"],
        production_entries_saved=r["production_entries_saved"],
        orders_found=r["orders_found"],
        message=msg,
    )


@router.get("/cron")
def cron_sync(request: Request):
    """
    Door Vercel Cron aangeroepen sync (serverless heeft geen achtergrondlus).
    Beveiligd met CRON_SECRET: Vercel stuurt automatisch
    `Authorization: Bearer $CRON_SECRET` mee zodra die env-var gezet is.
    Dit pad is uitgezonderd van de login-beveiliging, dus de secret-check is hier
    de enige bescherming.
    """
    secret = os.getenv("CRON_SECRET")
    if secret:
        if request.headers.get("authorization", "") != f"Bearer {secret}":
            raise HTTPException(status_code=403, detail="Ongeldige cron-secret.")
    if not WARERA_API_KEY:
        raise HTTPException(status_code=503, detail="Geen WARERA_API_KEY geconfigureerd.")
    r = run_sync("cron")
    return {
        "fetch_ok": r["fetch_ok"],
        "trades_saved": r["trades_saved"],
        "orders_found": r["orders_found"],
        "errors": list(r["errors"].keys()),
    }


class SyncStatus(BaseModel):
    last_run: Optional[str] = None
    ok: Optional[bool] = None
    age_seconds: Optional[float] = None
    duration_ms: Optional[int] = None
    trades_saved: Optional[int] = None
    orders_found: Optional[int] = None
    errors: dict = {}
    source: Optional[str] = None


@router.get("/status", response_model=SyncStatus)
def get_sync_status():
    """Laatste sync-uitkomst voor de status-badge (vers/oud, geslaagd/gefaald)."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT ran_at, ok, duration_ms, trades_saved, orders_found, errors, source "
            "FROM sync_log ORDER BY id DESC LIMIT 1"
        )
        row = cur.fetchone()
    if not row:
        return SyncStatus()
    ran_at = row["ran_at"]
    age = None
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(ran_at)).total_seconds()
    except (ValueError, TypeError):
        pass
    return SyncStatus(
        last_run=ran_at,
        ok=bool(row["ok"]),
        age_seconds=age,
        duration_ms=row["duration_ms"],
        trades_saved=row["trades_saved"],
        orders_found=row["orders_found"],
        errors=json.loads(row["errors"]) if row["errors"] else {},
        source=row["source"],
    )
