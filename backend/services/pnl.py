"""
Winstberekening via gewogen gemiddelde aankoopprijs (moving average).

Formules:
  Buy:  newAvg = (qty * avg + buyQty * buyPrice) / (qty + buyQty)
        qty    += buyQty

  Sell: realizedPnL += sellQty * (sellPrice - avg)
        qty         -= sellQty
        avg blijft gelijk
"""
import sys
from collections import deque, defaultdict

from services.production_service import PRODUCTION_RECIPES


_FIFO_OUTFLOW_SIDES = ("craft_consume", "production_consume",
                       "battle_consume", "upgrade_consume")


def compute_fifo_trading(trades: list, snapshot_items: list | None = None,
                         period_start: str | None = None,
                         reconciliations: dict | None = None) -> dict:
    """
    FIFO-matching van markt-buys tegen markt-sells per item — geeft de pure
    "wat heb ik geflipt"-winst (los van fabrieksgoederen).

    Een verkoop boven de beschikbare gekochte lots = fabrieksverkoop en telt NIET
    als trading-winst (wordt geboekt als factory_sold_qty).

    LOT-AFBOEKING DOOR VERBRUIK: niet-markt-uitstroom (craft_consume,
    production_consume, battle_consume, upgrade_consume) boekt óók de oudste lots
    af — zonder als trading-winst te tellen. Anders zouden snapshot-/koop-lots
    blijven hangen en ten onrechte tegen een latere verkoop matchen (waardoor de
    "geflipt"-winst vertekent zodra er én een openingsbalans én crafting/verbruik
    is). Fabrieksoutput (`production`/`craft_output`) wordt NIET als koop-lot
    toegevoegd — verkoop daarvan hoort fabrieksverkoop te zijn, geen flip.

    snapshot_items: openingsbalans-lots {item_code, qty, open_avg_cost}, geseed als
            oudste FIFO-lots. Tellen NIET mee in bought_qty.

    period_start: ISO-timestamp. Indien gezet tellen alleen trades met
            timestamp >= period_start mee in de aggregaten (bought/sold/winst),
            terwijl ALLE trades wél de lot-staat opbouwen — zo krijgt een verkoop
            binnen de periode de juiste kostbasis uit buys van vóór de periode.
            None = all-time.

    trades: dicts met {side, item_code, qty, price_per_unit, timestamp},
            GESORTEERD op timestamp (oudste eerst).

    Geeft per item_code een dict:
      {bought_qty, buy_avg, sold_qty, sell_avg, matched_qty, trading_pnl,
       factory_sold_qty, factory_revenue, held_qty, held_avg_cost, held_value}

    - factory_revenue: bruto opbrengst van niet-gematchte verkopen (= verkoop van
      fabrieks-/basisgoederen waar geen koop-lot tegenover staat) in de periode.
    - held_qty/held_avg_cost/held_value: de HUIDIGE inkoopvoorraad = ingekochte
      goederen die nog niet verkocht/verbruikt zijn (resterende buy-lots na ALLE
      trades — dus 'nu', los van de periode).

    reconciliations: {item_code: (counted_at, actual_qty)} — werkelijke voorraad-
            telling. Op het telmoment worden de buy-lots van een item teruggebracht
            tot `actual_qty` door het overschot van de OUDSTE lots af te boeken (die
            zijn het waarschijnlijkst al door fabrieken verbruikt; de API levert die
            historische consumptie niet). Lost de 'fantoom-inkoopvoorraad' op.
    """
    lots: dict[str, deque] = defaultdict(deque)   # item -> deque van [qty, price]
    agg: dict[str, dict] = defaultdict(lambda: {
        "bought_qty": 0.0, "bought_cost": 0.0,
        "sold_qty": 0.0, "sold_revenue": 0.0,
        "matched_qty": 0.0, "matched_buy_cost": 0.0, "matched_sell_rev": 0.0,
        "trading_pnl": 0.0,
        "factory_sold_qty": 0.0, "factory_revenue": 0.0,
    })

    def _consume(dq: deque, want: float) -> None:
        """Boek `want` eenheden af van de oudste lots (FIFO), zonder P&L."""
        remaining = want
        while remaining > 1e-9 and dq:
            lot = dq[0]
            take = min(remaining, lot[0])
            lot[0] -= take
            remaining -= take
            if lot[0] <= 1e-9:
                dq.popleft()

    # Reconciliatie-events (telling) chronologisch; index om ze on-the-fly toe te passen.
    recon_events = sorted(
        ((counted_at, code, actual_qty)
         for code, (counted_at, actual_qty) in (reconciliations or {}).items()),
        key=lambda e: e[0],
    )
    _ri = 0

    def _apply_reconciliation(code: str, actual_qty: float) -> None:
        """Breng de buy-lots van `code` terug tot de getelde werkelijke voorraad."""
        held = sum(lot[0] for lot in lots[code])
        excess = held - actual_qty
        if excess > 1e-9:
            _consume(lots[code], excess)

    # Seed openingsbalans als oudste FIFO-lots (kostbasis = open_avg_cost)
    if snapshot_items:
        for item in snapshot_items:
            qty = item["qty"]
            if qty and qty > 0:
                lots[item["item_code"]].append([qty, item["open_avg_cost"]])

    for t in trades:
        # Pas tellingen toe die chronologisch vóór deze trade vallen
        while _ri < len(recon_events) and recon_events[_ri][0] <= t.get("timestamp", ""):
            _apply_reconciliation(recon_events[_ri][1], recon_events[_ri][2])
            _ri += 1

        code = t["item_code"]
        qty = t["qty"]
        price = t.get("price_per_unit", 0.0)
        side = t["side"]
        in_period = period_start is None or t.get("timestamp", "") >= period_start

        if side == "buy":
            if qty <= 0:
                continue
            lots[code].append([qty, price])
            if in_period:
                a = agg[code]
                a["bought_qty"] += qty
                a["bought_cost"] += qty * price

        elif side == "sell":
            if qty <= 0:
                continue
            a = agg[code] if in_period else None
            if a is not None:
                a["sold_qty"] += qty
                a["sold_revenue"] += qty * price

            remaining = qty
            dq = lots[code]
            while remaining > 1e-9 and dq:
                lot = dq[0]
                take = min(remaining, lot[0])
                if a is not None:
                    a["matched_qty"] += take
                    a["matched_buy_cost"] += take * lot[1]
                    a["matched_sell_rev"] += take * price
                    a["trading_pnl"] += take * (price - lot[1])
                lot[0] -= take
                remaining -= take
                if lot[0] <= 1e-9:
                    dq.popleft()
            if remaining > 1e-9 and a is not None:
                # geen koop-lot meer beschikbaar -> fabrieks-/basisverkoop (bruto)
                a["factory_sold_qty"] += remaining
                a["factory_revenue"] += remaining * price

        elif side in _FIFO_OUTFLOW_SIDES:
            # Verbruik: boekt lots af (de voorraad verdwijnt fysiek), geen winst.
            if qty > 0:
                _consume(lots[code], qty)
        # 'production' / 'craft_output' (fabrieksoutput): geen koop-lot — overslaan.

    # Tellingen die ná alle trades vallen (telmoment in de toekomst t.o.v. data)
    while _ri < len(recon_events):
        _apply_reconciliation(recon_events[_ri][1], recon_events[_ri][2])
        _ri += 1

    result = {}
    for code in set(agg.keys()) | set(lots.keys()):
        a = agg[code]
        held_qty = sum(lot[0] for lot in lots[code])
        held_value = sum(lot[0] * lot[1] for lot in lots[code])
        result[code] = {
            "bought_qty": a["bought_qty"],
            "buy_avg": (a["bought_cost"] / a["bought_qty"]) if a["bought_qty"] > 0 else None,
            "sold_qty": a["sold_qty"],
            "sell_avg": (a["sold_revenue"] / a["sold_qty"]) if a["sold_qty"] > 0 else None,
            "matched_qty": a["matched_qty"],
            "matched_buy_avg": (a["matched_buy_cost"] / a["matched_qty"]) if a["matched_qty"] > 0 else None,
            "matched_sell_avg": (a["matched_sell_rev"] / a["matched_qty"]) if a["matched_qty"] > 0 else None,
            "trading_pnl": a["trading_pnl"],
            "factory_sold_qty": a["factory_sold_qty"],
            "factory_revenue": a["factory_revenue"],
            "held_qty": held_qty,
            "held_avg_cost": (held_value / held_qty) if held_qty > 1e-9 else None,
            "held_value": held_value,
        }
    return result


