"""
Importeert trades uit opgeslagen JSON-bestanden (response van het transaction-endpoint)
naar de database, en herberekent de posities + winst.

Gebruik:
    python backend/scripts/import_json.py "C:\\pad\\naar\\json-map"

Of zonder argument: dan zoekt het in de map ./sample_data
"""
import sys
import os
import json
import glob
from datetime import datetime, timezone

# Zorg dat we config + services kunnen importeren
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from db.database import get_db, init_db
from services.trade_service import parse_transactions
from services.pnl import rebuild_positions, calc_unrealized_pnl


def load_items_from_folder(folder: str) -> list:
    """Leest alle *.json bestanden in een map en verzamelt alle transactie-items."""
    all_items = []
    files = glob.glob(os.path.join(folder, "*.json"))
    if not files:
        print(f"Geen JSON-bestanden gevonden in: {folder}")
        return all_items

    for path in files:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        items = data["result"]["data"]["items"]
        all_items.extend(items)
        print(f"  {os.path.basename(path)}: {len(items)} transacties")
    return all_items


def save_trades(trades: list):
    """Zet trades in de database. Bestaande id's worden overgeschreven (INSERT OR REPLACE)."""
    with get_db() as conn:
        conn.executemany("""
            INSERT OR REPLACE INTO trades
                (id, timestamp, side, item_code, qty, price_per_unit, total, fee, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [(t["id"], t["timestamp"], t["side"], t["item_code"],
               t["qty"], t["price_per_unit"], t["total"], t["fee"],
               t.get("raw_json")) for t in trades])
        conn.commit()


def load_snapshot_items() -> list:
    """Haalt de items uit de meest recente openingsbalans (indien aanwezig)."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM inventory_snapshot ORDER BY timestamp DESC LIMIT 1")
        row = cur.fetchone()
        if not row:
            return []
        snapshot_id = row["id"]
        cur.execute("SELECT item_code, qty, open_avg_cost FROM snapshot_items WHERE snapshot_id = ?",
                    (snapshot_id,))
        return [{"item_code": r["item_code"], "qty": r["qty"], "open_avg_cost": r["open_avg_cost"]}
                for r in cur.fetchall()]


def load_snapshot_timestamp() -> str | None:
    """Geeft de timestamp van de meest recente snapshot terug (of None als geen snapshot bestaat)."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT timestamp FROM inventory_snapshot ORDER BY timestamp DESC LIMIT 1")
        row = cur.fetchone()
        return row["timestamp"] if row else None


def save_pnl_history(positions: dict):
    """Slaat dagelijkse P&L op als delta (winst van die dag) plus cumulatief totaal."""
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    taken_at = now.isoformat()

    with get_db() as conn:
        cur = conn.cursor()

        # Haal de meest recente cumulatieve P&L op per item (vóór vandaag)
        cur.execute("""
            SELECT h.item_code, h.cumulative_pnl
            FROM pnl_history h
            INNER JOIN (
                SELECT item_code, MAX(date) AS max_date
                FROM pnl_history
                WHERE date < ?
                GROUP BY item_code
            ) latest ON h.item_code = latest.item_code AND h.date = latest.max_date
        """, (today,))
        prev_cumulatives = {row["item_code"]: row["cumulative_pnl"] for row in cur.fetchall()}

        rows = []
        for code, pos in positions.items():
            cumulative = pos["realized_pnl"]
            prev = prev_cumulatives.get(code, 0.0)
            delta = cumulative - prev
            rows.append((today, code, delta, cumulative, taken_at))

        conn.executemany("""
            INSERT OR REPLACE INTO pnl_history
                (date, item_code, realized_pnl, cumulative_pnl, snapshot_taken_at)
            VALUES (?, ?, ?, ?, ?)
        """, rows)
        conn.commit()


def save_craft_events(craft_events: list, positions: dict = None):
    """
    Slaat craft-events op.
    Als `positions` wordt meegegeven (na rebuild), wordt ingredient_cost berekend
    als som van (ingredient_qty * gem_kostprijs_ingredient).
    """
    with get_db() as conn:
        cur = conn.cursor()
        for event in craft_events:
            cost = 0.0
            if positions and event.get("ingredients"):
                for ing in event["ingredients"]:
                    pos = positions.get(ing["item_code"])
                    if pos:
                        cost += ing["qty"] * pos["avg_cost"]
            cur.execute("""
                INSERT OR REPLACE INTO craft_events (item_id, item_code, crafted_at, ingredient_cost, stats)
                VALUES (?, ?, ?, ?, ?)
            """, (event["item_id"], event["item_code"], event["crafted_at"], cost, event.get("stats")))
        conn.commit()


def save_equipment_trades(equipment_trades: list):
    """Slaat equipment-markt-transacties op."""
    with get_db() as conn:
        conn.executemany("""
            INSERT OR REPLACE INTO equipment_trades
                (id, timestamp, side, item_code, item_id, qty, total, stats, state, max_state, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [(t["id"], t["timestamp"], t["side"], t["item_code"],
               t.get("item_id"), t["qty"], t["total"], t.get("stats"),
               t.get("state"), t.get("max_state"), t.get("raw_json"))
              for t in equipment_trades])
        conn.commit()


