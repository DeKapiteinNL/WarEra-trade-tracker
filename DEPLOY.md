# Online zetten (Railway) — stap voor stap

Doel: de tracker draait 24/7 in de cloud, bereikbaar op je telefoon en op werk via
een gewone weblink met wachtwoord. Toekomstige updates gaan **automatisch**: zodra
de code naar GitHub gaat, zet Railway het vanzelf live.

Je hoeft dit **één keer** te doen (~10 minuten). Daarna nooit meer.

---

## Wat al voor je geregeld is
- `Dockerfile` + `.dockerignore` — Railway bouwt hiermee de app.
- Login met wachtwoord (`backend/auth.py`) — actief zodra `APP_PASSWORD` gezet is.
- Je huidige data zit in `backend/seed/warera_seed.db` en wordt **automatisch ingeladen
  bij de allereerste start** op het lege cloud-volume. Geen handmatige upload nodig.
  (Bij latere deploys wordt je live data nooit overschreven.)

---

## Stap 1 — Zet de code op GitHub (privé!)
> ⚠️ Maak de repo **private**: hij bevat je trading-data (de seed-database).

De map is lokaal al een git-repo met een eerste commit. Je hoeft alleen een lege
GitHub-repo te maken en te pushen:

1. Ga naar https://github.com/new → naam bv. `warera-trade-tracker` → **Private** → *Create*.
2. In een terminal in de projectmap (`C:\warera-trade-tracker`):
   ```bash
   git branch -M main
   git remote add origin https://github.com/<jouw-gebruikersnaam>/warera-trade-tracker.git
   git push -u origin main
   ```
   (GitHub vraagt om in te loggen; gebruik evt. de GitHub Desktop-app als dat makkelijker is.)

## Stap 2 — Railway-project maken
1. Ga naar https://railway.app → *Login with GitHub*.
2. *New Project* → *Deploy from GitHub repo* → kies je `warera-trade-tracker` repo.
3. Railway ziet de `Dockerfile` en begint te bouwen. Laat 'm even bouwen.

## Stap 3 — Volume toevoegen (database blijft bewaard)
1. Open de service → tab **Variables/Settings** → **Volumes** → *New Volume*.
2. Mount path: `/data`
   (Hierdoor overleeft je database elke nieuwe deploy.)

## Stap 4 — Variabelen instellen
Service → **Variables** → voeg toe (Raw editor is het snelst):
```
WARERA_API_KEY=<jouw echte API-key>
APP_PASSWORD=<wachtwoord dat je wilt gebruiken om in te loggen>
SESSION_SECRET=<lange willekeurige string>
DATABASE_PATH=/data/warera.db
```
- `SESSION_SECRET` — een lange willekeurige string (Claude geeft je er een in de chat, of genereer zelf).
- (Optioneel) `EQUIPMENT_MARKET_TAX_RATE`, `WARERA_FEE_RATE`, enz. — alleen als je wilt afwijken.

Na het opslaan herstart Railway de service automatisch.

## Stap 5 — Publieke link aanzetten
1. Service → **Settings** → **Networking** → *Generate Domain*.
2. Je krijgt een link als `https://warera-trade-tracker-production.up.railway.app`.
3. Open 'm → je krijgt het inlogscherm → vul `APP_PASSWORD` in. Klaar! 🎉
   Bewaar de link op je telefoon (toevoegen aan beginscherm = app-gevoel).

---

## Updates in de toekomst (automatisch)
Er hoeft niks handmatig. Als de code wijzigt en naar GitHub gepusht wordt
(`git push`), bouwt en deployt Railway het **vanzelf**. Je data op het volume
blijft staan; databasewijzigingen (migraties) draaien automatisch bij het opstarten.

## Kosten
Kleinste machine + 1 GB volume ≈ **€2-4 / maand** (afhankelijk van gebruik).
Railway rekent op gebruik; voor dit kleine appje blijft het laag.

## Handig om te weten
- **Wachtwoord vergeten/wijzigen?** Pas `APP_PASSWORD` aan bij de Variables → service herstart → nieuw wachtwoord geldt.
- **Uitloggen** kan via `/logout`.
- **Verhuizen naar een andere host** (Fly.io, eigen server) kan zonder herschrijven: dezelfde `Dockerfile` werkt overal. Neem dan het `warera.db`-bestand van het volume mee.
- **Lokaal blijven draaien** werkt nog precies als vroeger: zonder `APP_PASSWORD` is er geen login.
