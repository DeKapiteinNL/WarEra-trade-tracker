"""
Eenvoudige wachtwoord-beveiliging voor de gehoste app.

Eén wachtwoord (env var APP_PASSWORD) geeft toegang; na inloggen krijg je een
ondertekende cookie (itsdangerous) die ~30 dagen geldig is. Zo blijft je data en
API-key-gebruik privé zodra de site publiek bereikbaar is.

Als APP_PASSWORD niet gezet is (lokaal draaien) staat de beveiliging UIT — dan
werkt alles zoals voorheen zonder login.
"""
import os
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

APP_PASSWORD = os.getenv("APP_PASSWORD")
_SECRET = os.getenv("SESSION_SECRET") or APP_PASSWORD or "dev-insecure-secret"
_COOKIE = "wt_auth"
_MAX_AGE = 30 * 24 * 3600           # 30 dagen
_SECURE = os.getenv("COOKIE_INSECURE") != "1"   # https-only cookie, tenzij lokaal getest
_serializer = URLSafeTimedSerializer(_SECRET, salt="wt-auth")

# Paden die ook zonder login bereikbaar zijn. /api/sync/cron is beveiligd met
# CRON_SECRET (zie api/sync.py), niet met de login-cookie.
_PUBLIC = ("/login", "/static", "/health", "/favicon", "/api/sync/cron")

auth_router = APIRouter()


def _make_token() -> str:
    return _serializer.dumps("ok")


def _valid(token: str) -> bool:
    try:
        _serializer.loads(token, max_age=_MAX_AGE)
        return True
    except (BadSignature, SignatureExpired):
        return False


def _is_authenticated(request: Request) -> bool:
    if APP_PASSWORD is None:        # beveiliging uit (lokaal)
        return True
    token = request.cookies.get(_COOKIE)
    return bool(token and _valid(token))


_LOGIN_PAGE = """<!doctype html>
<html lang="nl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Inloggen — WarEra Trade Tracker</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#0f1420;color:#e2e8f0;font-family:system-ui,-apple-system,sans-serif}}
  form{{background:#161c2b;padding:32px;border-radius:12px;border:1px solid #2d3448;
        width:min(92vw,340px);box-shadow:0 10px 40px rgba(0,0,0,.4)}}
  h1{{font-size:1.1rem;margin:0 0 4px}} p{{color:#94a3b8;font-size:.85rem;margin:0 0 20px}}
  input{{width:100%;box-sizing:border-box;background:#0f1420;color:#e2e8f0;border:1px solid #2d3448;
         border-radius:8px;padding:12px;font-size:1rem;margin-bottom:14px}}
  input:focus{{outline:none;border-color:#3b82f6}}
  button{{width:100%;background:#1e3a5f;color:#60a5fa;border:1px solid #3b82f6;border-radius:8px;
          padding:12px;font-size:1rem;font-weight:600;cursor:pointer}}
  button:hover{{background:#24477a}}
  .err{{color:#f87171;font-size:.85rem;margin:-6px 0 14px}}
</style></head>
<body>
  <form method="post" action="/login">
    <h1>WarEra Trade Tracker</h1>
    <p>Voer je wachtwoord in om verder te gaan.</p>
    {error}
    <input type="password" name="password" placeholder="Wachtwoord" autofocus autocomplete="current-password">
    <button type="submit">Inloggen</button>
  </form>
</body></html>"""


@auth_router.get("/login", response_class=HTMLResponse)
def login_page():
    return _LOGIN_PAGE.format(error="")


@auth_router.post("/login")
async def login_submit(request: Request):
    form = await request.form()
    password = form.get("password", "")
    if APP_PASSWORD and password == APP_PASSWORD:
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(_COOKIE, _make_token(), max_age=_MAX_AGE,
                        httponly=True, samesite="lax", secure=_SECURE)
        return resp
    return HTMLResponse(
        _LOGIN_PAGE.format(error='<p class="err">Onjuist wachtwoord.</p>'),
        status_code=401,
    )


@auth_router.get("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(_COOKIE)
    return resp


def _is_public(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in _PUBLIC) or path == "/favicon.ico"


async def auth_middleware(request: Request, call_next):
    """Blokkeer alles behalve publieke paden tot er ingelogd is."""
    path = request.url.path
    if _is_public(path) or _is_authenticated(request):
        return await call_next(request)
    if path.startswith("/api"):
        return JSONResponse({"detail": "Niet ingelogd."}, status_code=401)
    return RedirectResponse("/login", status_code=303)