def save_open_orders(orders: list):
    """
    Vervangt de AUTO-gesynchroniseerde open orders (source='api') met de nieuwste
    sync-data. Handmatig ingevoerde orders (source='manual') blijven staan.
    """
    synced_at = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("DELETE FROM open_orders WHERE source = 'api'")
        conn.executemany("""
            INSERT INTO open_orders (id, item_code, side, qty, price, placed_at, synced_at, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'api')
        """, [(o["id"], o["item_code"], o["side"], o["qty"], o["price"], o["placed_at"], synced_at)
              for o in orders])
        conn.commit()


def save_production_trades(production: list, date: str):
    """
    Slaat dagelijkse productie op als trades (output + input-verbruik per bedrijf).
    Gebruikt UPSERT op datum-gebaseerde ID zodat re-sync veilig is.
    """
    rows = []
    for p in production:
        company_id = p["company_id"]
        item_code = p["item_code"]
        output_qty = p["output_qty"]
        if output_qty <= 0:
            continue

        # Output: grondstof of product dat aan inventaris wordt toegevoegd
        rows.append((
            f"prod_out_{company_id}_{date}",
            f"{date}T12:00:00.000Z",
            "production",
            item_code,
            output_qty,
            0.0, 0.0, 0.0,
        ))

        # Input-verbruik: grondstof die het bedrijf gebruikt (bijv. iron voor steel)
        if p.get("input_code") and p.get("input_consumed", 0) > 0:
            rows.append((
                f"prod_in_{company_id}_{date}",
                f"{date}T12:00:00.000Z",
                "production_consume",
                p["input_code"],
                p["input_consumed"],
                0.0, 0.0, 0.0,
            ))

    if not rows:
        return 0

    with get_db() as conn:
        conn.executemany("""
            INSERT OR REPLACE INTO trades
                (id, timestamp, side, item_code, qty, price_per_unit, total, fee)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)
        conn.commit()
    return len([r for r in rows if r[2] == "production"])


def save_trade_pnl(sell_pnl_records: list):
    """
    Schrijft per-sell-trade de gerealiseerde P&L terug naar de trades-tabel op
    ÉÉN consistente basis (de snapshot/openingsbalans).

    Eerst worden ALLE sell-P&L's gewist en daarna alleen de meegegeven records
    teruggeschreven. Verkopen die NIET in de records zitten (typisch: verkopen van
    vóór de snapshot, zonder betrouwbare kostbasis) houden dus geen oude/vervuilde
    'fabriek@0 = volledige omzet als winst'-waarde meer. Dit voorkomt de gemengde
    basis waardoor de P&L eerder niet klopte.
    """
    with get_db() as conn:
        conn.execute("UPDATE trades SET realized_pnl = NULL WHERE side = 'sell'")
        conn.executemany(
            "UPDATE trades SET realized_pnl = ? WHERE id = ?",
            [(pnl, trade_id) for trade_id, pnl in sell_pnl_records],
        )
        conn.commit()


def save_inventory_count(counts: list, counted_at: str | None = None) -> int:
    """
    Slaat een werkelijke voorraadtelling op (per item) voor reconciliatie van de
    buy-lot inkoopvoorraad. counts: lijst van {item_code, actual_qty}.
    Vervangt de vorige telling volledig (DELETE + INSERT).
    """
    counted_at = counted_at or datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("DELETE FROM inventory_count")
        conn.executemany(
            "INSERT INTO inventory_count (item_code, actual_qty, counted_at) VALUES (?, ?, ?)",
            [(c["item_code"], c["actual_qty"], counted_at) for c in counts],
        )
        conn.commit()
    return len(counts)


def load_inventory_counts() -> dict:
    """Geeft {item_code: (counted_at, actual_qty)} van de laatste telling."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT item_code, actual_qty, counted_at FROM inventory_count")
        return {r["item_code"]: (r["counted_at"], r["actual_qty"]) for r in cur.fetchall()}


