import sys
import os
import json
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.warera_client import trpc_post
from config import WARERA_USER_ID, WARERA_FEE_RATE

TRANSACTION_PROCEDURE = "transaction.getPaginatedTransactions"


def parse_transactions(items: list, our_id: str = WARERA_USER_ID) -> tuple[list, list, list]:
    """
    Verwerkt ruwe API-transacties naar drie lijsten:
      - commodity_trades: buy/sell/production/craft_consume voor de positieberekening
      - craft_events:     gecraftte items met hun ingredient-kosten
      - equipment_trades: kopen/verkopen van equipment via itemMarket

    Verwerkte transactie-types:
      trading      → commodity buy/sell (markthandel in grondstoffen)
      craftItem    → ingredient verbruikt (craft_consume) + craft_event
      dismantleItem→ scraps ontvangen (production)
      openCase     → case verbruikt (craft_consume)
      itemMarket   → equipment verkoop/aankoop (equipment_trades)
      wage/donation/articleTip → geld-transacties, worden genegeerd
    """
    commodity_trades = []
    craft_events_map = {}   # item_id -> craft_event dict
    equipment_trades = []

    for tx in items:
        tx_type = tx.get("transactionType")
        ts = tx["createdAt"]
        tx_id = tx["_id"]

        # --- COMMODITY MARKTHANDEL ---
        if tx_type == "trading":
            qty = tx["quantity"]
            money = tx["money"]
            if qty == 0:
                print(f"[WAARSCHUWING] Trade {tx_id} overgeslagen: qty=0")
                continue
            side = "sell" if tx["sellerId"] == our_id else "buy"
            fee = money * WARERA_FEE_RATE if side == "sell" else 0.0
            commodity_trades.append({
                "id": tx_id,
                "timestamp": ts,
                "side": side,
                "item_code": tx["itemCode"],
                "qty": qty,
                "price_per_unit": money / qty,
                "total": money,
                "fee": fee,
                "raw_json": json.dumps(tx, ensure_ascii=False),
            })

        # --- CRAFTING: ingredient verbruikt ---
        elif tx_type == "craftItem":
            item = tx.get("item", {})
            item_id = item.get("_id", tx_id)
            ingredient_code = tx["itemCode"]
            ingredient_qty = float(tx["quantity"])

            # Ingredient daalt in commodity-voorraad
            commodity_trades.append({
                "id": tx_id,
                "timestamp": ts,
                "side": "craft_consume",
                "item_code": ingredient_code,
                "qty": ingredient_qty,
                "price_per_unit": 0.0,
                "total": 0.0,
                "fee": 0.0,
                "raw_json": json.dumps(tx, ensure_ascii=False),
            })

            # Groepeer per gecraftete item voor kostprijsberekening
            if item_id not in craft_events_map:
                craft_events_map[item_id] = {
                    "item_id": item_id,
                    "item_code": item.get("code", "unknown"),
                    "crafted_at": ts,
                    "ingredient_cost": 0.0,
                    "ingredients": [],
                    "stats": json.dumps(item.get("skills", {}) or {}, sort_keys=True),
                }
            craft_events_map[item_id]["ingredients"].append({
                "item_code": ingredient_code,
                "qty": ingredient_qty,
            })

        # --- DISMANTELEN: scraps ontvangen + equipment verlaat voorraad ---
        elif tx_type == "dismantleItem":
            commodity_trades.append({
                "id": tx_id,
                "timestamp": ts,
                "side": "production",
                "item_code": tx["itemCode"],   # bv. "scraps"
                "qty": float(tx["quantity"]),
                "price_per_unit": 0.0,
                "total": 0.0,
                "fee": 0.0,
                "raw_json": json.dumps(tx, ensure_ascii=False),
            })
            # Het gedismantlede equipment verlaat de equipment-voorraad. Dit consumeert
            # een craft/koop-lot in de equipment-P&L (de scraps-opbrengst zit al in de
            # commodity-kant hierboven). Eigen id-prefix om botsing met de scraps-trade
            # te vermijden.
            dis_item = tx.get("item", {})
            if dis_item.get("code"):
                equipment_trades.append({
                    "id": f"dis_{tx_id}",
                    "timestamp": ts,
                    "side": "dismantle",
                    "item_code": dis_item.get("code"),
                    "item_id": dis_item.get("_id"),
                    "qty": 1.0,
                    "total": 0.0,
                    "stats": json.dumps(dis_item.get("skills", {}) or {}, sort_keys=True),
                    "state": dis_item.get("state"),
                    "max_state": dis_item.get("maxState"),
                    "raw_json": json.dumps(tx, ensure_ascii=False),
                })

        # --- CASE OPENEN: case verbruikt ---
        elif tx_type == "openCase":
            commodity_trades.append({
                "id": tx_id,
                "timestamp": ts,
                "side": "craft_consume",
                "item_code": tx["itemCode"],   # bv. "case1"
                "qty": float(tx["quantity"]),
                "price_per_unit": 0.0,
                "total": 0.0,
                "fee": 0.0,
                "raw_json": json.dumps(tx, ensure_ascii=False),
            })

        # --- EQUIPMENT MARKT: kopen/verkopen van uitrusting ---
        elif tx_type == "itemMarket":
            item = tx.get("item", {})
            side = "sell" if tx.get("sellerId") == our_id else "buy"
            equipment_trades.append({
                "id": tx_id,
                "timestamp": ts,
                "side": side,
                "item_code": tx["itemCode"],
                "item_id": item.get("_id"),
                "qty": float(tx["quantity"]),
                "total": float(tx["money"]),
                "stats": json.dumps(item.get("skills", {}) or {}, sort_keys=True),
                "state": item.get("state"),
                "max_state": item.get("maxState"),
                "raw_json": json.dumps(tx, ensure_ascii=False),
            })

    return commodity_trades, list(craft_events_map.values()), equipment_trades


