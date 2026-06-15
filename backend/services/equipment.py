"""
Equipment & crafting: rarity-afleiding, recepten en de P&L-engine.

P&L-model (zie PROJECT_MEMORY §18): verkochte gear is NIET via item_id aan zijn
acquisitie te koppelen (het id verandert bij verkoop en veel verkopen komen van
vóór de transactiehistorie). We matchen daarom op een genormaliseerde
(code + stats)-sleutel. Per sleutel houden we craft- en koop-lots chronologisch
bij (FIFO). Een verkoop trekt het oudste lot af → gerealiseerde winst, getagd als
'craft' of 'flip' (gekocht). Verkopen zonder lot = 'extern' (geen kostbasis bekend).
Dismantles consumeren een lot zonder equipment-P&L (de scraps-opbrengst zit al in
de commodity-kant).
"""
import re
import json
from collections import deque, defaultdict

# Rarity-tier (1..6) -> naam
RARITY_NAMES = {1: "common", 2: "uncommon", 3: "rare", 4: "epic", 5: "legendary", 6: "mythic"}
RARITY_BY_NAME = {v: k for k, v in RARITY_NAMES.items()}

# Armor: code = type + rarity-cijfer (bv. "boots4"). Weapons: vaste code per rarity.
ARMOR_TYPES = {"helmet", "chest", "pants", "boots", "gloves"}
WEAPON_RARITY = {"knife": 1, "gun": 2, "rifle": 3, "sniper": 4, "tank": 5, "jet": 6}

# Craft-recepten per rarity. `steel` geldt bij een RANDOM craft; een GERICHTE craft
# (je kiest het type) kost het DUBBELE staal. Scraps zijn in beide gevallen gelijk.
GEAR_RECIPES = {
    "common":    {"scraps": 6,    "steel": 1},
    "uncommon":  {"scraps": 18,   "steel": 2},
    "rare":      {"scraps": 54,   "steel": 4},
    "epic":      {"scraps": 162,  "steel": 8},
    "legendary": {"scraps": 486,  "steel": 16},
    "mythic":    {"scraps": 1460, "steel": 32},
}

_ARMOR_RE = re.compile(r"^([a-zA-Z]+?)(\d+)$")


def parse_equipment_code(code: str) -> tuple[str, int | None]:
    """Geeft (type, rarity_tier) terug. rarity=None als onbekend."""
    if not code:
        return (code, None)
    if code in WEAPON_RARITY:
        return (code, WEAPON_RARITY[code])
    m = _ARMOR_RE.match(code)
    if m and m.group(1) in ARMOR_TYPES:
        return (m.group(1), int(m.group(2)))
    return (code, None)


def rarity_name(code: str) -> str | None:
    _, tier = parse_equipment_code(code)
    return RARITY_NAMES.get(tier) if tier else None


def stats_key(stats_json: str | None) -> tuple:
    """
    Normaliseert opgeslagen stats-JSON naar een canonieke, vergelijkbare sleutel.
    Rondt waarden op 3 decimalen zodat 5 en 5.0 gelijk matchen.
    """
    if not stats_json:
        return ()
    try:
        d = json.loads(stats_json)
    except (ValueError, TypeError):
        return ()
    if not isinstance(d, dict):
        return ()
    return tuple(sorted((k, round(float(v), 3)) for k, v in d.items()))


def stats_label(stats_json: str | None) -> str:
    """
    Leesbare stat-weergave met %-teken (gebruikerskeuze), bv. 'criticalDamages 81%'
    of 'attack 126% · criticalChance 18%'.
    """
    k = stats_key(stats_json)
    if not k:
        return "—"
    return " · ".join(f"{name} {int(v) if float(v).is_integer() else v}%" for name, v in k)


def recipe_cost(rarity: str, prices: dict, targeted: bool = False) -> float | None:
    """
    Theoretische craft-kostprijs van een rarity op basis van marktprijzen:
    scraps × scraps-prijs + steel × steel-prijs. `targeted` = je kiest het type
    (dubbel staal). Geeft None als er geen marktprijzen zijn.
    """
    rec = GEAR_RECIPES.get(rarity)
    if not rec:
        return None
    scraps_p = prices.get("scraps")
    steel_p = prices.get("steel")
    if scraps_p is None and steel_p is None:
        return None
    steel = rec["steel"] * (2 if targeted else 1)
    return rec["scraps"] * (scraps_p or 0.0) + steel * (steel_p or 0.0)


