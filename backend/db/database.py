import sqlite3
import sys
import os
from contextlib import contextmanager

# Voeg de backend-map toe aan het pad zodat Python config.py kan vinden
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from config import DATABASE_PATH

# Op Vercel (serverless) is er geen blijvende schijf, dus draait de database op
# Turso (libSQL = SQLite in de cloud). Lokaal blijft het gewone sqlite3-bestand.
# Schakelt automatisch om zodra TURSO_DATABASE_URL gezet is.
TURSO_URL = os.getenv("TURSO_DATABASE_URL")
TURSO_TOKEN = os.getenv("TURSO_AUTH_TOKEN")
USE_TURSO = bool(TURSO_URL)


class _Row:
    """sqlite3.Row-achtige rij: ondersteunt r[0], r['col'], dict(r) en iteratie."""
    __slots__ = ("_cols", "_vals")

    def __init__(self, cols, vals):
        self._cols = cols
        self._vals = vals

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._vals[key]
        return self._vals[self._cols.index(key)]

    def keys(self):
        return list(self._cols)

    def __iter__(self):
        return iter(self._vals)

    def __len__(self):
        return len(self._vals)


class _ExecuteResult:
    def __init__(self, columns, rows, rows_affected, last_insert_rowid):
        self.columns = columns
        self.rows = rows
        self.rows_affected = rows_affected
        self.last_insert_rowid = last_insert_rowid


class _TursoHttpClient:
    """Turso HTTP API v2 client via httpx — vervangt libsql_client WebSocket."""

    def __init__(self, url: str, token: str):
        self._base_url = url.replace("libsql://", "https://")
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _encode(v):
        if v is None:
            return {"type": "null"}
        if isinstance(v, bool):
            return {"type": "integer", "value": str(int(v))}
        if isinstance(v, int):
            return {"type": "integer", "value": str(v)}
        if isinstance(v, float):
            return {"type": "float", "value": v}
        return {"type": "text", "value": str(v)}

    @staticmethod
    def _decode(v):
        if v is None or v["type"] == "null":
            return None
        t, val = v["type"], v.get("value")
        if t == "integer":
            return int(val)
        if t == "float":
            return float(val)
        return val

    def _pipeline(self, requests):
        import httpx
        resp = httpx.post(
            f"{self._base_url}/v2/pipeline",
            headers=self._headers,
            json={"requests": requests},
            timeout=30.0,
        )
        resp.raise_for_status()
        return resp.json()["results"]

    def execute(self, sql, params=None):
        args = [self._encode(p) for p in (params or [])]
        results = self._pipeline([
            {"type": "execute", "stmt": {"sql": sql, "args": args}},
            {"type": "close"},
        ])
        r = results[0]
        if r["type"] == "error":
            raise Exception(r["error"]["message"])
        result = r["response"]["result"]
        cols = tuple(c["name"] for c in result["cols"])
        rows = [tuple(self._decode(v) for v in row) for row in result["rows"]]
        return _ExecuteResult(cols, rows, result["affected_row_count"], result.get("last_insert_rowid"))

    def batch(self, stmts):
        requests = [
            {"type": "execute", "stmt": {"sql": sql, "args": [self._encode(p) for p in params]}}
            for sql, params in stmts
        ]
        requests.append({"type": "close"})
        self._pipeline(requests)

    def close(self):
        pass


class _TursoCursor:
    def __init__(self, client):
        self._client = client
        self._rows: list = []
        self._i = 0
        self.rowcount = -1
        self.lastrowid = None

    @staticmethod
    def _params(params):
        return list(params) if params else []

    def execute(self, sql, params=None):
        rs = self._client.execute(sql, self._params(params))
        cols = rs.columns
        self._rows = [_Row(cols, tuple(r)) for r in rs.rows]
        self._i = 0
        self.rowcount = rs.rows_affected
        self.lastrowid = rs.last_insert_rowid
        return self

    def executemany(self, sql, seq_of_params):
        stmts = [(sql, self._params(p)) for p in seq_of_params]
        if stmts:
            self._client.batch(stmts)
        self._rows = []
        self._i = 0
        return self

    def fetchone(self):
        if self._i < len(self._rows):
            row = self._rows[self._i]
            self._i += 1
            return row
        return None

    def fetchall(self):
        rest = self._rows[self._i:]
        self._i = len(self._rows)
        return rest


class _TursoConnection:
    def __init__(self, client):
        self._client = client

    def cursor(self):
        return _TursoCursor(self._client)

    def execute(self, sql, params=None):
        return _TursoCursor(self._client).execute(sql, params)

    def executemany(self, sql, seq_of_params):
        cur = _TursoCursor(self._client)
        cur.executemany(sql, seq_of_params)
        return cur

    def commit(self):
        pass

    def close(self):
        self._client.close()


