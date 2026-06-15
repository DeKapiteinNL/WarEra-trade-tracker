# WarEra Trade Tracker — Project Memory

> Levend document. Hierin staat alles wat belangrijk is voor het project: doel, beslissingen, wat we bouwen, de API-kennis en de openstaande vragen. Bijwerken zodra er iets verandert.

**Laatst bijgewerkt:** 2026-06-14 (§22 tabs opgeschoond + Overzicht/Crafting herzien, subagent-ronde)
**Status:** MVP volledig gebouwd — API routes, dashboard, auto-sync, tests en openingsbalansformulier klaar. Lokaal draaibaar.

---

## 1. Doel van het project
Een tool ("WarEra Trade Tracker") om bij te houden **hoeveel ik verdien met traden en (later) craften** in **WarEra** (https://app.warera.io).

**Eindproduct:** een **website**, cross-device (telefoon, thuis, werk). Data centraal opslaan (server-side). Openbaar toegankelijk, zo goedkoop/gratis mogelijk.

## 2. MVP-aanpak (gekozen)
1. **Eenmalige handmatige snapshot** van mijn inventaris (items + aantallen + cash) = **openingsbalans / startkostprijs**.
2. **Trades volledig uit de API**, gefilterd op mijn `userId` (transaction-endpoint, bevestigd). → mutaties + winst.
3. **Waardering via order book** met best-bid/best-ask (zie §7).
4. **Craft-winst** in latere fase.

## 3. Inkomstenbronnen in het spel
1. **Fabrieken** — geüpgraded, passief grondstoffen.
2. **Werknemers** — leveren goederen.
3. **Traden** — buy/sell-orders (MVP-focus).
4. **Craften** — equipment voor winst (later).

## 4. Credentials & beveiliging
- **WARERA_USER_ID:** `6955aef351fac17d4ceee491` (niet geheim).
- **WARERA_API_KEY:** geheim. **Niet** in dit bestand/repo/frontend. Alleen server-side / lokaal in `.env`.
- ⚠️ Key is in een chat geplakt → **roteren** in WarEra, nieuwe alleen lokaal bewaren.
- Website is bewust openbaar (geen login). Geen gevoelige persoonlijke data zichtbaar.

## 5. Context — WarEra-markt
- Marktplaats = **order book** (buy/sell-orders; buy hoger dan sell = directe match). Tabs Trade en Equipment.
- Economie: grondstoffen, crafted items, equipment, cases, scraps, steel.
- Craft-winst = inputkosten (grondstoffen/scraps + steel) vs. verkoopprijs.

---

## 6. DE API — kerngegevens (uit eigen reference, geverifieerd ~2026-05/06)
> Bron: `WarEra-API-Reference.txt`. Check tegen live OpenAPI-spec bij twijfel.

- **tRPC** API, dotted procedurenamen, ~113 procedures / ~19 categorieën (incl. `transaction`).
- **Hosts:** `api2.warera.io` = enige host die tokens accepteert; api3–api6 publiek OK, 403 bij token.
- **Call-format** (base `https://api2.warera.io/trpc/<proc>`): POST (reply `{result:{data}}`), GET `?input=`, BATCH `?batch=1` (max ~50, anders 413).
- **Auth-tiers:** (a) Publiek; (b) API-token `X-API-KEY` alleen api2, ~200 req/min per key; (c) Sessie-cookie only.
- **OpenAPI:** `https://api2.warera.io/openapi.json` (browser User-Agent meesturen). Param genegeerd? Echte naam in spec (bv. `perPage`).

## 7. Endpoints per inkomstenbron
**Trades (MVP-databron) — BEVESTIGD + SCHEMA BEKEND:** ✅
- Response: `{result:{data:{items:[...], nextCursor}}}`. Cursor-formaat: `"<datum>|<_id>"`.
- Per transactie: `_id`, `itemCode`, `quantity`, `money` (TOTAAL, niet per stuk), `sellerId`, `buyerId`, `transactionType`, `createdAt`.
- **Geen expliciete buy/sell.** Afleiden: `sellerId == mijn userId` → SELL, anders BUY. `pricePerUnit = money / quantity`.
- **transactionType:** `trading` (grondstoffen, MVP-focus) | `itemMarket` (equipment-verkoop, craft-fase) | `craftItem` (craft-actie: verbruikt scraps, maakt equipment; sellerId==buyerId==self, geen money).
- ⚠️ Exacte procedurenaam staat NIET in de response-JSON (zit in de request-URL). Te bevestigen via DevTools/API-calls map. Code gebruikt voorlopig `transaction.getTransactions`.
- **Belangrijke modelleerkeuze (open):** in de voorbeelddata zijn alle steel-trades VERKOPEN van fabrieksgoederen (geen aankopen). Met avg cost 0 = volledige omzet als winst → overschat echte winst. Beslissen: fabrieksgoederen als pure winst tellen, of een productiekostprijs toekennen (bv. via openingsbalans openAvgCost en/of productie-inflows modelleren).

**Waardering via ORDER BOOK — REGEL VASTGESTELD:** ✅
- **Voorraad waarderen (unrealized):** **hoogste buy order** = best bid = "sell-nu"-prijs.
- **Koopreferentie:** **laagste sell order** = best ask = "koop-nu"-prijs.
- NIET de losse `itemTrading.getPrices`-waarde gebruiken.
- Endpoint nog te verifiëren bij implementatie: orders/offers per item (best bid + best ask), tier bepalen.

**Fabrieken — PUBLIEK:** `company.getCompanies {userId, perPage:100}`, `company.getById` (`itemCode`, `disabledAt` null=actief), `company.getProductionBonus`.
**Werknemers — API-TOKEN, batch-POST:** `worker.getWorkers {companyId}` (wage, fidelity). Worker-cap globaal = `4 + 2*management.level`.
**Wealth (indicator) — PUBLIEK:** `user.getUserLite {userId}` → `rankings.userWealth.value`.

**Recepten (latere craft-fase):** `steel<-10 iron`, `lightAmmo<-1 lead`, `ammo<-4 lead`, `heavyAmmo<-16 lead`, `bread<-10 grain`, `concrete<-10 limestone`, `oil<-1 petroleum`, `steak<-1 livestock`, `cookedFish<-1 fish`, `cocain<-200 coca`. Raw: iron, lead, coca, fish, livestock, grain, petroleum, limestone.

## 8. Datamodel + winstberekening
- **InventorySnapshot** (openingsbalans): `{ timestamp, cash, items:[{itemCode, qty, openAvgCost}] }`.
- **Trade** (uit API): `{ id, timestamp, side:buy|sell, itemCode, qty, pricePerUnit, total, fee? }`.
- **Winstmethode: GEMIDDELDE AANKOOPPRIJS (gewogen/moving average).** ✅
  - Buy: `newAvg = (qty*avg + buyQty*buyPrice) / (qty+buyQty)`; qty += buyQty.
  - Sell: `realizedPnL += sellQty * (sellPrice − avg)`; qty −= sellQty (avg blijft).
- **Unrealized P&L** = resterende qty × best bid (hoogste buy order) − (qty × avg). ✅

## 9. Tech stack — VASTGESTELD ✅
**Taal:** Python (leerproject; VS Code als editor).

```
┌─────────────────────────────────────────────────────┐
│  Frontend  │  Gewone HTML + CSS + JS (geen React)   │
│            │  Praat via fetch() met de backend API  │
├─────────────────────────────────────────────────────┤
│  Backend   │  Python + FastAPI                       │
│            │  - Haalt trades op uit WarEra API      │
│            │  - Berekent P&L (moving average)       │
│            │  - Serveert JSON-endpoints aan de UI   │
│            │  - Bewaart WARERA_API_KEY als .env     │
├─────────────────────────────────────────────────────┤
│  Database  │  SQLite (lokaal bestand, via Python    │
│            │  standaardlib of SQLAlchemy)            │
├─────────────────────────────────────────────────────┤
│  Hosting   │  Render.com of Railway.app             │
│            │  - Free tier, push Python-code         │
│            │  - API_KEY als omgevingsvariabele      │
│            │  - SQLite-bestand meehossen of         │
│            │    upgraden naar gratis Postgres later │
└─────────────────────────────────────────────────────┘
```

**Waarom deze keuzes:**
- **FastAPI** — moderne Python, automatische /docs UI, leerzaam, snel op te zetten.
- **SQLite** — geen externe database nodig; standaard in Python; prima voor persoonlijk gebruik.
- **Render/Railway** — gratis tier, werkt met Python out-of-the-box, omgevingsvariabelen voor secrets.
- **Geen React** — HTML/JS is makkelijker te leren als je tegelijk Python aan het leren bent.

**Lokale ontwikkelomgeving (VS Code):**
```
pip install fastapi uvicorn httpx python-dotenv jinja2 pytest
uvicorn main:app --reload   # lokaal draaien op http://localhost:8000
```

## 10. Beslissingen (decision log)
| Datum | Beslissing | Reden |
|-------|-----------|-------|
| 2026-06-13 | Project + memory aangemaakt | Centraal overzicht |
| 2026-06-13 | Hoofddoel = winst uit traden (craften later) | Belangrijkste behoefte nu |
| 2026-06-13 | Eindproduct = cross-device website, data server-side | Sync tussen apparaten |
| 2026-06-13 | Databron = WarEra tRPC API (api2), POST | Geverifieerde reference |
| 2026-06-13 | Secrets nooit in frontend → server-side (.env / hosting secret) | Key/JWT-veiligheid |
| 2026-06-13 | MVP = handmatige snapshot (openingsbalans) | Simpele, betrouwbare start |
| 2026-06-13 | API-key alleen server-side/.env; aanrader: roteren | Key in chat geweest |
| 2026-06-13 | Trades uit transaction-endpoint (userId) — BEVESTIGD | Werkt volgens gebruiker |
| 2026-06-13 | Winstmethode = gemiddelde aankoopprijs (moving average) | Fungibel, simpel |
| 2026-06-13 | Waardering = best bid (voorraad) / best ask (koopref.) | Realistische uitvoerbare prijs |
| 2026-06-13 | Website openbaar, geen login | Bewust; geen gevoelige data zichtbaar |
| 2026-06-13 | **Tech stack = Python + FastAPI + SQLite + HTML/JS + Render/Railway** | Leerproject Python, gratis, simpel |
| 2026-06-13 | 3-agent brainstorm → 8-stappen roadmap vastgesteld | Twee brainstormers (backend + UX) + referee voor eindbeslissing |
| 2026-06-13 | `raw_json` altijd opslaan in de `trades`-tabel | Source-of-truth; parser kan opnieuw draaien op ruwe data |
| 2026-06-13 | Deduplicatie via `id TEXT PRIMARY KEY` + `INSERT OR REPLACE` | Al aanwezig in schema; bevestigd correct |
| 2026-06-13 | Fees: geen fee-veld in API-response → `WARERA_FEE_RATE` in `.env` (nu 0.0) | Instellen zodra tarief WarEra bekend is |
| 2026-06-13 | `pnl_history`-tabel: dagelijkse P&L-snapshot per item na elke sync | Trenddata; maakt tool beter dan spreadsheet |
| 2026-06-13 | Auto-sync elke 15 min via FastAPI `lifespan` background task | Zero-friction dagelijks gebruik |
| 2026-06-13 | Dashboard op `localhost` — geen auth, geen Docker, geen hosting (nu) | Persoonlijke tool; deployen is later stap |
| 2026-06-13 | Negatieve voorraad bij `apply_sell` is toegestaan + stderr-waarschuwing | Fabrieksgoederen; bewuste keuze, niet meer stil |
| 2026-06-14 | **3-agent sessie (2 brainstormers + scheidsrechter) → eindplan opmerkingen-ronde 2** | Gebruiker vroeg expliciet om deze aanpak |
| 2026-06-14 | **P&L-model = HYBRIDE** (A gekozen, B's lot-grootboek afgewezen) | FIFO alleen voor zuivere trading-winst; moving-average blijft voor voorraad. B's herontwerp (2 tabellen, 6 call-sites) te risicovol voor leerproject; totaalverschil cosmetisch |
| 2026-06-14 | Trading-P&L = puur markt buy↔sell (FIFO). Fabrieksverkopen NIET als trading-winst | Gebruikerswens "wat heb ik geflipt". +kolom `positions.trading_realized_pnl`, FIFO-lots in geheugen |
| 2026-06-14 | Productiekostprijs fabrieksgoed = markt-input-waarde (`input_consumed × avg_cost input`), NIET 0 | Gebruiker wil "fabriek @ productieprijs" in portfoliowaarde; apart van trading-winst gerapporteerd |
| 2026-06-14 | **Orders = handmatige invoer + auto top-100 als aanvulling** | `tradingOrder.getMyOrders`/`inventory.getById`/`asset.getUserAssets`/`user.getMe` ALLE 403 op API-token (session-cookie only). `getTopOrders` max top-100/item → lager-geprijsde orders onzichtbaar. Hard geverifieerd 2026-06-14 |
| 2026-06-14 | `open_orders` +kolom `source` ('api'\|'manual'); sync wist alleen `source='api'` | Anders wist auto-sync de handmatige orders |
| 2026-06-14 | Drift = snapshot+mutaties (huidige rebuild) + uitsplitsing per `side`; reset via nieuwe snapshot | Exacte inventaris kan NIET via public API (geverifieerd) |
| 2026-06-14 | Productie-tab worker-venster default `days 1→7` | Workers misten door tijdvenster (alleen vandaag), niet door ID-bug (guard bestaat al) |
| 2026-06-14 | **Feedbackronde 2 (opmerkingen.txt): ledger = Optie A (on-the-fly `GROUP BY side` query), GEEN `inventory_ledger`-tabel** | Alle mutaties staan al in `trades` met `side`; nieuwe tabel = variant van afgewezen lot-grootboek; simpeler + leerzamer |
| 2026-06-14 | Overzicht = 3 aparte tabellen (Trading geflipt / Portfolio-voorraad / Gekocht-verkocht periode); gemengde kostprijs = 1 getal + tooltip | Single-purpose tabellen leesbaarder dan 1 brede met herkomst-kolom; gesplitste kostprijs nog niet betrouwbaar genoeg als harde kolom |
| 2026-06-14 | FIFO trading-winst = aparte in-memory berekening NAAST `rebuild_positions` (moving-average blijft voorraadmotor) | Bevestigt hybride-besluit; lost negatieve-avg-bug op; verkoop boven gekochte lots = fabrieksverkoop, geen trading-winst |
| 2026-06-14 | Productie-grafiekklacht = net-output **badge** (geen Chart.js); worker-issue = PP-match (buyerId vs worker.user_id), niet `since=None` | Geverifieerd in code; eerst onderzoeks-spike 1 bedrijf vóór worker-fix |
| 2026-06-14 | Handmatige orders = "wis & herplak hele set" textarea → `POST /api/orders/manual`, geen per-regel CRUD | Sluit aan op snapshot-formulier; veel minder UI-werk; `open_orders.source`-kolom moet alsnog gemigreerd (was niet doorgevoerd) |
| 2026-06-14 | Drift-breakdown via on-the-fly query + uitklap per rij (mobiel) | Data (alle `side`-mutaties incl. fabrieksverbruik) is er al; uitklap houdt cross-device leesbaar |

## 11. Roadmap / TODO
- [x] Python-project opgezet in VS Code (venv, FastAPI, SQLite) — server draait
- [x] Transactieschema ontdekt + parser werkend op echte data
- [x] Import-keten werkt: JSON → parse → SQLite → posities + realized winst
- [x] Live API-call werkt: endpoint `transaction.getPaginatedTransactions`, 4481 trades opgehaald
- [x] `raw_json` opslaan + qty=0-guard in parser
- [x] P&L engine gehard (negatieve voorraad waarschuwing, qty=0 guard)
- [x] Unit tests P&L engine — `tests/test_pnl.py` (12 tests)
- [x] Fee-ondersteuning via `WARERA_FEE_RATE` in `.env`
- [x] API-routes: `/api/trades`, `/api/positions`, `/api/pnl/summary`, `/api/pnl/timeline`, `/api/sync`, `/api/snapshot`
- [x] `pnl_history`-tabel + dagelijkse upsert na elke sync
- [x] Dark-mode dashboard op `/` — KPI-kaarten, posities-tabel, sync-knop
- [x] Auto-sync elke 15 min (FastAPI lifespan background task)
- [x] Openingsbalans invoeren via formulier op dashboard + `POST /api/snapshot`
- [ ] **`WARERA_FEE_RATE` invullen** zodra tarief in WarEra is geverifieerd
- [ ] **Berekening verfijnen** — beginvoorraad + fabrieksproductie meenemen (openingsbalans invullen lost dit grotendeels op)
- [ ] Beslissing productiekosten fabrieksgoederen (§12.2)
- [ ] Order-book waardering (best bid/ask) voor unrealized P&L in dashboard
- [ ] Prijzen ophalen via API → unrealized P&L live tonen per positie
- [ ] Deployen (GitHub → Render/Railway)
- [ ] Later: craft-winst (itemMarket-verkoop vs. craftItem-kosten)

### Bevindingen na eerste live sync (2026-06-13)
- Endpoint: `transaction.getPaginatedTransactions`, params: `userId`, `cursor`, `limit`, optioneel `transactionType` (we filteren op `"trading"`). 4481 trades.
- **Negatieve voorraden** (bv. steel -34772, concrete -12672): goederen komen uit fabrieken, niet van de markt gekocht → verkopen zonder inkoop. "Winst" = grotendeels pure omzet.
- **Negatieve gemiddelde kostprijzen** (bv. scraps -1,29, ammo -0,80): ontstaan doordat de voorraad door nul heen schiet (negatief↔positief). Moving average is niet betrouwbaar bij negatieve posities.
- **Oorzaak = ontbrekende beginvoorraad + fabrieksproductie.** Oplossingsrichting: (a) openingsbalans invoeren met realistische beginhoeveelheden/kostprijs, en (b) fabrieksproductie als "inflow tegen productiekostprijs" meenemen, of bewust kiezen fabrieksgoederen als ~0 kostprijs te behandelen.
- Eerste ruwe totaal realized: 21.875,64 (nog niet betrouwbaar tot bovenstaande is opgelost).

## 12. Openstaande vragen
1. ~~**Procedurenaam transaction-endpoint**~~ — ✅ **Opgelost:** `transaction.getPaginatedTransactions` (bevestigd via live sync, 4481 trades).
2. **Productiekosten:** verkoop van fabrieksgoederen als pure winst tellen, of productiekostprijs toekennen? (Openingsbalans invullen met `openAvgCost` is de tussenoplossing.)
3. **Orders/offers-endpoint:** procedurenaam + tier voor best bid/ask (nodig voor unrealized P&L in dashboard).
4. **`WARERA_FEE_RATE`:** wat is het exacte commissie-percentage van de WarEra-marktplaats? Instellen in `.env` zodra bekend.

## 13. Projectstructuur (huidige staat)

```
warera-trade-tracker/
├── backend/
│   ├── main.py                  ← FastAPI app + lifespan auto-sync (15 min)
│   ├── config.py                ← .env laden incl. WARERA_FEE_RATE
│   ├── api/
│   │   ├── trades.py            ← GET /api/trades (paginering + filters)
│   │   ├── positions.py         ← GET /api/positions + /positions/drift
│   │   ├── pnl.py               ← GET /api/pnl/summary + /timeline
│   │   ├── sync.py              ← POST /api/sync
│   │   ├── snapshot.py          ← POST/GET /api/snapshot
│   │   ├── orders.py            ← GET /api/orders
│   │   ├── companies.py         ← GET /api/companies (production + net_output)
│   │   ├── craft.py             ← GET /api/craft + /craft/recipes
│   │   ├── consume.py           ← GET/POST/DELETE /api/consume
│   │   └── production.py        ← GET/POST/DELETE /api/production
│   ├── db/
│   │   └── database.py          ← Schema: trades, positions, pnl_history, inventory_snapshot,
│   │                              snapshot_items, market_prices, craft_events, equipment_trades,
│   │                              open_orders, drift_inventory
│   ├── services/
│   │   ├── warera_client.py     ← tRPC POST/GET helper
│   │   ├── trade_service.py     ← fetch + parse (incl. raw_json, fee, qty=0 guard)
│   │   ├── pnl.py               ← moving average engine (apply_buy, apply_sell, rebuild_positions)
│   │   ├── market_service.py    ← marktprijzen ophalen + cachen
│   │   ├── order_service.py     ← open orders (api top-100 + handmatig)
│   │   ├── company_service.py   ← fabrieken (getCompanies/getById/productionBonus)
│   │   └── production_service.py← AE- + worker-PP-berekening, recepten
│   └── scripts/
│       ├── import_json.py       ← Offline JSON import + save_pnl_history
│       └── sync_live.py         ← Live API sync (CLI)
├── frontend/
│   ├── templates/dashboard.html ← Single-page dark-mode dashboard (4 tabs)
│   └── static/
│       ├── css/style.css
│       └── js/dashboard.js
├── tests/
│   └── test_pnl.py              ← 12 unit tests voor P&L engine
├── sample_data/                 ← 3 JSON-bestanden (trading_steel, craftitem, itemmarket)
├── .env                         ← Secrets (niet in git)
├── .gitignore
├── README.md
├── PROJECT_MEMORY.md            ← dit bestand (levend projectgeheugen)
├── requirements.txt
├── venv/                        ← Windows venv (python.exe)
└── warera.db                    ← SQLite database
```

> Let op: er is óók een `backend/warera.db` (verouderd, 40 KB) naast de actieve root-`warera.db`.

**Starten:** vanuit `backend/`: `venv/Scripts/python.exe -m uvicorn main:app --host 0.0.0.0 --port 8080`. Dashboard op http://localhost:8080/
**Tests:** `pytest tests/test_pnl.py` vanuit projectroot.

## 14. Notities & bronnen
- Spel: https://app.warera.io
- OpenAPI: https://api2.warera.io/openapi.json | Docs: https://api2.warera.io/docs/
- API base: https://api2.warera.io/trpc/ (POST; ook GET ?input=)
- Gateway (transactiedata): https://gateway.warerastats.io/trpc/
- Reference (geüpload): WarEra-API-Reference.txt
- Wiki: https://warera.wiki
- FastAPI docs: https://fastapi.tiangolo.com
- Render: https://render.com | Railway: https://railway.app

## 15. Feedbackronde gebruiker (2026-06-14) — `opmerkingen.txt`
Bron: `D:\Claude informatie\opmerkingen.txt`. Aanpak: 2 brainstorm-subagents + scheidsrechter (zoals eerder).

**1. Overzicht**
- Alle prijzen 3 decimalen — **NOOIT** afronden naar 2. (bevestigt bestaande regel; controleren of overal toegepast)
- Twijfel of gemiddelde kostprijs / P&L klopt — herberekenen/verifiëren.
- Wens: tabel "gekocht deze [periode] / verkocht deze [periode] per product".
- Overzicht wordt vervuild door niet-trading flows. Te scheiden inflows/outflows:
  - inflow: nieuwe producten uit **buy orders** + uit **fabrieken**
  - outflow: producten weg via **sell orders** + via **crafting**
- Kernwens trading: alleen "wat heb ik geflipt" = ingekocht↔verkocht, bij voorkeur **FIFO**.
- Portfolio-'voorraad' = optelling: X gekocht @ Y prijs + X uit fabrieken @ Y productieprijs → gemiddelde kosten per product. (sluit aan op hybride P&L-besluit §10 14-jun)

**2. Productie**
- Workers worden niet goed meegenomen in output-bepaling. Grafiek toont "iron" i.p.v. **aantal producten per dag** (eenheid/label fout).

**3. Orders** — handmatige actuele in-game data (referentie om auto-sync tegen te checken):
- Buy: 4k scrap @0.2 · 100 livestock @1.45 · 200 staal @1 · 3k scrap @0.201 · 6k limestone @0.08
- Sell: 31 case1 @3.5 · 2.5k lead @0.081 · 3.2k lead @0.082 · 2k iron @0.083 · 12k iron @0.082

**4. Voorraadtelling**
- Grote drift al ontstaan. Gewenste methode: snapshot van gisteren @tijd + alle mutaties sindsdien bijhouden: inflow fabrieken + buy orders; outflow sell orders + crafting; **verbruik door fabrieken** (bijv. iron → staal).

### Eindbesluit scheidsrechter (2026-06-14)
Geverifieerd tegen code. Gekozen lijn: **eenvoud > architectonisch puurst** (leerproject).

**Architectuurknoop — Ledger = Optie A (on-the-fly query), GEEN nieuwe tabel.**
Alle mutaties staan al als `trades`-rijen met `side` (buy/sell/production/craft_consume/production_consume/craft_output). Stroomscheiding én drift-breakdown = `GROUP BY side` op `trades` sinds snapshot-timestamp. `inventory_ledger`-tabel (Optie B) afgewezen — variant van het op 14-jun al verworpen lot-grootboek.

**1. Overzicht**
- Quantities blijven **1 decimaal** (`fmtQty`); productie-output is fractioneel. Prijzen al 3 decimalen (frontend `fmt()`).
- **3 aparte tabellen** (geen brede tabel met herkomst-kolom): A=Trading geflipt (gekocht/verkocht qty, gem in/out, FIFO-winst) · B=Portfolio-voorraad (qty, gemengde kostprijs = 1 getal + tooltip met markt/fabriek-split, marktprijs, boekwaarde) · C=Gekocht/verkocht deze periode (pure SQL, `GET /api/trades/flow?days=N`).
- **FIFO trading-winst** = aparte in-memory berekening NAAST `rebuild_positions` (die blijft moving-average). Verkoop boven gekochte lots = fabrieksverkoop, telt NIET als trading-winst. Lost ook de negatieve-avg-bug (§11) op.

**2. Productie**
- Geen Chart.js; "iron" is een net-output-**badge** → fix naar tweeregelig `<item>` + `+X stuks/dag`.
- Worker-output: echte oorzaak is NIET `since=None` (dashboard stuurt altijd `since`), maar de worker-PP-**match** (`buyerId` wage-tx vs `worker.user_id`). → kleine **onderzoeks-spike** (1 bedrijf narekenen) vóór fix.
- Worker-venster default **days 1→7** (§10-besluit was nog niet doorgevoerd).

**3. Orders**
- `open_orders` **mist nog de `source`-kolom** (§10-besluit niet geïmplementeerd!) → migratie `ADD COLUMN source TEXT DEFAULT 'api'`; `save_open_orders` → `DELETE WHERE source='api'` (niet alles wissen).
- Handmatige invoer = **"wis & herplak hele set"** textarea → `POST /api/orders/manual` (geen per-regel CRUD). Sluit aan op snapshot-formulier-patroon.
- `source` exposen in `orders.py` + bron-badge in UI.

**4. Voorraadtelling (drift)**
- Drift-breakdown via on-the-fly `GROUP BY side`-query: `Snapshot + Productie + Buy − Sell − Crafting/verbruik = Verwacht | Geteld | Drift`. Fabrieksverbruik = `production_consume`/`craft_consume` (data is er al).
- **Uitklap per rij** (mobiel), niet permanent brede tabel. Snapshot-tijdstip in header + drift-richting in mensentaal.

### Uitvoeringsplan (3 fasen)
**Fase 1 — quick-win bugfixes (klein, onafhankelijk):**
1. `companies.py` r.95 `round(v,2)` verwijderen.
2. `open_orders.source`-migratie + `save_open_orders` → `DELETE WHERE source='api'` (blokkeert 7).
3. Productie-badge tweeregelig + label-fix.
4. Worker-venster default → 7 dagen.
5. Worker-PP-match onderzoeks-spike (buyerId vs user_id).

**Fase 2 — orders compleet (na 2):**
6. `source` exposen in `orders.py` + bron-badge.
7. Handmatige order-invoer textarea + `POST /api/orders/manual` (wis & herplak).

**Fase 3 — overzicht & drift (grotere features):**
8. `GET /api/trades/flow` + Tabel C (pure SQL).
9. FIFO trading-winst + Tabel A.
10. Drift-breakdown (deelt aggregatie-logica met 8) + uitklaptabel.
11. Tabel B portfolio-voorraad + gemengde-kostprijs-tooltip.

**Bewust NIET nu:** `inventory_ledger`-tabel, echte Chart.js bar-chart, per-regel order-CRUD, gesplitste kostprijs-kolommen, herontwerp `rebuild_positions`.

### Uitvoering — ALLE 3 FASEN GEBOUWD (2026-06-14)
Alle 11 punten geïmplementeerd en lokaal getest (test-server poort 8099, endpoints geverifieerd tegen echte `warera.db`).

**Nieuwe/aangepaste backend:**
- `api/companies.py`: `round(v,2)` weg uit net_output; worker-venster default `days=7`.
- `db/database.py`: `open_orders.source` kolom (init + migratie 4); `services`-diagnostiek.
- `scripts/import_json.py`: `save_open_orders` wist alleen `source='api'`.
- `api/orders.py`: `source` in `OpenOrder`; nieuw `POST /api/orders/manual` (wis & herplak `source='manual'`).
- `services/production_service.py`: stderr-diagnostiek worker-ID vs wage-buyerId match.
- `api/trades.py`: nieuw `GET /api/trades/flow?days=N` (pure SQL, side IN buy/sell).
- `services/pnl.py`: nieuw `compute_fifo_trading()` (FIFO, fabrieksverkoop apart als `factory_sold_qty`).
- `api/pnl.py`: nieuw `GET /api/pnl/trading` (FIFO trading-winst per item + totaal).
- `api/positions.py`: nieuw `GET /api/positions/mutations` (GROUP BY side sinds snapshot → expected_qty breakdown).

**Frontend (`dashboard.html` + `dashboard.js`):**
- Overzicht: Tabel A "Trading (geflipt)" (FIFO + totaal), Tabel C "Gekocht/verkocht" (periode-gevoelig), Portfolio-voorraad met Boekwaarde-kolom + herkomst-tooltip op kostprijs. Tabel A/C herladen bij periode-wissel + sync.
- Productie: badge-eenheid "stuks/dag"; tab vraagt `days=7`.
- Orders: bron-badge (✎ = handmatig); uitklap-formulier "Orders handmatig invoeren" (`side item qty prijs`).
- Voorraadtelling: drift-stap-2 met snapshot-tijdstip + uitklapbare mutatie-breakdown per rij + drift-richting-tooltip.

**Geverifieerd live:** trading FIFO (iron pnl ~315, factory_sold apart), flow, mutations (expected_qty), orders source, manual POST wis&herplak. **Migratie `source` is uitgevoerd op de echte DB.**

**Let op gebruiker:** de draaiende server (poort 8000) gebruikt nog de OUDE code — herstart nodig om wijzigingen te zien. Bekende openstaande: worker-PP-match (diagnostiek toegevoegd, echte fix wacht op API-up + log-inspectie).

> Server op poort 8000 is herstart met de nieuwe code (oude Windows `python.exe` PID via `taskkill` gestopt; vers gestart, dashboard bevat trading-/flow-table).

## 16. Reviewronde (2026-06-14) — 3 reviewers + scheidsrechter → actielijst
Aanpak: 3 kritische subagents (product/correctheid · automatisering · informatie/UX) + scheidsrechter die knopen hakt. Alle claims geverifieerd in code.

**4 ECHTE bugs bevestigd:**
1. `compute_fifo_trading` negeert openingsbalans (lege lots) → FIFO trading-winst onderschat zodra snapshot ingevuld. **Ondermijnt de héro-feature.**
2. Production-output geboekt @ `price_per_unit=0.0` (`save_production_trades`) + `rebuild_positions` doet bij `production` alleen `qty +=` → fabrieksvoorraad boekwaarde 0, avg_cost verwatert. Het 14-jun-besluit "fabriek @ productieprijs" is dus NIET uitgevoerd.
3. `roi_pct` = all-time MA-winst / huidige boekwaarde = betekenisloos/misleidend.
4. `book_value` (filtert avg_cost>0) vs `unrealized_total` (geen guard) → KPI's sluiten niet aan.
Plus: autosync-loop (`main.py`) dupliceert de keten met één bare except — drift t.o.v. `sync.py`'s nette per-stap afhandeling.

**Gehakte knopen:** héro-KPI = FIFO trading-winst ("wat heb ik geflipt"); MA-getal blijft maar gelabeld "Bruto gerealiseerd (incl. fabrieksverkoop)". `roi_pct` WEG (niet herdefiniëren). Aggregatie van 3 bronnen NIET delen → discrepantie tónen. Veel UX-features = later.

### Actielijst
**Nu (correctheid/bugs):**
1. FIFO seeden met snapshot-lots (`open_avg_cost`) — middel
2. Production-output @ productiekostprijs (`input_consumed × avg_cost(input)`) i.p.v. 0; `production` via `apply_buy` — middel
3. `roi_pct` verwijderen (model + UI) — klein
4. Eén guard voor `book_value` & `unrealized_total` (zelfde positieset) — klein
5. Héro-KPI = FIFO; MA-getal herlabelen — klein
6. Autosync & `/api/sync` delen één functie (per-stap foutafhandeling) — middel
7. ~~`WARERA_FEE_RATE` invullen~~ — **VERVALLEN:** gebruiker bevestigt 2026-06-14 dat er voor **producten GEEN tax/fee** bestaat (mogelijk in de toekomst wel). `WARERA_FEE_RATE=0.0` is dus correct; fee-veld behouden voor toekomst.

**Daarna (waarde):**
8. `sync_status` + `/api/sync/status` + UI-badge — middel
9. Drift-badge in header ("⚠ N items drift" → naar tab) — klein
10. Discrepantie `expected_qty` vs `positions.qty` tonen i.p.v. verbergen — klein
11. Echo na handmatige order-opslag (geparste set terug) — klein
12. Worker-PP-match fixen na log-inspectie; tot dan productie als "schatting" labelen — middel
13. Scope expliciet in tabelkoppen A (all-time) / C (periode) — klein
14. Periode-filter `date(timestamp) >= ?` i.p.v. date-string — klein

**Later/optioneel:** marktprijs apart/vaker (15) · orders-fetch beperken tot items met historie (16) · Marge%-kolom (17) · Slechtste item + ▲/▼ delta (18) · Tabel C als `<details>` (19) · open exposure op Overzicht (20) · prijsalert sell<bid/buy>ask (21) · productie "Waarde/dag €" (22) · snapshot voorinvullen met expected_qty (23) · mobiel kolommen verbergen <600px (24) · win-per-product bar-chart + sparkline (25) · drift-drempel-flag na sync (26) · timeouts config + health-ping bij hosting (27).

**Bewust NIET:** aggregatie 3 bronnen herarchitecteren · roi_pct herdefiniëren · per-regel order-CRUD · auto-afgeleide fee · getMyOrders/inventory via API (403 session-only) · `inventory_ledger`/rebuild-herontwerp.

## 17. Uitvoering actielijst "Nu" (correctheid/bugs) — KLAAR (2026-06-14)
Alle 6 "Nu"-items uit §16 geïmplementeerd en geverifieerd (17/17 logica-checks; lokale rebuild op echte DB).

1. **FIFO seeden met snapshot-lots** — `compute_fifo_trading(trades, snapshot_items=None)` seedt de openingsbalans als oudste FIFO-lots (kostbasis `open_avg_cost`). Snapshot-lots tellen NIET in `bought_qty` (blijft "markt gekocht"). `/api/pnl/trading` laadt nu `load_snapshot_items()` en geeft die mee. Effect: verkoop van opening-voorraad telt als trading-winst i.p.v. fabrieksverkoop.
2. **Productie-output @ productiekostprijs** — `rebuild_positions` boekt `side='production'` nu via `apply_buy` tegen `recipe.input_qty × avg_cost(input)` (PRODUCTION_RECIPES import in `pnl.py`). Grondstof zonder commodity-input → kost 0 (arbeid/PP niet als commodity-kost bijgehouden). Voorheen alleen `qty +=` → avg_cost verwaterde. Na rebuild: steel avg=1.430, ammo=0.624, concrete=0.948 (waren ~0).
3. **roi_pct verwijderd** — uit `PnlSummary` model, berekening (`api/pnl.py`) én frontend (KPI-tegel + JS-blok weg).
4. **Eén guard book_value & unrealized_total** — beide nu over dezelfde positieset (alle open posities qty>0) in één loop. Posities zonder marktprijs dragen 0 bij aan unrealized maar tellen wél in book_value.
5. **Hero-KPI = FIFO trading-winst** — nieuwe accent-tegel "Trading-winst (geflipt)" (`pnl-trading`, gevuld vanuit `loadTrading`/`total_trading_pnl`, all-time). MA-getal herlabeld naar "Bruto gerealiseerd {periode}" met tooltip "incl. fabrieksverkoop". ROI-tegel vervangen.
6. **Autosync & /api/sync delen `run_sync()`** — keten verplaatst naar `api/sync.py::run_sync()` met PER-STAP foutafhandeling (transactie-fetch kritiek → `fetch_ok=False`; rest faalt zacht in `errors{}`). POST endpoint → 502 bij `not fetch_ok`. Autosync-loop (`main.py`) roept `run_sync` via `asyncio.to_thread` aan; bare-except weg.

**Geverifieerd:** standalone logica-checks (snapshot-FIFO 3 scenario's, productie-meng/grondstof, kern-engine) + lokale rebuild op echte `warera.db` (42 post-snapshot trades, 12 posities, FIFO-hero totaal 824.77). 0 sell-pnl records bevestigt nog steeds: géén markt-sells ná snapshot (P&L-chart blijft leeg tot eerste verkoop).

**Let op:** draaiende server (indien gestart) heeft herstart nodig voor de nieuwe code. Item 7 (fee) vervallen — producten hebben geen tax/fee. Restant §16 (items 8-14 "Daarna" + "Later") nog open.

## 18. Crafting / Equipment-P&L — GEBOUWD (2026-06-14)
Gescheiden P&L voor gecrafte/verhandelde equipment, los van commodity-P&L.

### Data-realiteit (kritieke bevinding)
- Equipment = unieke items met `code` (armor = type+rarity-cijfer bv. `boots4`; weapons = vaste code), `skills` (stats), `state` (durability).
- **item_id is NIET stabiel bij verkoop**: 0/150 verkopen matchen een craft/koop op item_id (id verandert bij verkoop; veel verkopen komen van vóór de historie). item_id is wél stabiel craft/koop→dismantle (145/248 crafts, 50/64 buys gedismantled).
- **Oplossing (door gebruiker voorgesteld):** matchen op genormaliseerde **(code + stats)**-sleutel. Validatie: 86/150 verkopen matchen zo een acquisitie. `lastAcquisitionAt` op verkocht item ≈ craft-tijd bevestigt dit.

### Rarity-mapping (door gebruiker bevestigd)
- 1=common, 2=uncommon, 3=rare, 4=epic, 5=legendary, 6=mythic.
- Armor: cijfer in code. Weapons: knife=1, gun=2, rifle=3, sniper=4, tank=5, **jet=6 (mythic)**.

### Tax
- **Equipment market-tax = 1%** op verkoop (`EQUIPMENT_TAX_RATE` in config, `.env`-override `EQUIPMENT_MARKET_TAX_RATE`). Law-changeable. Producten/commodities hebben GÉÉN tax (`WARERA_FEE_RATE=0.0`).

### Recepten
- `GEAR_RECIPES` per rarity (scraps+steel). **Scraps gelijk; gerichte craft (type kiezen) = DUBBEL staal** t.o.v. random craft. Werkelijke craft-kosten komen uit de `craft_consume`-trades (echte data), recepten zijn voor de planner.

### Engine — `services/equipment.py::compute_equipment_pnl()`
- FIFO per (code,stats)-sleutel over craft- en koop-lots (chronologisch).
- **Verkoop** (netto = bruto×(1−tax)) trekt oudste lot af → gerealiseerd, getagd `craft` of `flip` (koop). Geen lot → **extern** (geen kostbasis; alleen netto opbrengst getoond).
- **Dismantle** consumeert een lot zonder equipment-P&L (scraps-recovery zit al in commodity-kant — geen dubbeltelling).
- **Bezit** = resterende lots tegen kostprijs (craft = ingrediënten, koop = aankoopprijs); unrealized = 0 tot verkoop (keuze gebruiker: waardeer tegen kostprijs).
- Resultaten op echte DB: **craft-winst +1119.96 · flip-winst −59.49 · 69 gematcht · 81 extern (netto €1644) · bezit 33 st (€112.76)**.

### Schema/parsing/sync
- DB-migratie 5+6: `stats TEXT` op `craft_events` en `equipment_trades`. `equipment_trades.side` accepteert nu ook `'dismantle'`.
- `trade_service.parse_transactions`: legt `stats` vast bij craft+itemMarket; dismantleItem schrijft nu ÓÓK een equipment-dispositie (`side='dismantle'`, id `dis_<txid>`) náást de scraps-productie.
- `save_craft_events`/`save_equipment_trades` persisteren `stats`. Run_sync ongewijzigd qua keten — pikt het automatisch op.
- **Backfill uitgevoerd** op echte DB: 214 equipment-stats, 248 craft-stats, 933 dismantle-disposities ingevoegd uit bestaande raw_json (geen API nodig).

### API & frontend
- Nieuw `api/equipment.py`: `GET /api/equipment/summary` · `/pnl` (per type) · `/recipes` (random+gericht). Geregistreerd in main.py.
- Oude `/api/craft` is **verouderd** (item_id-matching werkt niet) maar blijft geregistreerd; frontend gebruikt alleen `/api/equipment`.
- Nieuwe **"Crafting"-tab** (tussen Productie en Orders): sub-KPI's (craft/flip/totaal/extern/bezit), P&L-tabel per type, recept-planner (random vs gericht staal + kostprijs). Lazy-load, reset bij sync.

**Nog open/optioneel:** externe verkopen (81) hebben geen kostbasis — eventueel een equipment-openingsbalans toevoegen. Recept-planner toont alleen kostprijs, geen verwachte verkoopwaarde (stats-afhankelijk, lastig).

## 19. Subagent-reviewronde → Fase 0-3 doorgevoerd (2026-06-14)
Aanpak (op verzoek gebruiker): 6 brainstorm-subagents (2× kritische review, 2× nieuwe features, 2× UI) + 1 synthese-agent die knopen hakte. Alle claims code-gegrond geverifieerd. Daarna Fase 0-3 gebouwd.

**Gebruikersbeslissingen:** hout=1 PP & papier=1 PP+1 hout (code was 10/10 — gecorrigeerd); rest receptentabel klopt; P&L op één snapshot-basis (Optie A); scope = alles (Fase 0-3).

### FASE 0 — Bugfixes
- **A1**: `import_json.main()` unpackte `parse_transactions()` (3-tuple) als 1 lijst → gefixt (offline-import schreef onzin).
- **A4 (kern "P&L klopt niet")**: dubbele realized_pnl-schrijfactie verwijderd. `run_full_history_pnl()` weg uit keten; `save_trade_pnl()` is nu "clear-then-write" → één consistente snapshot-basis. Pre-snapshot verkopen tonen geen verzonnen fabriek@0-winst meer.
- **A5**: `apply_buy` guard tegen negatieve voorraad (kostbasis = aankoopprijs i.p.v. middelen met negatieve qty) → geen negatieve avg_cost meer.
- **E1**: KPI-grid `repeat(5,1fr)`→`auto-fit/minmax` (6 tegels pasten niet). **E9**: productie-foutpad colspan 5→7. **P5**: stale `backend/warera.db` → `.stale.bak`.
- **Recept**: wood pp 10→1; paper pp 10→1 + input_qty 10→1.

### FASE 1 — Periode-gevoeligheid + P&L-vertrouwen
- **M1/F1**: `/api/pnl/trading?days=N` periode-gevoelig; periodeknop (dag/week/maand/all) bedraadt nu óók de hero-flip. `compute_fifo_trading(trades, snapshot, period_start)`.
- **A3**: FIFO boekt nu verbruik af (craft_consume/production_consume/battle/upgrade) zodat lots niet ten onrechte tegen latere verkopen matchen. Fabrieksoutput wordt geen koop-lot.
- **Beslissing**: trading-FIFO gebruikt VOLLEDIGE markthistorie, GEEN snapshot-seed (snapshot hoort chronologisch bij eigen moment; seeden over hele historie is incoherent). Verkoop opening/fabrieksvoorraad = factory_sold, geen flip.
- **P1**: KPI-balk herzien → periode-verhaal: Geflipt (hero) · Geïnvesteerd · Omzet · Unrealized · Bezit-waarde · Gem.winst/dag. "Bruto gerealiseerd", "Total P&L", "Beste item" verwijderd (gemengde/lage-waarde definities). Unrealized+boekwaarde nu uit `/api/pnl/summary` (één bron).
- **M2**: `/api/trades/flow` exposeert `buy_total`/`sell_total` → Geïnvesteerd/Omzet KPI's per periode.

### FASE 2 — Nieuwe features
- **Retry+backoff** in `warera_client` (config: `WARERA_HTTP_TIMEOUT`, `WARERA_HTTP_RETRIES`) op timeout/5xx/429.
- **sync_log-tabel** + `GET /api/sync/status` + header-**status-badge** (groen/geel/rood, leeftijd). `run_sync(source)` logt elke poging; autosync = 'auto'.
- **Productie-ROI/arbitrage**: `GET /api/production/roi` — marge & **winst per PP** (schaarse resource) + "verwerken vs grondstof verkopen", o.b.v. gecachte marktprijzen + recepten. Tabel in Productie-tab. (Cocaïne hoogste winst/PP in testdata.)
- **CSV-export**: `GET /api/export/trades.csv|positions.csv` + footer-links.

### FASE 3 — UI/mobiel
- Mobiele media-query (<600px): KPI-grid vouwt, header/period/tabs wrappen/scrollen, cards `overflow-x:auto`, grotere tap-targets. (CSS had 0 media-queries.)
- Sorteer-cursor alleen op `th[data-sort]`. Marktprijs-kolom neutraal (geen zinloze pos/neg-kleur). Sync-melding groen/rood. Drift-bulkcorrectie: bevestiging + foutrapportage (was N stille awaited POSTs).

**Bewust NIET nu (lagere waarde/risico):** best-bid/ask waardering via getTopOrders (vereist stabiele live API; ROI-scanner dekt de kerninzicht al met cached prijzen) · Tabel A+C samenvoegen (verschillende doelen, riskant) · alert()→toasts (pure polish) · worker-PP-match fix (vereist live API + log-inspectie).

**Geverifieerd:** alle endpoints 200, FIFO periode-cijfers (all 774 / 30d 341 / 7d −33), geen negatieve avg_cost, dashboard rendert alle nieuwe elementen. Lokale rebuild op echte DB uitgevoerd.

## 20. Snapshot = 'dag nul' (pre-snapshot purge) + snelle sync (2026-06-14)
Gebruikerswens: snapshot is het absolute startpunt. ALLE transactie-data van vóór de snapshot wordt uit de database verwijderd; voorraad én P&L tellen uitsluitend vanaf de snapshot. Gebruiker vult eenmalig de huidige inventaris + kostprijs in; daarna houdt de tool alles vanaf dat punt bij.

- **`purge_pre_snapshot(cutoff_ts)`** (import_json.py): verwijdert pre-snapshot rijen uit `trades`, `equipment_trades`, `craft_events`, `pnl_history`. Cutoff = `load_snapshot_timestamp()`.
- **run_sync**: purge draait HELEMAAL AAN HET EIND (na alle saves incl. `save_craft_events`) — anders schrijft een latere stap pre-snapshot data terug (die bug is gefixt: purge stond eerst vóór save_craft_events).
- **Snapshot POST** (`/api/snapshot`): na opslaan direct `purge_pre_snapshot(now)` + positie-rebuild → posities = de zojuist ingevulde openingsbalans. Frontend herlaadt het hele overzicht na opslaan.
- **Trading-FIFO seedt de snapshot weer** (verkoop opening-voorraad telt tegen ingevulde kostprijs); pre-snapshot is toch weg dus geen incoherentie.
- **Snelle sync**: API pagineert NIEUWSTE-EERST → `fetch_all_transactions(since_ts=snapshot_ts)` stopt vroeg zodra een pagina vóór de snapshot ligt. Sync ~37s i.p.v. ~195s (haalt niet meer de hele historie op).

**INCIDENT (opgelost):** tijdens verificatie wilde ik de snapshot-purge op een DB-KOPIE testen via `DATABASE_PATH=...`-override op een 2e server. Maar **WSL geeft custom env-vars niet door aan Windows-.exe's zonder WSLENV** → de test-server gebruikte de ECHTE DB. Daardoor een test-snapshot + purge op echte data. Volledig hersteld: trades/positions waren intact, craft_events+dismantles herleid uit `trades.raw_json`, test-snapshot verwijderd, daarna echte sync. **Les: kan env niet overriden voor Windows-exe via bash-prefix; gebruik een tijdelijke `.env` of test puur op DB-niveau.**

**Huidige staat:** day-zero = snapshot id=1 (2026-06-13 20:03); 61 post-snapshot trades, 12 posities. Equipment/craft-historie was vóór de snapshot → bewust leeg nu; vult vanzelf met nieuwe activiteit. Gebruiker kan een verse snapshot (vandaag) zetten via Voorraadtelling → purge+rebuild gebeurt automatisch.

## 21. Buy-lot FIFO cashflow-model — Fase 1 (2026-06-14, uit `nieuwe_logica.txt`)
Gebruikersvoorstel: buy-orders = enige kostbasis; alle uitstroom (sell/craft/use) matcht FIFO tegen buy-lots; rest = fabriek/basis (apart als "fabrieksinkomen"); inventaris = alleen ingekochte-niet-afgevoerde goederen. Keuzes: snapshot eruit + alle historie · fabrieksinkomen bruto apart · alleen Inkoopvoorraad · model eerst (incrementele sync later). [Multi-player later voorgesteld maar op 2026-06-14 GESCHRAPT.]

**Gebouwd:**
- `compute_fifo_trading` uitgebreid: `factory_revenue` (bruto opbrengst niet-gematchte verkopen) + huidige `held_qty/held_avg_cost/held_value` (resterende buy-lots = inkoopvoorraad). Geen snapshot-seed meer.
- `/api/pnl/trading?days=N`: `total_trading_pnl`, `total_factory_revenue`, `inkoop[]` (per item qty/avg_cost/value/market/unrealized), `inkoop_total_value`. Periode raakt winst+fabriek; inkoopvoorraad is altijd 'nu'.
- **run_sync**: purge weg, snapshot-seed weg, volledige historie, posities-rebuild `rebuild_positions([], all_trades)` (secundair, voor orders-tab). Snapshot-infra dormant.
- **Frontend**: KPI's → Trading-winst · Inkomen fabrieken · Geïnvesteerd · Omzet · Inkoopvoorraad · Gem.winst/dag. Overzicht: Portfolio-voorraad vervangen door **Inkoopvoorraad-tabel**.
- Geverifieerd op echte DB (volledige sync 6612 trades, 190s): trading-winst 773 / fabrieksinkomen 87.691 / inkoopvoorraad €42k.

**⚠️ Bekende beperking (data):** de WarEra-API levert **historische fabrieksconsumptie van grondstoffen NIET** (alleen 'vandaag' via `compute_production_summary`). Daardoor stapelen grondstoffen die je kocht voor fabrieken (iron→steel etc.) op als **fantoom-inkoopvoorraad** (iron 294k). Trading-winst en fabrieksinkomen zijn robuust; de inkoopvoorraad was overschat. → **Opgelost via telling-reconciliatie** (gebruikerskeuze).

### Telling-reconciliatie (gebouwd 2026-06-14)
- `inventory_count`-tabel + `save_inventory_count`/`load_inventory_counts` (import_json). API: `GET/POST /api/inventory/count`.
- `compute_fifo_trading(..., reconciliations={item:(counted_at, actual_qty)})`: op het telmoment worden de buy-lots van een item teruggebracht tot het getelde aantal door het overschot van de OUDSTE lots af te boeken (vermoedelijk al door fabrieken verbruikt). Verlaagt alleen (nooit ophogen — overschot boven telling = fabrieksherkomst).
- Frontend: card in Voorraadtelling-tab — knop "Vul met huidige inkoopvoorraad" + textarea `itemcode aantal` → POST → inkoopvoorraad herberekend. Oude drift-workflow staat eronder als legacy.
- Geverifieerd: telling (iron 3000, ...) bracht inkoopvoorraad €42k → €2,6k; iron 294k → 3000. (Testtelling daarna gewist; gebruiker vult eigen telling in.)

### Incrementele sync (gebouwd 2026-06-14)
- run_sync bepaalt high-water mark = `MAX(timestamp)` over trades+equipment_trades en haalt alleen nieuwere transacties op (`fetch_all_transactions(since_ts=...)`, API nieuwste-eerst → vroeg stoppen). INSERT OR REPLACE dedupliceert de grens. DB houdt volledige historie; FIFO draait erover.
- Sync **~40s** i.p.v. ~190s (resterende tijd = productie/orders/marktprijzen-fetches, niet de transacties). Eerste sync op lege DB = volledige fetch.

**Multi-player (profileID/username): GESCHRAPT** door gebruiker op 2026-06-14 — niet bouwen.

## 22. Tabs opgeschoond + Overzicht/Crafting herzien (2026-06-14, uit opmerkingen.txt; 2 brainstorm-subagents + 1 beslisser)
Gebruikerswensen: Orders+Productie-tabs overbodig; Crafting herzien (craft-winst epic+, bezit gegroepeerd rarity→type→stats, breken-events); Overzicht herorganiseren (flips/inkoopvoorraad/gekocht-verkocht per periode). Keuzes: theoretische receptkost voor craft-winst · stats als % · Fase 1+2 nu (breken-blok = Fase 3, later).

### Tab-structuur nu: [Overzicht] [Crafting & rendement] [Voorraadtelling]
- **Orders-tab weg**; handmatig order-formulier verhuisd naar Voorraadtelling. Exposure/posities-tabel geschrapt.
- **Productie-tab weg**; ROI/arbitrage-scanner verhuisd naar Crafting (`loadProductionRoi` aangeroepen in `loadCraftingTab`). `/api/production/*` endpoints blijven bestaan (ongebruikt).

### Overzicht (3 blokken)
- (a) **Trading-flips**: kolommen Item · Geflipt (qty=`matched_qty`) · Gem. inkoop (`matched_buy_avg`) · Gem. verkoop (`matched_sell_avg`) · FIFO-winst. "Gekocht"-kolom WEG (botste met periode: matched kan tegen oudere buys matchen → matched > periode-gekocht). Engine geeft nu matched_buy_avg/matched_sell_avg.
- (b) **Inkoopvoorraad**: ongewijzigd.
- (c) **Gekocht/verkocht**: "Netto qty" → **"Geldverschil"** (`sell_total − buy_total`, frontend).

### Crafting & rendement
- **Bezit-boom** (`GET /api/equipment/held`): gear gegroepeerd rarity→type→stats, stats als **%** (`stats_label`). Bewerkbare qty-inputs = telling. Toont engine-schatting met ⚠ ("kan overschat zijn, engine telt N").
- **Gear-telling-reconciliatie** (`gear_count`-tabel, `GET/POST /api/equipment/count`): per (code, stats_id=`repr(stats_key)`) overschrijft de getelde qty de engine-schatting. Lost fantoom-bezit op (engine toont 118 stuks; gebruiker corrigeert).
- **Craft-winst alleen epic+** (tier≥4) in `/summary` + `/pnl` (`_epic_plus_codes`). Kostbasis = **theoretische receptkost** (`recipe_cost(rarity, prices)` = recept × marktprijs scraps/steel; random staal), want echte ingrediëntkosten ontbreken.
- Recept-planner + ROI-scanner blijven op deze tab.

## §23 — Breken-/dismantle-blok (Fase 3, 2026-06-15)
Geen apart break-event in de API; "breken bij vechten" is alleen zichtbaar als een `dismantleItem` bij lage durability (`item.state`, 0..`maxState`).
- **Migratie 7**: `equipment_trades.state`/`max_state` toegevoegd + backfill uit raw_json (1129 rijen). `trade_service` + `import_json` schrijven ze voortaan mee (dismantle + itemMarket).
- **Recovery-model (empirisch EXACT):** `scraps_terug = recept_scraps × (1/3 + 2/3 × state/maxState)`. State 0 (gebroken in gevecht) → 1/3; state 100 → 100%. `SCRAP_RECOVERY_BASE=1/3` + `expected_scraps_recovery()` in services/equipment.py. Geverifieerd tegen historie: epic avg-state 13.3 → 42.2% (exact), legendary state 0 → 33.3%, mythic state 100 → 100%.
- **`GET /api/equipment/dismantles?days=N`** (`compute_dismantle_overview`): per rarity + totalen → n, gebroken (state 0), gem. state, scraps_recovered (werkelijk, JOIN dismantle `dis_<txid>` ↔ scraps `production`-trade `<txid>`), scraps_full (=recept×n), scraps_lost, recovery_pct, lost_value (=verloren scraps × scraps-prijs).
- Frontend: kaart **"Breken & dismantle"** in Crafting-tab (`loadDismantles()`): 4 KPI's (gedismantled, gebroken%, recovery%, verloren €) + tabel per rarity + totaalrij.
- **All-time cijfers:** 915 dismantles, 197 gebroken (state 0), ~75% recovery, ~€971 aan scraps verloren door breken.

**Geverifieerd (§22+§23):** alle endpoints 200, geen tabs production/orders, flips-tabel intern consistent, bezit-boom toont echte gear met stats%, gear-telling POST werkt, dismantles-endpoint (all-time + days=7) correct, dashboard 200, geen errors in log. Server draait op poort 8080.

## §24 — periode-overal + epic+ bezit + tellingen toegepast (2026-06-15)
opmerkingen.txt ronde 2:
- **Eigen-dagen-knop** naast presets (`#period-custom-input` + Toepassen / Enter). `applyPeriod(days)` herlaadt summary/flow/trading + crafting; presets wissen het inputveld en vice versa.
- **Crafting & rendement periode-bewust**: `/api/equipment/summary|pnl|dismantles?days=N`; `compute_equipment_pnl(..., period_start)` gate't gerealiseerde winst op verkoop-ts (lots over volle historie). ROI/recepten = prijs-gebaseerd (geen periode); bezit = altijd 'nu'.
- **Bezit-boom alleen epic+** (`/held` filtert tier≥4); rare en lager weggelaten.
- **Graceful messaging**: display-catches tonen "Nog niet beschikbaar" i.p.v. ruwe `e.message`. Save-acties houden hun "Fout: …".
- **Verificatie gekocht/verkocht** = puur trades per periode, geen inventaris. Bevestigd met data (livestock 0/50, lightAmmo 100/0 staan er allebei in).
- **Tellingen toegepast (snapshot 2026-06-15T17:49):** commodity-telling opgeslagen, ongetelde producten → 0 (bread/case2/cocain/grain/livestock/paper/petroleum/steak). Iron-fantoom 294k→24961; inkoopvoorraad nu ~€4.180 (toont alleen ingekocht-deel, gecapt op fysiek). Gear-telling: alle 41 epic+ keys → 0 behalve helmet4 criticalDamages 81% = 1; bezit-boom toont nu dat ene item (€49,57).

## TODO (door gebruiker gevraagd)
**Brainstormsessie**: hoe trading-flips / gekocht-verkocht / inkoopvoorraad zó weergeven dat de cijfers echt bruikbaar & 'actionable' zijn (o.a. inkoopvoorraad scheidt ingekocht vs fabriek niet binnen de fysieke telling — iron toont 24961 als 'inkoop' terwijl het meeste fabrieksoutput is).