def apply_buy(qty: float, avg: float, buy_qty: float, buy_price: float) -> tuple:
    """
    Verwerkt een buy-trade.
    Geeft (nieuwe_qty, nieuwe_avg) terug.
    """
    if buy_qty <= 0:
        # Niets te kopen; laat positie ongewijzigd.
        return qty, avg

    new_qty = qty + buy_qty
    if new_qty == 0:
        # Positie valt terug naar nul (bv. na eerdere negatieve voorraad).
        return 0.0, 0.0

    # Guard tegen negatieve voorraad (ontbrekende openingsbalans/fabrieksproductie):
    # het gewogen gemiddelde met een negatieve qty geeft een onzinnige/negatieve
    # avg_cost. Bij een short/lege beginpositie nemen we daarom puur de aankoopprijs
    # als kostbasis i.p.v. te middelen met een betekenisloze negatieve kost.
    if qty <= 0:
        return new_qty, buy_price

    new_avg = (qty * avg + buy_qty * buy_price) / new_qty
    return new_qty, new_avg


def apply_sell(qty: float, avg: float, sell_qty: float, sell_price: float, fee: float = 0.0) -> tuple:
    """
    Verwerkt een sell-trade.
    Geeft (nieuwe_qty, realized_pnl_deze_trade) terug.
    avg blijft ongewijzigd. fee wordt afgetrokken van de gerealiseerde winst.

    Let op: verkopen meer dan je in voorraad hebt is toegestaan (voorraad wordt
    dan negatief). Dat gebeurt als je goederen verkoopt die uit je fabrieken komen
    in plaats van van de markt gekocht. Een negatieve voorraad is dus een signaal
    dat je openingsbalans of fabrieksproductie nog niet is meegenomen.
    """
    if sell_qty <= 0:
        raise ValueError("sell_qty moet groter zijn dan 0")

    new_qty = qty - sell_qty
    if new_qty < 0:
        print(f"[WAARSCHUWING] Negatieve voorraad na verkoop: {new_qty:.0f} (verkoop {sell_qty:.0f}, had {qty:.0f}). "
              "Mogelijk ontbrekende openingsbalans of fabrieksproductie.", file=sys.stderr)
    realized_pnl = sell_qty * (sell_price - avg) - fee
    return new_qty, realized_pnl


