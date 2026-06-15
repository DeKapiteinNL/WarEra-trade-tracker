"""
Haalt bedrijfsgegevens op voor productieschatting.

AE productieformule (per dag):
  pp_per_dag = ae_level * 24 * (1 + production_bonus_pct / 100)

Workers (bij aanwezigheid):
  netto_pp_per_cycle = quantity_uit_wage_tx * (1 + fidelity_pct / 100 + production_bonus_pct / 100)
  (fidelity_pct: 1–10; uit wage-transacties: quantity = bruto PP)
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.warera_client import trpc_post, trpc_batch_post
from config import WARERA_USER_ID


def fetch_companies_with_production() -> list[dict]:
    """
    Haalt alle bedrijven van de gebruiker op.
    Retourneert lijst met productiegegevens per bedrijf.
    """
    # company.getCompanies geeft een lijst van company-IDs terug
    page = trpc_post("company.getCompanies", {"userId": WARERA_USER_ID, "perPage": 100})
    company_ids = page.get("items", [])

    result = []
    for company_id in company_ids:
        # Bedrijfsdetails: bevat al workers, AE level, itemCode, disabledAt
        details = trpc_post("company.getById", {"companyId": company_id})

        # Productiebonus (aparte call): { total, strategicBonus, depositBonus, ... }
        bonus_data = trpc_post("company.getProductionBonus", {"companyId": company_id})
        bonus_pct = float(bonus_data.get("total", 0.0))      # bijv. 63.25 = +63.25%

        ae_level = int(details.get("activeUpgradeLevels", {}).get("automatedEngine", 0))
        is_active = details.get("disabledAt") is None
        item_code = details.get("itemCode", "unknown")

        # AE productiepunten per dag (only when active)
        ae_pp_per_day = ae_level * 24 * (1 + bonus_pct / 100.0) if is_active else 0.0

        # Workers via worker.getWorkers (API-token batch-POST)
        # worker object: {_id, user (string ID!), company, employer, wage, fidelity (1-10%), ...}
        try:
            workers_result = trpc_batch_post("worker.getWorkers", {"0": {"companyId": company_id}})
            first = workers_result[0] if workers_result else None
            workers_raw = first.get("workers", []) if first else []
        except Exception as e:
            print(f"[COMPANY] worker.getWorkers fout voor {company_id}: {e}", file=sys.stderr)
            workers_raw = []

        worker_details = []
        for w in workers_raw:
            fidelity_pct = float(w.get("fidelity", 0))   # 1–10 procent
            user_id = w.get("user")                        # string ID
            if isinstance(user_id, dict):
                user_id = user_id.get("_id")
            worker_details.append({
                "user_id": user_id,
                "username": None,    # niet beschikbaar zonder extra call
                "wage": float(w.get("wage", 0)),
                "fidelity_pct": fidelity_pct,
            })

        result.append({
            "id": company_id,
            "name": details.get("name", company_id),
            "item_code": item_code,
            "is_active": is_active,
            "disabled_at": details.get("disabledAt"),
            "ae_level": ae_level,
            "production_bonus_pct": bonus_pct,
            "bonus_breakdown": {
                k: bonus_data.get(k, 0)
                for k in ("strategicBonus", "depositBonus", "ethicSpecializationBonus",
                          "ethicDepositBonus", "total")
            },
            "ae_pp_per_day": ae_pp_per_day,
            "worker_count": len(workers_raw),
            "workers": worker_details,
            # netto PP multiplier per worker: 1 + fidelity/100 + bonus/100
            "worker_net_multiplier": {
                w["user_id"]: 1.0 + w["fidelity_pct"] / 100.0 + bonus_pct / 100.0
                for w in worker_details if w["user_id"]
            },
        })

    return result


def get_worker_to_company_map(companies: list[dict]) -> dict:
    """
    Bouwt een mapping {worker_user_id -> {company_id, item_code, production_bonus_pct}}
    zodat wage-transacties (buyerId = worker) gekoppeld kunnen worden aan een bedrijf.
    """
    mapping = {}
    for c in companies:
        for w in c.get("workers", []):
            uid = w.get("user_id")
            if uid:
                mapping[uid] = {
                    "company_id": c["id"],
                    "item_code": c["item_code"],
                    "production_bonus_pct": c["production_bonus_pct"],
                    "fidelity_pct": w["fidelity_pct"],
                }
    return mapping
