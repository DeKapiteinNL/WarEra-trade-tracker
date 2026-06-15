from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone, timedelta
from services.company_service import fetch_companies_with_production
from services.production_service import compute_production_summary
from config import WARERA_API_KEY

router = APIRouter(prefix="/api/companies", tags=["companies"])


class WorkerInfo(BaseModel):
    user_id: Optional[str]
    username: Optional[str]
    wage: float
    fidelity_pct: float


class CompanyInfo(BaseModel):
    id: str
    name: str
    item_code: str
    is_active: bool
    ae_level: int
    production_bonus_pct: float
    ae_pp_per_day: float
    worker_count: int
    workers: list[WorkerInfo]


class CompanyProduction(BaseModel):
    company_id: str
    company_name: str
    item_code: str
    ae_pp: float
    worker_net_pp: float
    total_pp: float
    ae_output_qty: float
    worker_output_qty: float
    output_qty: float
    input_code: Optional[str]
    input_consumed: float


class ProductionOverview(BaseModel):
    companies: list[CompanyInfo]
    production: list[CompanyProduction]
    total_ae_pp_per_day: float
    period_since: Optional[str]
    # Netto output per item na onderlinge leveringen (bijv. iron -> steel)
    net_output_by_item: dict[str, float]


@router.get("", response_model=ProductionOverview)
def get_companies(
    days: int = Query(7, ge=1, le=30,
                      description="Aantal dagen terug voor worker PP uit wage-tx (1=vandaag)"),
):
    if not WARERA_API_KEY:
        raise HTTPException(status_code=503, detail="Geen WARERA_API_KEY geconfigureerd.")

    try:
        companies = fetch_companies_with_production()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Bedrijven ophalen mislukt: {e}")

    since = (datetime.now(timezone.utc).date() - timedelta(days=days - 1)).isoformat()

    try:
        production = compute_production_summary(companies, since=since)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Productieberekening mislukt: {e}")

    # Bereken netto output per item (output minus input dat door andere bedrijven verbruikt wordt)
    gross_out: dict[str, float] = {}
    gross_in: dict[str, float] = {}
    for p in production:
        gross_out[p["item_code"]] = gross_out.get(p["item_code"], 0.0) + p["output_qty"]
        if p["input_code"]:
            gross_in[p["input_code"]] = gross_in.get(p["input_code"], 0.0) + p["input_consumed"]

    all_items = set(gross_out) | set(gross_in)
    net_output = {
        item: gross_out.get(item, 0.0) - gross_in.get(item, 0.0)
        for item in all_items
    }

    return ProductionOverview(
        companies=[CompanyInfo(**{k: v for k, v in c.items()
                                  if k not in ("worker_net_multiplier", "bonus_breakdown")})
                   for c in companies],
        production=[CompanyProduction(**p) for p in production],
        total_ae_pp_per_day=sum(c["ae_pp_per_day"] for c in companies),
        period_since=since,
        net_output_by_item={k: v for k, v in sorted(net_output.items())},
    )
