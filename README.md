# WarEra Trade Tracker

Persoonlijke tool om handelswinst bij te houden in WarEra.io.
Gebouwd met Python + FastAPI + SQLite.

---

## Projectstructuur

```
warera-trade-tracker/
│
├── backend/
│   ├── main.py               ← FastAPI app (startpunt)
│   ├── config.py             ← Instellingen & omgevingsvariabelen
│   │
│   ├── api/                  ← API-routes (later toe te voegen)
│   │
│   ├── db/
│   │   └── database.py       ← SQLite schema & connectie
│   │
│   └── services/
│       ├── warera_client.py  ← Praat met de WarEra API
│       ├── trade_service.py  ← Trades ophalen
│       └── pnl.py            ← Winstberekening (moving average)
│
├── frontend/                 ← HTML/CSS/JS (later)
│
├── .env.example              ← Template voor je secrets
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Eerste keer opstarten

### 1. Kopieer het .env bestand

```bash
copy .env.example .env
```

Open `.env` en vul je API-key in (na het roteren in WarEra):
```
WARERA_API_KEY=jouw_nieuwe_api_key_hier
```

### 2. Maak een virtual environment aan

Open een terminal in VS Code (`Ctrl+` ` `) en typ:

```bash
python -m venv venv
```

Activeer het:
- **Windows:**  `venv\Scripts\activate`
- **Mac/Linux:** `source venv/bin/activate`

Je ziet nu `(venv)` voor je prompt — dat klopt.

### 3. Installeer de packages

```bash
pip install -r requirements.txt
```

### 4. Maak de database aan

```bash
cd backend
python db/database.py
```

Je ziet: `Database klaar.` — en er is een `warera.db` bestand aangemaakt.

### 5. Start de server

```bash
uvicorn main:app --reload
```

Open je browser op: http://localhost:8000/health
Je ziet: `{"status": "ok"}`

Open de automatische API-documentatie op: http://localhost:8000/docs

---

## Werkt het? Dan is de basis klaar.

Volgende stappen:
- Trades ophalen via het transaction-endpoint
- Openingsbalans invoeren (snapshot)
- Winst berekenen en tonen in de frontend
