import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.warera_client import trpc_post
from config import WARERA_USER_ID


def fetch_tradeable_item_codes() -> list[str]:
    """Haalt alle verhandelbare item codes op via itemTrading.getPrices (public)."""
    prices = trpc_post("itemTrading.getPrices", {})
    return sorted(prices.keys())


def fetch_my_open_orders() -> list[dict]:
    """
    Haalt alle open marktorders op voor alle verhandelbare items.
    Filtert op WARERA_USER_ID zodat alleen de eigen orders overblijven.

    tradingOrder.getTopOrders ondersteunt geen echte tRPC-batch (retourneert altijd
    1 resultaat), dus we roepen het per item aan.
    Limiet = 100 per item (API maximum). Orders buiten de top 100 worden niet teruggegeven.
    """
    item_codes = fetch_tradeable_item_codes()

    my_orders = []
    for code in item_codes:
        try:
            data = trpc_post("tradingOrder.getTopOrders", {"itemCode": code, "limit": 100})
        except Exception:
            continue
        all_orders = data.get("buyOrders", []) + data.get("sellOrders", [])
        for order in all_orders:
            if order.get("user") == WARERA_USER_ID:
                my_orders.append({
                    "id": order["_id"],
                    "item_code": order["itemCode"],
                    "side": order["type"],
                    "qty": float(order["quantity"]),
                    "price": float(order["price"]),
                    "placed_at": order["offerAt"],
                })

    return my_orders
