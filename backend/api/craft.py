from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from db.database import get_db
from services.market_service import get_cached_prices

router = APIRouter(prefix="/api/craft", tags=["craft"])

# Gear crafting recipes: ingredient quantities per item tier
# Gebaseerd op game-mechanics (handmatig aangeleverd door gebruiker)
GEAR_RECIPES = {
    "common":    {"scraps": 6,    "steel": 1},
    "uncommon":  {"scraps": 18,   "steel": 2},
    "rare":      {"scraps": 54,   "steel": 4},
    "epic":      {"scraps": 162,  "steel": 8},
    "legendary": {"scraps": 486,  "steel": 16},
    "mythic":    {"scraps": 1460, "steel": 32},
}


class CraftEvent(BaseModel):
    item_id: str
    item_code: str
    crafted_at: str
    ingredient_cost: float
    sold_for: Optional[float] = None
    sold_at: Optional[str] = None
    profit: Optional[float] = None


class CraftSummary(BaseModel):
    total_crafted: int
    total_sold: int
    total_revenue: float
    total_ingredient_cost: float
    total_profit: float


class GearRecipeCost(BaseModel):
    tier: str
    scraps: int
    steel: int
    theoretical_cost: Optional[float] = None   # op basis van marktprijzen


@router.get("", response_model=list[CraftEvent])
def get_craft_events():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT
                c.item_id,
                c.item_code,
                c.crafted_at,
                c.ingredient_cost,
                e.total   AS sold_for,
                e.timestamp AS sold_at
            FROM craft_events c
            LEFT JOIN equipment_trades e
                ON e.item_id = c.item_id AND e.side = 'sell'
            ORDER BY c.crafted_at DESC
        """)
        rows = cur.fetchall()

    result = []
    for r in rows:
        d = dict(r)
        if d["sold_for"] is not None:
            d["profit"] = d["sold_for"] - d["ingredient_cost"]
        result.append(CraftEvent(**d))
    return result


@router.get("/summary", response_model=CraftSummary)
def get_craft_summary():
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT COUNT(*) AS total_crafted,
                   COALESCE(SUM(ingredient_cost), 0) AS total_ingredient_cost
            FROM craft_events
        """)
        craft_row = dict(cur.fetchone())

        cur.execute("""
            SELECT COUNT(*) AS total_sold,
                   COALESCE(SUM(e.total), 0) AS total_revenue
            FROM equipment_trades e
            INNER JOIN craft_events c ON c.item_id = e.item_id
            WHERE e.side = 'sell'
        """)
        sales_row = dict(cur.fetchone())

    return CraftSummary(
        total_crafted=craft_row["total_crafted"],
        total_sold=sales_row["total_sold"],
        total_revenue=sales_row["total_revenue"],
        total_ingredient_cost=craft_row["total_ingredient_cost"],
        total_profit=sales_row["total_revenue"] - craft_row["total_ingredient_cost"],
    )


@router.get("/recipes", response_model=list[GearRecipeCost])
def get_gear_recipes():
    """Geeft gear crafting recepten met theoretische kostprijs op basis van marktprijzen."""
    prices = get_cached_prices()
    scraps_price = prices.get("scraps", 0.0)
    steel_price = prices.get("steel", 0.0)

    result = []
    for tier, recipe in GEAR_RECIPES.items():
        cost = (recipe["scraps"] * scraps_price + recipe["steel"] * steel_price
                if scraps_price > 0 or steel_price > 0 else None)
        result.append(GearRecipeCost(
            tier=tier,
            scraps=recipe["scraps"],
            steel=recipe["steel"],
            theoretical_cost=cost,
        ))
    return result
