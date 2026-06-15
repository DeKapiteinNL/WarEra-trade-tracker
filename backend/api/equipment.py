from fastapi import APIRouter, Query
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone, timedelta
from db.database import get_db
from services.market_service import get_cached_prices
from services.equipment import (
    GEAR_RECIPES, RARITY_BY_NAME, SCRAP_RECOVERY_BASE, compute_equipment_pnl,
    compute_dismantle_overview, parse_equipment_code, rarity_name, recipe_cost,
    stats_label, stats_key,
)
from config import EQUIPMENT_TAX_RATE

router = APIRouter(prefix="/api/equipment", tags=["equipment"])

EPIC_TIER = 4   # epic en hoger


def _stats_id(stats_json: str | None) -> str:
    """Canonieke string van de stats voor opslag/matching van gear-tellingen."""
    return repr(stats_key(stats_json))


def _period_start(days: Optional[int]) -> Optional[str]:
    if days is None:
        return None
    today = datetime.now(timezone.utc).date()
    return (today - timedelta(days=days - 1)).isoformat()


def _load_pnl(period_start: Optional[str] = None):
    """
    Laadt acquisities + disposities en draait de equipment-P&L-engine.
    Craft-kostprijs = THEORETISCHE receptkost (rarity-recept × marktprijs scraps/steel),
    want de echte ingrediëntkosten ontbreken in de data (craft_consume gepurged).
    """
    prices = get_cached_prices()
    cost_cache: dict[str, float] = {}

    def craft_cost(code: str, fallback: float) -> float:
        rn = rarity_name(code)
        if rn is None:
            return fallback or 0.0
        if rn not in cost_cache:
            rc = recipe_cost(rn, prices)
            cost_cache[rn] = rc if rc is not None else (fallback or 0.0)
        return cost_cache[rn]

    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT item_code, stats, crafted_at, ingredient_cost FROM craft_events")
        crafts = cur.fetchall()
        cur.execute("SELECT item_code, side, stats, timestamp, total FROM equipment_trades")
        eq = cur.fetchall()

    acquisitions = [
        {"code": r["item_code"], "stats": r["stats"], "timestamp": r["crafted_at"],
         "source": "craft", "cost": craft_cost(r["item_code"], r["ingredient_cost"])}
        for r in crafts
    ]
    dispositions = []
    for r in eq:
        if r["side"] == "buy":
            acquisitions.append({
                "code": r["item_code"], "stats": r["stats"], "timestamp": r["timestamp"],
                "source": "buy", "cost": r["total"],
            })
        elif r["side"] == "sell":
            dispositions.append({
                "code": r["item_code"], "stats": r["stats"], "timestamp": r["timestamp"],
                "kind": "sell", "gross": r["total"],
            })
        elif r["side"] == "dismantle":
            dispositions.append({
                "code": r["item_code"], "stats": r["stats"], "timestamp": r["timestamp"],
                "kind": "dismantle", "gross": 0.0,
            })

    return compute_equipment_pnl(acquisitions, dispositions, EQUIPMENT_TAX_RATE, period_start)


class EquipmentSummary(BaseModel):
    craft_realized: float
    flip_realized: float
    total_realized: float
    units_sold_matched: int
    units_sold_external: int
    external_revenue_net: float
    held_craft_qty: int
    held_craft_value: float
    held_buy_qty: int
    held_buy_value: float
    held_total_value: float
    tax_rate: float


def _epic_plus_codes(by_code: dict) -> dict:
    """Filtert by_code op epic en hoger (rarity-tier >= 4)."""
    out = {}
    for code, a in by_code.items():
        _, tier = parse_equipment_code(code)
        if tier and tier >= EPIC_TIER:
            out[code] = a
    return out