def calc_unrealized_pnl(qty: float, avg: float, best_bid: float) -> float:
    """
    Berekent de unrealized P&L op basis van de huidige best bid
    (hoogste buy order in het order book = "sell-nu"-prijs).
    """
    return qty * (best_bid - avg)


def rebuild_positions(snapshot_items: list, trades: list) -> tuple[dict, list]:
    """
    Herbouwt alle posities vanuit de openingsbalans + gesorteerde trades.

    snapshot_items: lijst van dicts met {item_code, qty, open_avg_cost}
    trades:         lijst van dicts met {id, side, item_code, qty, price_per_unit},
                    GESORTEERD op timestamp (oudste eerst)

    Geeft terug: (positions, sell_pnl_records)
      - positions:        { item_code: {qty, avg_cost, realized_pnl} }
      - sell_pnl_records: [(trade_id, realized_pnl), ...] voor elke sell-trade
    """
    positions = {}
    sell_pnl_records = []

    # Seed met de openingsbalans
    for item in snapshot_items:
        positions[item["item_code"]] = {
            "qty": item["qty"],
            "avg_cost": item["open_avg_cost"],
            "realized_pnl": 0.0,
        }

    # Verwerk trades chronologisch
    for trade in trades:
        code = trade["item_code"]
        if code not in positions:
            positions[code] = {"qty": 0.0, "avg_cost": 0.0, "realized_pnl": 0.0}

        pos = positions[code]

        if trade["side"] == "buy":
            new_qty, new_avg = apply_buy(
                pos["qty"], pos["avg_cost"],
                trade["qty"], trade["price_per_unit"]
            )
            pos["qty"] = new_qty
            pos["avg_cost"] = new_avg

        elif trade["side"] == "sell":
            new_qty, pnl = apply_sell(
                pos["qty"], pos["avg_cost"],
                trade["qty"], trade["price_per_unit"],
                trade.get("fee", 0.0)
            )
            pos["qty"] = new_qty
            pos["realized_pnl"] += pnl
            sell_pnl_records.append((trade["id"], pnl))

        elif trade["side"] == "production":
            # Fabrieksproductie output: geboekt tegen de productiekostprijs
            # (verbruikte input × avg_cost van die input). Voor grondstoffen
            # zonder commodity-input (iron, fish, lead, ...) is de kostprijs 0 —
            # arbeid/PP wordt niet als commodity-kost bijgehouden. Via apply_buy
            # zodat avg_cost correct meegemiddeld wordt i.p.v. verwaterd.
            cost_per_unit = 0.0
            recipe = PRODUCTION_RECIPES.get(code)
            if recipe and recipe.get("input_code"):
                input_pos = positions.get(recipe["input_code"])
                if input_pos:
                    cost_per_unit = recipe["input_qty"] * input_pos["avg_cost"]
            new_qty, new_avg = apply_buy(
                pos["qty"], pos["avg_cost"], trade["qty"], cost_per_unit
            )
            pos["qty"] = new_qty
            pos["avg_cost"] = new_avg

        elif trade["side"] in ("craft_consume", "production_consume",
                               "battle_consume", "upgrade_consume"):
            # Verbruik zonder P&L: crafting, fabrieksproductie, gevecht, upgrades.
            pos["qty"] -= trade["qty"]

        elif trade["side"] == "craft_output":
            new_qty, new_avg = apply_buy(
                pos["qty"], pos["avg_cost"],
                trade["qty"], trade["price_per_unit"]
            )
            pos["qty"] = new_qty
            pos["avg_cost"] = new_avg

    return positions, sell_pnl_records
