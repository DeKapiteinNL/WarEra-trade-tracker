import csv
import io
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from db.database import get_db

router = APIRouter(prefix="/api/export", tags=["export"])


def _csv_response(rows: list, columns: list[str], filename: str) -> StreamingResponse:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")   # ; = Excel-NL vriendelijk
    writer.writerow(columns)
    for r in rows:
        writer.writerow([r[c] for c in columns])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/trades.csv")
def export_trades():
    """Alle trades (handel/productie/verbruik) als CSV — lokale backup/analyse."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT timestamp, side, item_code, qty, price_per_unit, total, fee, realized_pnl "
            "FROM trades ORDER BY timestamp"
        )
        rows = [dict(r) for r in cur.fetchall()]
    cols = ["timestamp", "side", "item_code", "qty", "price_per_unit", "total", "fee", "realized_pnl"]
    return _csv_response(rows, cols, "warera_trades.csv")


@router.get("/positions.csv")
def export_positions():
    """Huidige posities (voorraad, kostprijs, gerealiseerde P&L) als CSV."""
    with get_db() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT item_code, qty, avg_cost, realized_pnl, last_updated "
            "FROM positions ORDER BY item_code"
        )
        rows = [dict(r) for r in cur.fetchall()]
    cols = ["item_code", "qty", "avg_cost", "realized_pnl", "last_updated"]
    return _csv_response(rows, cols, "warera_positions.csv")