@router.get("/summary", response_model=EquipmentSummary)
def get_equipment_summary(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (weglaten = all-time).")):
    """Craft-winst alleen voor epic en hoger (gebruikerswens)."""
    by_code = _epic_plus_codes(_load_pnl(_period_start(days))["by_code"])
    t = {k: 0.0 for k in (
        "craft_realized", "flip_realized", "units_sold_matched", "units_sold_external",
        "external_revenue_net", "held_craft_qty", "held_craft_value", "held_buy_qty", "held_buy_value")}
    for a in by_code.values():
        for k in t:
            t[k] += a[k]
    return EquipmentSummary(
        craft_realized=t["craft_realized"],
        flip_realized=t["flip_realized"],
        total_realized=t["craft_realized"] + t["flip_realized"],
        units_sold_matched=int(t["units_sold_matched"]),
        units_sold_external=int(t["units_sold_external"]),
        external_revenue_net=t["external_revenue_net"],
        held_craft_qty=int(t["held_craft_qty"]),
        held_craft_value=t["held_craft_value"],
        held_buy_qty=int(t["held_buy_qty"]),
        held_buy_value=t["held_buy_value"],
        held_total_value=t["held_craft_value"] + t["held_buy_value"],
        tax_rate=EQUIPMENT_TAX_RATE,
    )


class EquipmentPnlRow(BaseModel):
    item_code: str
    type: str
    rarity: Optional[str]
    craft_realized: float
    flip_realized: float
    total_realized: float
    units_sold_matched: int
    units_sold_external: int
    held_qty: int
    held_value: float


@router.get("/pnl", response_model=list[EquipmentPnlRow])
def get_equipment_pnl(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (weglaten = all-time).")):
    """Craft-/flip-winst per equipment-code — ALLEEN epic en hoger (gebruikerswens)."""
    by_code = _epic_plus_codes(_load_pnl(_period_start(days))["by_code"])
    rows = []
    for code, a in by_code.items():
        typ, _ = parse_equipment_code(code)
        rows.append(EquipmentPnlRow(
            item_code=code,
            type=typ,
            rarity=rarity_name(code),
            craft_realized=a["craft_realized"],
            flip_realized=a["flip_realized"],
            total_realized=a["craft_realized"] + a["flip_realized"],
            units_sold_matched=a["units_sold_matched"],
            units_sold_external=a["units_sold_external"],
            held_qty=a["held_craft_qty"] + a["held_buy_qty"],
            held_value=a["held_craft_value"] + a["held_buy_value"],
        ))
    rows.sort(key=lambda r: r.total_realized, reverse=True)
    return rows


class RecipeRow(BaseModel):
    rarity: str
    tier: int
    scraps: int
    steel_random: int
    steel_targeted: int
    cost_random: Optional[float] = None
    cost_targeted: Optional[float] = None


@router.get("/recipes", response_model=list[RecipeRow])
def get_recipes():
    """
    Craft-recepten per rarity met theoretische kostprijs op basis van marktprijzen.
    `random` = je laat het type over aan het toeval; `targeted` = je kiest het type
    (kost het dubbele staal, scraps blijven gelijk).
    """
    prices = get_cached_prices()
    scraps_p = prices.get("scraps", 0.0)
    steel_p = prices.get("steel", 0.0)
    have_prices = scraps_p > 0 or steel_p > 0

    rows = []
    for name, rec in GEAR_RECIPES.items():
        steel_random = rec["steel"]
        steel_targeted = rec["steel"] * 2
        base = rec["scraps"] * scraps_p
        rows.append(RecipeRow(
            rarity=name,
            tier=RARITY_BY_NAME[name],
            scraps=rec["scraps"],
            steel_random=steel_random,
            steel_targeted=steel_targeted,
            cost_random=(base + steel_random * steel_p) if have_prices else None,
            cost_targeted=(base + steel_targeted * steel_p) if have_prices else None,
        ))
    rows.sort(key=lambda r: r.tier)
    return rows


class HeldItem(BaseModel):
    code: str
    type: str
    rarity: Optional[str]
    tier: int
    stats_label: str
    stats_id: str
    qty: float
    value: float
    counted: bool          # True = getelde (gereconcilieerde) waarde i.p.v. engine-schatting


class HeldResponse(BaseModel):
    items: list[HeldItem]
    total_value: float
    has_count: bool        # is er een gear-telling gezet?
    engine_total_qty: int  # ruwe engine-schatting (voor de "mogelijk overschat"-melding)


@router.get("/held", response_model=HeldResponse)
def get_held():
    """
    Niet-verkochte gear (bezit), voor de boom rarity → type → stats. Alleen epic
    en hoger (rare en lager is niet relevant — gebruikerswens). De engine-schatting
    (code+stats-FIFO) kan overschatten; een gear-telling (POST /count) overschrijft
    per (code, stats) de getelde werkelijke hoeveelheid.
    """
    from scripts.import_json import load_gear_counts
    detail = _load_pnl()["held_detail"]
    counts = load_gear_counts()

    def _is_epic_plus(code: str) -> bool:
        _, tier = parse_equipment_code(code)
        return bool(tier and tier >= EPIC_TIER)

    # Engine-schatting per (code, stats_id) + eenheidskost — alleen epic+
    rows: dict[tuple, dict] = {}
    engine_total = 0
    for d in detail:
        if not _is_epic_plus(d["code"]):
            continue
        sid = _stats_id(d["stats"])
        engine_total += int(round(d["qty"]))
        unit = (d["value"] / d["qty"]) if d["qty"] else 0.0
        rows[(d["code"], sid)] = {
            "code": d["code"], "stats": d["stats"], "stats_id": sid,
            "qty": d["qty"], "unit_cost": unit,
        }

    # Tellingen toepassen: override qty (en value = qty × eenheidskost), inclusief
    # getelde keys die de engine niet kent.
    epic_counts = {k: v for k, v in counts.items() if _is_epic_plus(k[0])}
    has_count = bool(epic_counts)
    for (code, sid), cqty in epic_counts.items():
        if (code, sid) in rows:
            rows[(code, sid)]["qty"] = cqty
        else:
            rows[(code, sid)] = {"code": code, "stats": None, "stats_id": sid,
                                 "qty": cqty, "unit_cost": 0.0}

    items = []
    total_value = 0.0
    for (code, sid), r in rows.items():
        if r["qty"] <= 1e-9:
            continue
        typ, tier = parse_equipment_code(code)
        value = r["qty"] * r["unit_cost"]
        total_value += value
        items.append(HeldItem(
            code=code, type=typ, rarity=rarity_name(code), tier=tier or 0,
            stats_label=stats_label(r["stats"]), stats_id=sid,
            qty=r["qty"], value=value,
            counted=(code, sid) in counts,
        ))
    # Sorteer: rarity (hoog→laag) → type → stats
    items.sort(key=lambda i: (-i.tier, i.type, i.stats_label))
    return HeldResponse(
        items=items,
        total_value=total_value,
        has_count=has_count,
        engine_total_qty=engine_total,
    )


class GearCountItem(BaseModel):
    code: str
    stats_id: str = ""
    actual_qty: float


class GearCountRequest(BaseModel):
    items: list[GearCountItem] = []


@router.post("/count")
def set_gear_count(body: GearCountRequest):
    """Werkelijke gear-telling opslaan (per code+stats) om de bezit-boom te corrigeren."""
    from scripts.import_json import save_gear_count
    n = save_gear_count(
        [{"code": i.code, "stats_id": i.stats_id, "actual_qty": i.actual_qty} for i in body.items]
    )
    return {"items_saved": n}


class DismantleRow(BaseModel):
    rarity: str
    tier: int
    n: int                        # aantal gedismantelde items
    broken: int                   # waarvan in gevecht stuk (state 0)
    avg_state: Optional[float]    # gem. durability bij dismantle (0..100)
    scraps_recovered: float       # werkelijk teruggekregen scraps
    scraps_full: float            # max haalbaar (bij volle durability) = recept × n
    scraps_lost: float            # verloren scraps door breken
    recovery_pct: Optional[float] # scraps_recovered / scraps_full × 100
    lost_value: Optional[float]   # verloren scraps × scraps-marktprijs


class DismantleTotals(BaseModel):
    n: int
    broken: int
    avg_state: Optional[float]
    scraps_recovered: float
    scraps_full: float
    scraps_lost: float
    recovery_pct: Optional[float]
    lost_value: Optional[float]


class DismantleResponse(BaseModel):
    rows: list[DismantleRow]
    totals: DismantleTotals
    scraps_price: Optional[float]
    recovery_base_pct: float      # minimale recovery bij state 0 (×100)


@router.get("/dismantles", response_model=DismantleResponse)
def get_dismantles(days: Optional[int] = Query(None, ge=1, description="Aantal dagen terug (1=vandaag). Weglaten = all-time.")):
    """
    Breken-/dismantle-overzicht. Elk gedismantled item wordt gekoppeld aan zijn
    scraps-opbrengst (de bijbehorende 'production'-trade) om de werkelijke recovery
    te tonen. Scraps-recovery schaalt met durability: een in gevecht gebroken item
    (state 0) levert maar ±1/3 op → de rest is verlies.
    """
    period_start = None
    if days is not None:
        today = datetime.now(timezone.utc).date()
        period_start = (today - timedelta(days=days - 1)).isoformat()

    with get_db() as conn:
        cur = conn.cursor()
        sql = (
            "SELECT e.id, e.item_code, e.state, e.max_state, "
            "       COALESCE(t.qty, 0) AS scraps_recovered "
            "FROM equipment_trades e "
            "LEFT JOIN trades t ON t.id = substr(e.id, 5) "  # 'dis_' prefix (4 chars) wegknippen
            "                  AND t.side = 'production' "
            "WHERE e.side = 'dismantle'"
        )
        params: list = []
        if period_start:
            sql += " AND e.timestamp >= ?"
            params.append(period_start)
        cur.execute(sql, params)
        dismantles = [
            {"code": r["item_code"], "state": r["state"], "max_state": r["max_state"],
             "scraps_recovered": r["scraps_recovered"]}
            for r in cur.fetchall()
        ]

    prices = get_cached_prices()
    scraps_price = prices.get("scraps")
    res = compute_dismantle_overview(dismantles, scraps_price)
    return DismantleResponse(
        rows=[DismantleRow(**r) for r in res["rows"]],
        totals=DismantleTotals(**res["totals"]),
        scraps_price=scraps_price,
        recovery_base_pct=SCRAP_RECOVERY_BASE * 100,
    )