# Scraps-recovery bij dismantle schaalt lineair met de durability (state):
#   teruggekregen = recept_scraps × (BASE + (1-BASE) × state/maxState)
# Empirisch geijkt op de eigen historie (exact): state 0 → 1/3, state 100 → 100%.
# Een gebroken item (state 0) levert dus maar een derde van zijn scraps op; de rest
# is verlies. "Breken" gebeurt in gevechten en is alleen zichtbaar als een dismantle
# bij lage state (er is geen aparte break/destroy-transactietype).
SCRAP_RECOVERY_BASE = 1.0 / 3.0


def expected_scraps_recovery(rarity: str, state, max_state) -> float | None:
    """Theoretisch teruggekregen scraps bij dismantle van 1 item van deze rarity."""
    rec = GEAR_RECIPES.get(rarity)
    if not rec:
        return None
    ms = max_state if max_state else 100
    frac = state / ms if (state is not None and ms) else 1.0
    frac = max(0.0, min(1.0, frac))
    return rec["scraps"] * (SCRAP_RECOVERY_BASE + (1.0 - SCRAP_RECOVERY_BASE) * frac)


def compute_dismantle_overview(dismantles: list, scraps_price: float | None) -> dict:
    """
    dismantles: dicts {code, state, max_state, scraps_recovered}.
    Bouwt per rarity (+ totalen) een breken-/dismantle-overzicht. Het verlies = de
    scraps die je extra had gehad bij volle durability (state=max) minus wat je kreeg.
      verlies_scraps = recept_scraps × n − scraps_terug
    Een item telt als 'gebroken' wanneer state == 0 (in gevecht stuk gegaan).
    """
    from collections import defaultdict

    def blank():
        return {"n": 0, "broken": 0, "state_sum": 0.0, "state_cnt": 0,
                "scraps_recovered": 0.0, "scraps_full": 0.0}

    by_rarity: dict[str, dict] = defaultdict(blank)

    for d in dismantles:
        rn = rarity_name(d["code"]) or "onbekend"
        a = by_rarity[rn]
        a["n"] += 1
        st = d.get("state")
        if st is not None:
            a["state_sum"] += st
            a["state_cnt"] += 1
            if st == 0:
                a["broken"] += 1
        a["scraps_recovered"] += d.get("scraps_recovered") or 0.0
        rec = GEAR_RECIPES.get(rn)
        if rec:
            a["scraps_full"] += rec["scraps"]   # max recovery = recept (state=max → 100%)

    rows = []
    tot = blank()
    for rn, a in by_rarity.items():
        for k in tot:
            tot[k] += a[k]
        avg_state = (a["state_sum"] / a["state_cnt"]) if a["state_cnt"] else None
        lost = max(0.0, a["scraps_full"] - a["scraps_recovered"])
        recov_pct = (a["scraps_recovered"] / a["scraps_full"] * 100) if a["scraps_full"] else None
        rows.append({
            "rarity": rn, "tier": RARITY_BY_NAME.get(rn, 0),
            "n": a["n"], "broken": a["broken"], "avg_state": avg_state,
            "scraps_recovered": a["scraps_recovered"], "scraps_full": a["scraps_full"],
            "scraps_lost": lost, "recovery_pct": recov_pct,
            "lost_value": (lost * scraps_price) if scraps_price else None,
        })
    rows.sort(key=lambda r: -r["tier"])

    avg_state_tot = (tot["state_sum"] / tot["state_cnt"]) if tot["state_cnt"] else None
    lost_tot = max(0.0, tot["scraps_full"] - tot["scraps_recovered"])
    totals = {
        "n": tot["n"], "broken": tot["broken"], "avg_state": avg_state_tot,
        "scraps_recovered": tot["scraps_recovered"], "scraps_full": tot["scraps_full"],
        "scraps_lost": lost_tot,
        "recovery_pct": (tot["scraps_recovered"] / tot["scraps_full"] * 100) if tot["scraps_full"] else None,
        "lost_value": (lost_tot * scraps_price) if scraps_price else None,
    }
    return {"rows": rows, "totals": totals}


