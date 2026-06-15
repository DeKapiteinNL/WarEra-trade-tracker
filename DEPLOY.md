# Online zetten op Vercel (gratis) — stap voor stap

De tracker draait op **Vercel** (serverless) met de database op **Turso** (gratis
SQLite-in-de-cloud). Bereikbaar op je telefoon en op werk via een weblink met
wachtwoord. Updates gaan **automatisch**: code naar GitHub pushen → Vercel zet het
vanzelf live.

Eénmalig instellen (~15 min). Daarna nooit meer.

> Waarom Turso? Vercel-functies hebben geen blijvende schijf, dus een lokaal
> SQLite-bestand zou telkens verdwijnen. Turso ís SQLite, maar in de cloud — al je
> data en logica werken ongewijzigd (getest).

---

## Wat al voor je geregeld is
- `vercel.json` + `api/index.py` — Vercel draait hiermee de app als één functie.
- `backend/db/database.py` schakelt automatisch naar Turso zodra `TURSO_DATABASE_URL` gezet is (lokaal blijft het gewone SQLite-bestand).
- Login met wachtwoord (`APP_PASSWORD`).
- Auto-sync via **Vercel Cron** (elk uur) op `/api/sync/cron`, beveiligd met `CRON_SECRET`. De handmatige sync-knop werkt altijd.

---

## Stap 1 — Code op GitHub (privé!)
> ⚠️ Houd de repo **private**.

In een terminal in de projectmap:
```bash
git remote add origin https://github.com/<jouw-gebruiker>/<repo>.git
git push -u origin main
```

## Stap 2 — Turso-database aanmaken (met je huidige data erin)
Turso-CLI installeren en inloggen (in WSL/Ubuntu het makkelijkst):
```bash
curl -sSfL https://get.tur.so/install.sh | bash
turso auth signup        # of: turso auth login
```
Database maken **vanuit je bestaande bestand** (dan zit al je data er meteen in):
```bash
cd /mnt/c/warera-trade-tracker
turso db create warera --from-file warera.db
```
Daarna de twee waarden ophalen die Vercel nodig heeft:
```bash
turso db show warera --url            # -> libsql://warera-xxxx.turso.io
turso db tokens create warera         # -> lange token-string
```
Bewaar deze twee even.

## Stap 3 — Vercel-project maken
1. Ga naar https://vercel.com → *Log in with GitHub*.
2. *Add New… → Project* → kies je repo → **Import**.
3. Laat de build-instellingen staan (de `vercel.json` regelt alles) → **Deploy**.
   (De eerste deploy kan nog "falen" omdat de variabelen ontbreken — dat zetten we nu.)

## Stap 4 — Omgevingsvariabelen instellen
Project → **Settings → Environment Variables** → voeg toe:
```
WARERA_API_KEY        = <jouw echte API-key>
APP_PASSWORD          = <wachtwoord om in te loggen>
SESSION_SECRET        = <lange willekeurige string>
TURSO_DATABASE_URL    = libsql://warera-xxxx.turso.io   (uit stap 2)
TURSO_AUTH_TOKEN      = <token uit stap 2>
CRON_SECRET           = <lange willekeurige string>
```
Daarna: **Deployments → … → Redeploy** (zodat de variabelen meegenomen worden).

## Stap 5 — Openen
1. Open de Vercel-URL (`https://<project>.vercel.app`).
2. Inlogscherm → vul `APP_PASSWORD` in. Klaar! 🎉
   Zet de link op je telefoon-beginscherm voor een app-gevoel.

---

## Updates in de toekomst (automatisch)
Niks handmatig: zodra code naar GitHub gepusht wordt, bouwt en deployt Vercel het
vanzelf. Je data op Turso blijft staan.

## Automatische sync
- `vercel.json` draait de cron elk uur (`0 * * * *`). Op het **gratis Hobby-plan**
  kan Vercel cron minder vaak uitvoeren dan ingesteld — als dat te trager is dan je
  wilt, twee opties:
  1. Gebruik een gratis externe cron (bijv. **cron-job.org**) die elk gewenst
     interval een GET doet naar
     `https://<project>.vercel.app/api/sync/cron`
     met header `Authorization: Bearer <CRON_SECRET>`.
  2. Of druk gewoon op de **sync-knop** in de app wanneer je wilt verversen.

## Kosten
Vercel Hobby + Turso gratis-tier = **€0** voor dit gebruik.

## Handig om te weten
- **Wachtwoord wijzigen?** Pas `APP_PASSWORD` aan bij de env-vars → Redeploy.
- **Uitloggen** via `/logout`.
- **Lokaal draaien** werkt nog precies als vroeger: zonder `TURSO_DATABASE_URL`
  gebruikt de app je lokale `warera.db`, en zonder `APP_PASSWORD` is er geen login.
- **Alternatief (Railway):** de meegeleverde `Dockerfile` werkt ook op Railway/Fly
  als je ooit liever een altijd-aan server met lokale SQLite wilt. Zie git-historie.
