import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import datetime, timezone
from services.warera_client import trpc_post
from db.database import get_db


def fetch_and_save_market_prices() -> dict:
    """
    Haalt actuele marktprijzen op via itemTrading.getPrices (public endpoint)
    en slaat ze op in de market_prices tabel.
    Geeft een dict {item_code: price} terug.
    """
    prices = trpc_post("itemTrading.getPrices", {})
    fetched_at = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO market_prices (item_code, price, fetched_at) VALUES (?, ?, ?)",
            [(code, float(price), fetched_at) for code, price in prices.items()],
        )
        conn.commit()

    return {code: float(price) for code, price in prices.items()}


def get_cached_prices() -> dict:
    """Geeft de meest recent gecachede marktprijzen terug als {item_code: price}."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT item_code, price FROM market_prices")
        return {row["item_code"]: row["price"] for row in cur.fetchall()}