def get_connection():
    if USE_TURSO:
        client = _TursoHttpClient(url=TURSO_URL, token=TURSO_TOKEN)
        return _TursoConnection(client)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def get_db():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    """Maakt alle tabellen aan als ze nog niet bestaan."""
    with get_db() as conn:
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS inventory_snapshot (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp   TEXT    NOT NULL,
                cash        REAL    NOT NULL DEFAULT 0,
                notes       TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS snapshot_items (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id     INTEGER NOT NULL REFERENCES inventory_snapshot(id),
                item_code       TEXT    NOT NULL,
                qty             REAL    NOT NULL,
                open_avg_cost   REAL    NOT NULL DEFAULT 0
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS trades (
                id              TEXT    PRIMARY KEY,
                timestamp       TEXT    NOT NULL,
                side            TEXT    NOT NULL,
                item_code       TEXT    NOT NULL,
                qty             REAL    NOT NULL,
                price_per_unit  REAL    NOT NULL,
                total           REAL    NOT NULL,
                fee             REAL    DEFAULT 0,
                realized_pnl    REAL    DEFAULT NULL,
                raw_json        TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                item_code       TEXT    PRIMARY KEY,
                qty             REAL    NOT NULL DEFAULT 0,
                avg_cost        REAL    NOT NULL DEFAULT 0,
                realized_pnl    REAL    NOT NULL DEFAULT 0,
                last_updated    TEXT    NOT NULL
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pnl_history (
                date              TEXT    NOT NULL,
                item_code         TEXT    NOT NULL,
                realized_pnl      REAL    NOT NULL DEFAULT 0,
                cumulative_pnl    REAL    NOT NULL DEFAULT 0,
                snapshot_taken_at TEXT    NOT NULL,
                PRIMARY KEY (date, item_code)
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS market_prices (
                item_code   TEXT    PRIMARY KEY,
                price       REAL    NOT NULL,
                fetched_at  TEXT    NOT NULL
            )
        """)

        # Craft-events: groepeert ingredient-transacties per gecraftet item
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS craft_events (
                item_id         TEXT    PRIMARY KEY,   -- item._id van het gecraftte item
                item_code       TEXT    NOT NULL,       -- equipment type (bv. "pants4")
                crafted_at      TEXT    NOT NULL,
                ingredient_cost REAL    NOT NULL DEFAULT 0,
                stats           TEXT                    -- JSON van item.skills, voor (code+stats)-matching
            )
        """)

        # Equipment trades: kopen/verkopen van equipment via itemMarket
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS equipment_trades (
                id          TEXT    PRIMARY KEY,
                timestamp   TEXT    NOT NULL,
                side        TEXT    NOT NULL,       -- 'buy', 'sell' of 'dismantle'
                item_code   TEXT    NOT NULL,       -- equipment type
                item_id     TEXT,                   -- specifiek item._id
                qty         REAL    NOT NULL,
                total       REAL    NOT NULL,       -- bruto bedrag (sell/buy); dismantle = 0
                stats       TEXT,                   -- JSON van item.skills, voor (code+stats)-matching
                state       INTEGER,                -- durability 0..maxState bij de transactie
                max_state   INTEGER,                -- maxState (meestal 100)
                raw_json    TEXT
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS open_orders (
                id          TEXT    PRIMARY KEY,
                item_code   TEXT    NOT NULL,
                side        TEXT    NOT NULL,
                qty         REAL    NOT NULL,
                price       REAL    NOT NULL,
                placed_at   TEXT    NOT NULL,
                synced_at   TEXT    NOT NULL,
                source      TEXT    NOT NULL DEFAULT 'api'
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS drift_inventory (
                item_code   TEXT    PRIMARY KEY,
                actual_qty  REAL    NOT NULL,
                counted_at  TEXT    NOT NULL
            )
        """)

        # Inventaris-telling: eenmalige (of periodieke) werkelijke voorraadtelling om
        # de buy-lot inkoopvoorraad te reconciliëren. Nodig omdat de API historische
        # fabrieksconsumptie van grondstoffen niet levert → buy-lots stapelen anders op.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS inventory_count (
                item_code   TEXT    PRIMARY KEY,
                actual_qty  REAL    NOT NULL,
                counted_at  TEXT    NOT NULL
            )
        """)

        # Gear-telling: werkelijke getelde equipment per (code, stats) om de
        # bezit-boom te corrigeren (de code+stats-FIFO overschat bezit door
        # stats-mismatch). De getelde waarde overschrijft de engine-schatting.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS gear_count (
                code        TEXT    NOT NULL,
                stats       TEXT    NOT NULL DEFAULT '',
                actual_qty  REAL    NOT NULL,
                counted_at  TEXT    NOT NULL,
                PRIMARY KEY (code, stats)
            )
        """)

        # Sync-log: uitkomst van elke sync-poging (handmatig + autosync) voor de
        # status-badge en betrouwbaarheidsinzicht bij de wisselvallige API.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sync_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ran_at      TEXT    NOT NULL,
                ok          INTEGER NOT NULL,       -- 1 = transactie-fetch geslaagd
                duration_ms INTEGER NOT NULL DEFAULT 0,
                trades_saved     INTEGER NOT NULL DEFAULT 0,
                orders_found     INTEGER NOT NULL DEFAULT 0,
                errors      TEXT,                   -- JSON: {stap: bericht} (leeg = geen)
                source      TEXT    NOT NULL DEFAULT 'manual'   -- 'manual' of 'auto'
            )
        """)

        conn.commit()
        print("Database klaar.")


def migrate_db():
    """Voert eenmalige schema-migraties uit op bestaande databases."""
    with get_db() as conn:
        cur = conn.cursor()

        # Migratie 1: pnl_history cumulative_pnl kolom
        cur.execute("PRAGMA table_info(pnl_history)")
        pnl_cols = {row["name"] for row in cur.fetchall()}
        if "cumulative_pnl" not in pnl_cols:
            cur.execute(
                "ALTER TABLE pnl_history ADD COLUMN cumulative_pnl REAL NOT NULL DEFAULT 0"
            )
            cur.execute("UPDATE pnl_history SET cumulative_pnl = realized_pnl")
            cur.execute("""
                UPDATE pnl_history
                SET realized_pnl = cumulative_pnl - COALESCE(
                    (
                        SELECT h2.cumulative_pnl
                        FROM pnl_history h2
                        WHERE h2.item_code = pnl_history.item_code
                          AND h2.date < pnl_history.date
                        ORDER BY h2.date DESC
                        LIMIT 1
                    ),
                    0.0
                )
            """)
            conn.commit()
            print("Migratie pnl_history -> dagelijkse delta voltooid.")

        # Migratie 2: trades.realized_pnl kolom
        cur.execute("PRAGMA table_info(trades)")
        trade_cols = {row["name"] for row in cur.fetchall()}
        if "realized_pnl" not in trade_cols:
            cur.execute("ALTER TABLE trades ADD COLUMN realized_pnl REAL DEFAULT NULL")
            conn.commit()
            print("Migratie trades -> realized_pnl kolom toegevoegd.")

        # Migratie 3: drift_inventory tabel
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='drift_inventory'")
        if not cur.fetchone():
            cur.execute("""
                CREATE TABLE drift_inventory (
                    item_code   TEXT    PRIMARY KEY,
                    actual_qty  REAL    NOT NULL,
                    counted_at  TEXT    NOT NULL
                )
            """)
            conn.commit()
            print("Migratie drift_inventory tabel aangemaakt.")

        # Migratie 4: open_orders.source kolom (handmatige vs auto-orders)
        cur.execute("PRAGMA table_info(open_orders)")
        order_cols = {row["name"] for row in cur.fetchall()}
        if order_cols and "source" not in order_cols:
            cur.execute(
                "ALTER TABLE open_orders ADD COLUMN source TEXT NOT NULL DEFAULT 'api'"
            )
            conn.commit()
            print("Migratie open_orders -> source kolom toegevoegd.")

        # Migratie 5: craft_events.stats kolom (voor code+stats-matching van verkochte gear)
        cur.execute("PRAGMA table_info(craft_events)")
        ce_cols = {row["name"] for row in cur.fetchall()}
        if ce_cols and "stats" not in ce_cols:
            cur.execute("ALTER TABLE craft_events ADD COLUMN stats TEXT")
            conn.commit()
            print("Migratie craft_events -> stats kolom toegevoegd.")

        # Migratie 6: equipment_trades.stats kolom
        cur.execute("PRAGMA table_info(equipment_trades)")
        et_cols = {row["name"] for row in cur.fetchall()}
        if et_cols and "stats" not in et_cols:
            cur.execute("ALTER TABLE equipment_trades ADD COLUMN stats TEXT")
            conn.commit()
            print("Migratie equipment_trades -> stats kolom toegevoegd.")

        # Migratie 7: equipment_trades.state/max_state (durability) — voor het
        # breken-/dismantle-overzicht (scraps-recovery schaalt met state).
        cur.execute("PRAGMA table_info(equipment_trades)")
        et_cols = {row["name"] for row in cur.fetchall()}
        if et_cols and "state" not in et_cols:
            import json as _json
            cur.execute("ALTER TABLE equipment_trades ADD COLUMN state INTEGER")
            cur.execute("ALTER TABLE equipment_trades ADD COLUMN max_state INTEGER")
            # Backfill uit raw_json voor bestaande rijen
            cur.execute("SELECT id, raw_json FROM equipment_trades WHERE raw_json IS NOT NULL")
            updates = []
            for row in cur.fetchall():
                try:
                    item = (_json.loads(row["raw_json"]) or {}).get("item", {}) or {}
                except (ValueError, TypeError):
                    continue
                if "state" in item or "maxState" in item:
                    updates.append((item.get("state"), item.get("maxState"), row["id"]))
            if updates:
                cur.executemany(
                    "UPDATE equipment_trades SET state = ?, max_state = ? WHERE id = ?", updates
                )
            conn.commit()
            print(f"Migratie equipment_trades -> state/max_state toegevoegd ({len(updates)} backfilled).")


if __name__ == "__main__":
    init_db()
