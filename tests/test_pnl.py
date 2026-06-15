"""
Unit tests voor de P&L engine (moving average kostprijs).
Voer uit met: pytest tests/test_pnl.py
"""
import sys
import os
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.pnl import apply_buy, apply_sell, rebuild_positions


# --- apply_buy ---

def test_buy_eerste_aankoop():
    qty, avg = apply_buy(0.0, 0.0, 100, 10.0)
    assert qty == 100
    assert avg == 10.0


def test_buy_gewogen_gemiddelde():
    # 100 stuks @ 10, daarna 100 stuks @ 20 → gemiddelde 15
    qty, avg = apply_buy(100, 10.0, 100, 20.0)
    assert qty == 200
    assert avg == pytest.approx(15.0)


def test_buy_qty_nul_wordt_genegeerd():
    qty, avg = apply_buy(50, 10.0, 0, 999.0)
    assert qty == 50
    assert avg == 10.0


# --- apply_sell ---

def test_sell_volledige_positie():
    new_qty, pnl = apply_sell(100, 10.0, 100, 15.0)
    assert new_qty == 0
    assert pnl == pytest.approx(500.0)  # 100 * (15 - 10)


def test_sell_gedeeltelijk():
    new_qty, pnl = apply_sell(100, 10.0, 40, 12.0)
    assert new_qty == 60
    assert pnl == pytest.approx(80.0)  # 40 * (12 - 10)


def test_sell_met_verlies():
    new_qty, pnl = apply_sell(100, 10.0, 50, 8.0)
    assert new_qty == 50
    assert pnl == pytest.approx(-100.0)  # 50 * (8 - 10)


def test_sell_met_fee():
    # 100 stuks @ 15 verkopen, kostprijs 10, fee = 50 (bv. 5% van 1000)
    new_qty, pnl = apply_sell(100, 10.0, 100, 15.0, fee=50.0)
    assert new_qty == 0
    assert pnl == pytest.approx(450.0)  # 100 * (15 - 10) - 50


def test_sell_meer_dan_voorraad_geeft_negatieve_qty(capsys):
    # Negatieve voorraad is toegestaan (fabrieksproductie), maar geeft een waarschuwing
    new_qty, pnl = apply_sell(0, 0.0, 50, 10.0)
    assert new_qty == -50
    captured = capsys.readouterr()
    assert "WAARSCHUWING" in captured.err


def test_sell_qty_nul_of_negatief_geeft_fout():
    with pytest.raises(ValueError):
        apply_sell(100, 10.0, 0, 10.0)
    with pytest.raises(ValueError):
        apply_sell(100, 10.0, -5, 10.0)


# --- rebuild_positions ---

def test_rebuild_buy_dan_sell():
    trades = [
        {"side": "buy",  "item_code": "staal", "qty": 100, "price_per_unit": 10.0, "timestamp": "2024-01-01"},
        {"side": "sell", "item_code": "staal", "qty": 60,  "price_per_unit": 15.0, "timestamp": "2024-01-02"},
    ]
    pos = rebuild_positions([], trades)
    assert pos["staal"]["qty"] == pytest.approx(40)
    assert pos["staal"]["avg_cost"] == pytest.approx(10.0)
    assert pos["staal"]["realized_pnl"] == pytest.approx(300.0)  # 60 * (15 - 10)


def test_rebuild_twee_aankopen_dan_verkoop():
    trades = [
        {"side": "buy",  "item_code": "ijzer", "qty": 100, "price_per_unit": 8.0,  "timestamp": "2024-01-01"},
        {"side": "buy",  "item_code": "ijzer", "qty": 100, "price_per_unit": 12.0, "timestamp": "2024-01-02"},
        {"side": "sell", "item_code": "ijzer", "qty": 50,  "price_per_unit": 11.0, "timestamp": "2024-01-03"},
    ]
    pos = rebuild_positions([], trades)
    # Gemiddelde aankoopprijs = (100*8 + 100*12) / 200 = 10
    assert pos["ijzer"]["avg_cost"] == pytest.approx(10.0)
    # Realized PnL = 50 * (11 - 10) = 50
    assert pos["ijzer"]["realized_pnl"] == pytest.approx(50.0)
    assert pos["ijzer"]["qty"] == pytest.approx(150)


def test_rebuild_met_openingsbalans():
    snapshot = [{"item_code": "koper", "qty": 200, "open_avg_cost": 5.0}]
    trades = [
        {"side": "sell", "item_code": "koper", "qty": 100, "price_per_unit": 7.0, "timestamp": "2024-01-01"},
    ]
    pos = rebuild_positions(snapshot, trades)
    assert pos["koper"]["qty"] == pytest.approx(100)
    assert pos["koper"]["avg_cost"] == pytest.approx(5.0)
    assert pos["koper"]["realized_pnl"] == pytest.approx(200.0)  # 100 * (7 - 5)


def test_rebuild_verkoop_voor_aankoop(capsys):
    # Onbekend item: eerst sell, dan buy — mag negatieve voorraad geven
    trades = [
        {"side": "sell", "item_code": "goud", "qty": 50, "price_per_unit": 20.0, "timestamp": "2024-01-01"},
        {"side": "buy",  "item_code": "goud", "qty": 100, "price_per_unit": 15.0, "timestamp": "2024-01-02"},
    ]
    pos = rebuild_positions([], trades)
    # Na sell: qty=-50, na buy: qty=50
    assert pos["goud"]["qty"] == pytest.approx(50)
    captured = capsys.readouterr()
    assert "WAARSCHUWING" in captured.err
