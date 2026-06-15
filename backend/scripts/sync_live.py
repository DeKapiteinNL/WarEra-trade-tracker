r"""
Haalt je trades LIVE op uit de WarEra API, zet ze in de database
en herberekent posities + winst.

Gebruik (vanuit C:\warera-trade-tracker):
    python backend/scripts/sync_live.py

Vereist een geldige WARERA_API_KEY in je .env bestand.
"""
import sys
import os
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import WARERA_API_KEY
from db.database import init_db
from services.trade_service import fetch_all_trades
from services.pnl import rebuild_positions

# Hergebruik de opslag-functies uit het import-script
from scripts.import_json import save_trades, load_snapshot_items, save_positions, save_pnl_history


def main():
    if not WARERA_API_KEY:
        print("FOUT: geen WARERA_API_KEY gevonden. Vul je .env bestand in.")
        return

    print("Database controleren...")
    init_db()

    print("Trades live ophalen uit de WarEra API...")
    trades = fetch_all_trades(transaction_type="trading")
    if not trades:
        print("Geen trades opgehaald.")
        return

    save_trades(trades)
    print(f"{len(trades)} trades opgeslagen in de database.")

    snapshot = load_snapshot_items()
    sorted_trades = sorted(trades, key=lambda x: x["timestamp"])
    positions = rebuild_positions(snapshot, sorted_trades)
    save_positions(positions)
    save_pnl_history(positions)

    print("\n=== POSITIES & WINST ===")
    print(f"{'item':<10} {'voorraad':>9} {'gem.kostprijs':>14} {'realized P&L':>14}")
    total = 0.0
    for code, pos in positions.items():
        total += pos["realized_pnl"]
        print(f"{code:<10} {pos['qty']:>9.0f} {pos['avg_cost']:>14.4f} {pos['realized_pnl']:>14.2f}")
    print("-" * 50)
    print(f"{'TOTAAL realized winst:':<35} {total:>14.2f}")


if __name__ == "__main__":
    main()