def fetch_transactions_page(cursor: str = None, limit: int = 100,
                            transaction_type: str = None) -> dict:
    input_data = {"userId": WARERA_USER_ID, "limit": limit}
    if cursor:
        input_data["cursor"] = cursor
    if transaction_type:
        input_data["transactionType"] = transaction_type
    return trpc_post(TRANSACTION_PROCEDURE, input_data)


def fetch_all_transactions(since_ts: str | None = None) -> list:
    """
    Haalt transacties op via cursor-paginatie (alle types). Geeft de ruwe API-items.

    De API pagineert NIEUWSTE-EERST. Met `since_ts` (bv. de snapshot-timestamp)
    stoppen we zodra een pagina volledig vóór die grens ligt — alle latere pagina's
    zijn immers nog ouder. Dat maakt de sync veel sneller wanneer de snapshot het
    'dag nul'-punt is (we hoeven de historie van vóór de snapshot niet op te halen).
    """
    all_items = []
    cursor = None

    while True:
        page = fetch_transactions_page(cursor=cursor)
        items = page.get("items", [])
        all_items.extend(items)
        cursor = page.get("nextCursor")
        if not cursor:
            break
        # Vroeg stoppen: oudste item van deze pagina (nieuwste-eerst → laatste) ligt
        # vóór de snapshot? Dan bevatten volgende pagina's alleen nog oudere data.
        if since_ts and items and items[-1].get("createdAt", "") < since_ts:
            break

    return all_items


def fetch_all_trades(transaction_type: str = "trading") -> list:
    """
    Backward-compatible wrapper: haalt alleen commodity trading-transacties op.
    Geeft commodity_trades terug (eerste element van parse_transactions).
    """
    all_items = []
    cursor = None

    while True:
        page = fetch_transactions_page(cursor=cursor, transaction_type=transaction_type)
        items = page.get("items", [])
        all_items.extend(items)
        cursor = page.get("nextCursor")
        if not cursor:
            break

    commodity_trades, _, _ = parse_transactions(all_items)
    print(f"{len(all_items)} transacties opgehaald, waarvan {len(commodity_trades)} trading-trades.")
    return commodity_trades
