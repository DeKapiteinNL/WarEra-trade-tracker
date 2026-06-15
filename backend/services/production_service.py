"""
Productieberekening op basis van bedrijfsdata + wage-transacties.

Productierecept per item:
  pp_per_unit  = hoeveel productiepunten nodig per eenheid output
  input_code   = grondstof die verbruikt wordt (None = geen)
  input_qty    = hoeveel eenheden grondstof per output-eenheid

AE productie:
  output_units = ae_pp_per_day / pp_per_unit

Worker productie (per work-cyclus):
  netto_pp  = bruto_pp (wage tx quantity) * (1 + fidelity_pct/100 + production_bonus_pct/100)
  output    = netto_pp / pp_per_unit
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import datetime, timezone, timedelta  # noqa: F401
from services.warera_client import trpc_post
from config import WARERA_USER_ID

# Productierecepten (item_code → recept)
PRODUCTION_RECIPES: dict[str, dict] = {
    # Ruwe grondstoffen (geen input)
    "iron":        {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "limestone":   {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "petroleum":   {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "lead":        {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "grain":       {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "coca":        {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "wood":        {"pp_per_unit": 1,  "input_code": None, "input_qty": 0},
    "fish":        {"pp_per_unit": 40, "input_code": None, "input_qty": 0},
    "livestock":   {"pp_per_unit": 20, "input_code": None, "input_qty": 0},
    # Verwerkte producten
    "steel":       {"pp_per_unit": 10, "input_code": "iron",      "input_qty": 10},
    "concrete":    {"pp_per_unit": 10, "input_code": "limestone",  "input_qty": 10},
    "oil":         {"pp_per_unit": 1,  "input_code": "petroleum",  "input_qty": 1},
    "cookedFish":  {"pp_per_unit": 40, "input_code": "fish",       "input_qty": 1},
    "steak":       {"pp_per_unit": 20, "input_code": "livestock",  "input_qty": 1},
    "bread":       {"pp_per_unit": 10, "input_code": "grain",      "input_qty": 10},
    "lightAmmo":   {"pp_per_unit": 1,  "input_code": "lead",       "input_qty": 1},
    "ammo":        {"pp_per_unit": 4,  "input_code": "lead",       "input_qty": 4},
    "heavyAmmo":   {"pp_per_unit": 16, "input_code": "lead",       "input_qty": 16},
    "cocain":      {"pp_per_unit": 10, "input_code": "coca",       "input_qty": 200},
    "paper":       {"pp_per_unit": 1,  "input_code": "wood",       "input_qty": 1},
}


def compute_daily_output(item_code: str, pp_per_day: float) -> dict:
    """
    Berekent dagelijkse output en input-verbruik voor één bedrijf.
    Geeft {output_qty, input_code, input_consumed} terug.
    """
    recipe = PRODUCTION_RECIPES.get(item_code)
    if not recipe or recipe["pp_per_unit"] == 0:
        return {"output_qty": 0.0, "input_code": None, "input_consumed": 0.0}

    output_qty = pp_per_day / recipe["pp_per_unit"]
    input_consumed = output_qty * recipe["input_qty"]

    return {
        "output_qty": output_qty,
        "input_code": recipe["input_code"],
        "input_consumed": input_consumed,
    }


def fetch_wage_pp_in_period(since: str, until: str | None = None) -> dict[str, float]:
    """
    Haalt bruto PP op per worker (buyerId) uit wage-transacties in de opgegeven periode.
    since / until = ISO date string (YYYY-MM-DD).
    Geeft {worker_user_id -> bruto_pp} terug.
    """
    gross_pp_by_worker: dict[str, float] = {}
    cursor = None

    while True:
        inp = {"userId": WARERA_USER_ID, "limit": 100, "transactionType": "wage"}
        if cursor:
            inp["cursor"] = cursor

        page = trpc_post("transaction.getPaginatedTransactions", inp)
        items = page.get("items", [])

        for tx in items:
            ts = tx.get("createdAt", "")[:10]
            if ts < since:
                return gross_pp_by_worker          # items zijn nieuwste eerst
            if until and ts > until:
                continue
            worker_id = tx.get("buyerId")
            if worker_id:
                gross_pp_by_worker[worker_id] = (
                    gross_pp_by_worker.get(worker_id, 0.0) + float(tx.get("quantity", 0))
                )

        cursor = page.get("nextCursor")
        if not cursor:
            break

    return gross_pp_by_worker


def compute_production_summary(companies: list[dict],
                               since: str | None = None) -> list[dict]:
    """
    Berekent verwachte productie per bedrijf.

    companies: output van fetch_companies_with_production()
    since:     ISO date (YYYY-MM-DD). Als None → gebruik AE PP/dag als schatting.
    """
    # Worker PP per worker-ID over de opgegeven periode
    if since:
        gross_pp_by_worker = fetch_wage_pp_in_period(since)
    else:
        gross_pp_by_worker = {}

    # Diagnostiek: matchen de worker-IDs uit getWorkers met de buyerId's uit de
    # wage-transacties? Zo niet, dan tellen workers stil als 0 (zie §15 spike).
    worker_ids = {w["user_id"] for c in companies for w in c.get("workers", [])
                  if w.get("user_id")}
    wage_ids = set(gross_pp_by_worker.keys())
    matched = worker_ids & wage_ids
    print(
        f"[PRODUCTIE] workers={len(worker_ids)} met-wage-tx={len(wage_ids)} "
        f"gematcht={len(matched)} (sinds {since})",
        file=sys.stderr,
    )
    if worker_ids and not matched and wage_ids:
        print(
            f"[PRODUCTIE] LET OP: geen enkele worker-ID matcht een wage-buyerId. "
            f"worker_ids={sorted(worker_ids)[:3]}... wage_ids={sorted(wage_ids)[:3]}...",
            file=sys.stderr,
        )

    result = []
    for c in companies:
        item_code = c["item_code"]
        recipe = PRODUCTION_RECIPES.get(item_code)
        if not recipe:
            continue

        # AE productie
        ae_output = compute_daily_output(item_code, c["ae_pp_per_day"])

        # Worker productie (netto PP per worker)
        worker_net_pp = 0.0
        for w in c.get("workers", []):
            uid = w["user_id"]
            gross_pp = gross_pp_by_worker.get(uid, 0.0)
            if gross_pp > 0:
                # netto = bruto * (1 + fidelity/100 + bonus/100)
                mult = 1.0 + w["fidelity_pct"] / 100.0 + c["production_bonus_pct"] / 100.0
                worker_net_pp += gross_pp * mult

        worker_output = compute_daily_output(item_code, worker_net_pp)

        total_output = ae_output["output_qty"] + worker_output["output_qty"]
        total_input = ae_output["input_consumed"] + worker_output["input_consumed"]

        result.append({
            "company_id": c["id"],
            "company_name": c["name"],
            "item_code": item_code,
            "ae_pp": c["ae_pp_per_day"],
            "worker_net_pp": worker_net_pp,
            "total_pp": c["ae_pp_per_day"] + worker_net_pp,
            "ae_output_qty": ae_output["output_qty"],
            "worker_output_qty": worker_output["output_qty"],
            "output_qty": total_output,
            "input_code": recipe["input_code"],
            "input_consumed": total_input,
        })

    return result