def save_gear_count(counts: list, counted_at: str | None = None) -> int:
    """
    Werkelijke gear-telling per (code, stats_id) om de bezit-boom te corrigeren.
    counts: lijst van {code, stats_id, actual_qty}. Vervangt de vorige telling.
    """
    counted_at = counted_at or datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute("DELETE FROM gear_count")
        conn.executemany(
            "INSERT OR REPLACE INTO gear_count (code, stats, actual_qty, counted_at) VALUES (?, ?, ?, ?)",
            [(c["code"], c.get("stats_id", ""), c["actual_qty"], counted_at) for c in counts],
        )
        conn.commit()
    return len(counts)


def load_gear_counts() -> dict:
    """Geeft {(code, stats_id): actual_qty} van de laatste gear-telling."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT code, stats, actual_qty FROM gear_count")
        return {(r["code"], r["stats"]): r["actual_qty"] for r in cur.fetchall()}


def purge_pre_snapshot(cutoff_ts: str | None = None) -> dict:
    """
    Verwijdert ALLE transactie-data van vóór de snapshot. De snapshot is 'dag nul':
    voorraad en P&L worden uitsluitend vanaf dat moment berekend. Dit houdt de hele
    database (en daarmee elke berekening/weergave) schoon en eenduidig.

    Raakt: trades, equipment_trades, craft_events, pnl_history. Geeft het aantal
    verwijderde rijen per tabel terug. Zonder snapshot gebeurt er niets.
    """
    if cutoff_ts is None:
        cutoff_ts = load_snapshot_timestamp()
    if not cutoff_ts:
        return {}
    cutoff_date = cutoff_ts[:10]   # YYYY-MM-DD voor pnl_history.date
    counts = {}
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM trades WHERE timestamp < ?", (cutoff_ts,))
        counts["trades"] = cur.rowcount
        cur.execute("DELETE FROM equipment_trades WHERE timestamp < ?", (cutoff_ts,))
        counts["equipment_trades"] = cur.rowcount
        cur.execute("DELETE FROM craft_events WHERE crafted_at < ?", (cutoff_ts,))
        counts["craft_events"] = cur.rowcount
        cur.execute("DELETE FROM pnl_history WHERE date < ?", (cutoff_date,))
        counts["pnl_history"] = cur.rowcount
        conn.commit()
    return counts


def save_positions(positions: dict):
    """Vervangt alle posities volledig — verwijdert stale items die niet meer in de rebuild zitten."""
    now = datetime.now(timezone.utc).isoformat()
    rows = [(code, pos["qty"], pos["avg_cost"], pos["realized_pnl"], now)
            for code, pos in positions.items()]
    with get_db() as conn:
        conn.execute("DELETE FROM positions")
        if rows:
            conn.executemany("""
                INSERT INTO positions (item_code, qty, avg_cost, realized_pnl, last_updated)
                VALUES (?, ?, ?, ?, ?)
            """, rows)
        conn.commit()


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..", "sample_data")
    folder = os.path.abspath(folder)

    print("Database controleren...")
    init_db()

    print(f"\nJSON-bestanden inlezen uit: {folder}")
    items = load_items_from_folder(folder)
    if not items:
        return

    commodity_trades, craft_events, equipment_trades = parse_transactions(items)
    print(f"\n{len(items)} transacties ingelezen, waarvan {len(commodity_trades)} commodity-trades, "
          f"{len(craft_events)} craft-events, {len(equipment_trades)} equipment-trades.")

    save_trades(commodity_trades)
    save_equipment_trades(equipment_trades)
    print(f"{len(commodity_trades)} trades opgeslagen in de database.")

    # Posities herberekenen vanuit openingsbalans + trades (chronologisch)
    snapshot = load_snapshot_items()
    sorted_trades = sorted(commodity_trades, key=lambda x: x["timestamp"])
    positions, sell_pnl = rebuild_positions(snapshot, sorted_trades)
    save_trade_pnl(sell_pnl)
    save_positions(positions)
    save_pnl_history(positions)
    save_craft_events(craft_events, positions)

    # Overzicht tonen
    print("\n=== POSITIES & WINST ===")
    print(f"{'item':<10} {'voorraad':>9} {'gem.kostprijs':>14} {'realized P&L':>14}")
    total_realized = 0.0
    for code, pos in positions.items():
        total_realized += pos["realized_pnl"]
        print(f"{code:<10} {pos['qty']:>9.0f} {pos['avg_cost']:>14.4f} {pos['realized_pnl']:>14.2f}")
    print("-" * 50)
    print(f"{'TOTAAL realized winst:':<35} {total_realized:>14.2f}")


if __name__ == "__main__":
    main()
