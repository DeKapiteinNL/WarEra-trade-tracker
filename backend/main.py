import os
import shutil
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse

from api.trades import router as trades_router
from api.positions import router as positions_router
from api.pnl import router as pnl_router
from api.sync import router as sync_router
from api.snapshot import router as snapshot_router
from api.orders import router as orders_router
from api.production import router as production_router
from api.craft import router as craft_router
from api.equipment import router as equipment_router
from api.export import router as export_router
from api.inventory import router as inventory_router
from api.companies import router as companies_router
from api.consume import router as consume_router
from db.database import init_db, migrate_db
from config import WARERA_API_KEY
from auth import auth_router, auth_middleware

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

AUTOSYNC_INTERVAL = 15 * 60  # seconden


async def _autosync_loop():
    """
    Periodieke sync via dezelfde keten als POST /api/sync (gedeelde run_sync),
    zodat autosync en handmatige sync identieke per-stap foutafhandeling hebben.
    """
    from api.sync import run_sync

    while True:
        await asyncio.sleep(AUTOSYNC_INTERVAL)
        if not WARERA_API_KEY:
            continue
        try:
            r = await asyncio.to_thread(run_sync, "auto")
        except Exception as e:
            print(f"[AUTOSYNC FOUT] onverwacht: {e}")
            continue

        if not r["fetch_ok"]:
            print(f"[AUTOSYNC] API onbereikbaar: {r['errors'].get('transactions', 'onbekend')}")
            continue

        msg = f"[AUTOSYNC] {r['trades_saved']} trades, {r['production_entries_saved']} prod-entries, {r['orders_found']} orders."
        if r["errors"]:
            msg += f" Waarschuwingen: {', '.join(r['errors'].keys())}."
        print(msg)


def _seed_db_if_needed():
    """
    Bij de allereerste start op een lege (cloud-)volume: kopieer de meegebakken
    seed-database naar DATABASE_PATH, zodat je bestaande data (trades, tellingen,
    snapshot) er meteen is zonder handmatig uploaden. Bestaat de DB al, dan doen we
    NIETS — live data op het volume wordt nooit overschreven door een nieuwe deploy.
    """
    from config import DATABASE_PATH
    from db.database import USE_TURSO
    if USE_TURSO:
        return   # cloud-DB (Turso): geen lokaal bestand om te seeden
    seed = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed", "warera_seed.db")
    if DATABASE_PATH and not os.path.exists(DATABASE_PATH) and os.path.exists(seed):
        target_dir = os.path.dirname(DATABASE_PATH)
        if target_dir:
            os.makedirs(target_dir, exist_ok=True)
        shutil.copy(seed, DATABASE_PATH)
        print(f"[SEED] Lege database geseed vanaf {seed} -> {DATABASE_PATH}")


# Op serverless (Vercel) kan er geen continue achtergrondlus draaien; daar verzorgt
# een Vercel Cron-job de sync (zie /api/cron/sync). Lokaal/Railway blijft de lus aan.
_AUTOSYNC_DISABLED = bool(os.getenv("VERCEL") or os.getenv("DISABLE_AUTOSYNC"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    _seed_db_if_needed()
    init_db()
    migrate_db()
    task = None
    if not _AUTOSYNC_DISABLED:
        task = asyncio.create_task(_autosync_loop())
    yield
    if task:
        task.cancel()


app = FastAPI(title="WarEra Trade Tracker", lifespan=lifespan)

# Wachtwoord-beveiliging (actief zodra APP_PASSWORD gezet is; lokaal zonder = uit).
app.middleware("http")(auth_middleware)

app.mount("/static", StaticFiles(directory=os.path.join(FRONTEND_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(FRONTEND_DIR, "templates"))

app.include_router(auth_router)
app.include_router(trades_router)
app.include_router(positions_router)
app.include_router(pnl_router)
app.include_router(sync_router)
app.include_router(snapshot_router)
app.include_router(orders_router)
app.include_router(production_router)
app.include_router(craft_router)
app.include_router(equipment_router)
app.include_router(export_router)
app.include_router(inventory_router)
app.include_router(companies_router)
app.include_router(consume_router)


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="dashboard.html")


@app.get("/health")
def health():
    return {"status": "ok"}