def compute_equipment_pnl(acquisitions: list, dispositions: list, tax_rate: float,
                          period_start: str | None = None) -> dict:
    """
    acquisitions: dicts {code, stats, timestamp, source('craft'|'buy'), cost}
    dispositions: dicts {code, stats, timestamp, kind('sell'|'dismantle'), gross}
    tax_rate:     equipment market-tax als fractie (bv. 0.01).
    period_start: ISO-timestamp. Indien gezet tellen alleen verkopen met
                  timestamp >= period_start mee in de gerealiseerde winst-
                  aggregaten; de lot-staat (FIFO) wordt wél over de VOLLEDIGE
                  historie opgebouwd zodat de kostbasis klopt. Bezit (held_detail)
                  is altijd 'nu'. None = all-time.

    Geeft terug:
      {
        "by_code": { code: {craft_realized, flip_realized, units_sold_matched,
                            units_sold_external, external_revenue_net,
                            held_craft_qty, held_craft_value,
                            held_buy_qty, held_buy_value} },
        "totals": {...zelfde velden gesommeerd + total_realized...},
      }
    """
    # Bouw per sleutel één chronologische event-stream
    events: dict[tuple, list] = defaultdict(list)
    key_stats: dict[tuple, str] = {}   # sleutel -> representatieve stats-JSON (voor weergave)
    for a in acquisitions:
        key = (a["code"], stats_key(a.get("stats")))
        events[key].append((a["timestamp"], 0, "acq", a))   # 0 = acq sorteert vóór disp bij gelijke ts
        key_stats.setdefault(key, a.get("stats"))
    for d in dispositions:
        key = (d["code"], stats_key(d.get("stats")))
        events[key].append((d["timestamp"], 1, "disp", d))
        key_stats.setdefault(key, d.get("stats"))

    held_detail: list = []   # per (code, stats): resterende lots in bezit

    def blank():
        return {
            "craft_realized": 0.0, "flip_realized": 0.0,
            "units_sold_matched": 0, "units_sold_external": 0,
            "external_revenue_net": 0.0,
            "held_craft_qty": 0, "held_craft_value": 0.0,
            "held_buy_qty": 0, "held_buy_value": 0.0,
        }

    by_code: dict[str, dict] = defaultdict(blank)

    for key, evs in events.items():
        code = key[0]
        evs.sort(key=lambda e: (e[0], e[1]))
        lots: deque = deque()   # FIFO: dicts {source, cost}
        agg = by_code[code]

        for _ts, _order, kind, payload in evs:
            if kind == "acq":
                lots.append({"source": payload["source"], "cost": payload["cost"]})
            else:
                net = payload["gross"] * (1.0 - tax_rate)
                in_period = period_start is None or payload["timestamp"] >= period_start
                if payload["kind"] == "sell":
                    if lots:
                        lot = lots.popleft()
                        pnl = net - lot["cost"]
                        if in_period:
                            if lot["source"] == "craft":
                                agg["craft_realized"] += pnl
                            else:
                                agg["flip_realized"] += pnl
                            agg["units_sold_matched"] += 1
                    elif in_period:
                        # Geen kostbasis bekend (pre-historie / case-drop)
                        agg["units_sold_external"] += 1
                        agg["external_revenue_net"] += net
                else:  # dismantle: consumeert een lot, geen equipment-P&L
                    if lots:
                        lots.popleft()

        # Resterende lots = nog in bezit, gewaardeerd tegen kostprijs
        h_craft_q = h_craft_v = h_buy_q = h_buy_v = 0
        for lot in lots:
            if lot["source"] == "craft":
                agg["held_craft_qty"] += 1
                agg["held_craft_value"] += lot["cost"]
                h_craft_q += 1
                h_craft_v += lot["cost"]
            else:
                agg["held_buy_qty"] += 1
                agg["held_buy_value"] += lot["cost"]
                h_buy_q += 1
                h_buy_v += lot["cost"]
        if lots:
            held_detail.append({
                "code": code,
                "stats": key_stats.get(key),
                "qty": h_craft_q + h_buy_q,
                "value": h_craft_v + h_buy_v,
                "craft_qty": h_craft_q, "buy_qty": h_buy_q,
            })

    totals = blank()
    for agg in by_code.values():
        for k in totals:
            totals[k] += agg[k]
    totals["total_realized"] = totals["craft_realized"] + totals["flip_realized"]

    return {"by_code": dict(by_code), "totals": totals, "held_detail": held_detail}
