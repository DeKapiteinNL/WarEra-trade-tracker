import os
from dotenv import load_dotenv

load_dotenv()

WARERA_API_KEY = os.getenv("WARERA_API_KEY")
WARERA_USER_ID = os.getenv("WARERA_USER_ID", "6955aef351fac17d4ceee491")
WARERA_API_BASE = "https://api2.warera.io/trpc"

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_db = os.getenv("DATABASE_PATH") or "warera.db"
DATABASE_PATH = _db if os.path.isabs(_db) else os.path.join(_PROJECT_ROOT, _db)

# Marktplaats-commissie op GRONDSTOFFEN (products) als fractie van het verkoopbedrag.
# Bevestigd 2026-06-14: producten hebben momenteel GEEN tax/fee (mogelijk in de toekomst wel).
WARERA_FEE_RATE = float(os.getenv("WARERA_FEE_RATE", "0.0"))

# HTTP-instellingen voor de (wisselvallige) WarEra API.
WARERA_HTTP_TIMEOUT = float(os.getenv("WARERA_HTTP_TIMEOUT", "10"))
WARERA_HTTP_RETRIES = int(os.getenv("WARERA_HTTP_RETRIES", "3"))   # aantal extra pogingen bij timeout/5xx/429

# Marktplaats-tax op EQUIPMENT als fractie van het verkoopbedrag (bv. 0.01 = 1%).
# Bevestigd 2026-06-14: momenteel 1%. Kan via een in-game law gewijzigd worden — pas
# desnoods aan via .env (EQUIPMENT_MARKET_TAX_RATE) zonder code-wijziging.
EQUIPMENT_TAX_RATE = float(os.getenv("EQUIPMENT_MARKET_TAX_RATE", "0.01"))
