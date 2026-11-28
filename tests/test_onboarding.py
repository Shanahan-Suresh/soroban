"""A new user's setup without IBKR: accounts, typed-in holdings in any currency, FX pairs, empty pages."""

import sqlite3
import threading

import pytest

from invest import actions, fx, portfolio, store


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(store, "DATA", tmp_path)
    c = store.connect()
    store.bulk(c, "system", "fx_rates", [{"day": "2026-11-20", "pair": "USDGBP", "rate": 0.8, "source": "test"}], "fx")
    return c


def test_account_rules(conn):
    assert actions.add_account(conn, "owner", "My Broker!", "tradeable", "usd", "manual") == "my_broker"
    with pytest.raises(ValueError, match="locked account takes a balance"):
        actions.add_account(conn, "owner", "Pension", "locked", "GBP", "manual")
    with pytest.raises(ValueError, match="three-letter"):
        actions.add_account(conn, "owner", "X", "tradeable", "dollars", "manual")
    with pytest.raises(actions.Forbidden):
        actions.add_account(conn, "agent:x", "X", "tradeable", "USD", "manual")
    assert actions.add_account(conn, "owner", "IB", "tradeable", "USD", "flex") == "ibkr"
    with pytest.raises(ValueError, match="already an IBKR"):
        actions.add_account(conn, "owner", "IB 2", "tradeable", "USD", "flex")


def test_hand_read_converts_each_line_and_the_cash(conn, tmp_path):
    actions.add_account(conn, "owner", "Second broker", "tradeable", "GBP", "manual", account_id="uk")
    csv = tmp_path / "h.csv"
    csv.write_text("Symbol,Quantity,Price,Currency,Avg_cost\nVOD.L,1000,0.70,gbp,0.60\nMSFT,10,400,,\n", encoding="utf-8")
    lines = actions.read_lines(str(csv))
    assert lines[1] == {"symbol": "MSFT", "quantity": "10", "price": "400"}
    actions.manual_snapshot(conn, "owner", "uk", lines, "2026-11-21", cash=80)
    held = {p["symbol"]: p for p in portfolio.current_positions(conn)}
    assert held["VOD.L"]["value_usd"] == pytest.approx(700 / 0.8) and held["VOD.L"]["currency"] == "GBP"
    assert held["VOD.L"]["cost_usd"] == pytest.approx(600 / 0.8)
    assert held["MSFT"]["value_usd"] == pytest.approx(4000)
    acct = next(a for a in portfolio.account_summaries(conn, list(held.values())) if a["id"] == "uk")
    assert acct["cash_usd"] == pytest.approx(100) and acct["equity_usd"] == pytest.approx(700 / 0.8 + 4000 + 100)
    with pytest.raises(ValueError, match="no exchange rate for JPY"):
        actions.manual_snapshot(conn, "owner", "uk", [{"symbol": "7203.T", "quantity": 1, "price": 3000,
                                                       "currency": "JPY"}], "2026-11-21")
    with pytest.raises(ValueError, match="quantity must be a number"):
        actions.manual_snapshot(conn, "owner", "uk", [{"symbol": "X", "quantity": "ten", "price": 1}], "2026-11-21")


def test_rates_forward_fill(conn):
    assert fx.rate(conn, "USD") == 1.0 and fx.rate(conn, "EUR") is None
    store.bulk(conn, "system", "fx_rates", [{"day": "2026-11-24", "pair": "USDGBP", "rate": 0.75, "source": "t"}], "fx")
    assert fx.rate(conn, "gbp", "2026-11-23") == 0.8        # the latest earlier rate
    assert fx.rate(conn, "GBP", "2026-01-01") == 0.8        # before the first rate: the first one
    assert fx.to_usd(conn, 75, "GBP", "2026-11-25") == pytest.approx(100)
    cv = fx.Converter(conn, "GBP")
    assert cv.factor("2026-11-22") == 0.8 and cv.spot() == 0.75


def test_migration_turns_old_pairs_around(tmp_path):
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.executescript((store.MIGRATIONS / "001_init.sql").read_text(encoding="utf-8"))
    c.execute("INSERT INTO fx_rates VALUES ('2026-11-20', 'GBPUSD', 1.25, 'ECB')")
    c.execute("INSERT INTO fx_rates VALUES ('2026-11-20', 'USDJPY', 150.0, 'ECB')")
    c.executescript((store.MIGRATIONS / "008_fx_uniform.sql").read_text(encoding="utf-8"))
    rows = dict(c.execute("SELECT pair, rate FROM fx_rates").fetchall())
    assert rows == {"USDGBP": pytest.approx(0.8), "USDJPY": 150.0}


def test_pages_without_flex(conn, monkeypatch):
    import server
    monkeypatch.setattr(server, "_local", threading.local())
    actions.add_account(conn, "owner", "Broker", "tradeable", "USD", "manual")
    for route in ("/api/costs", "/api/performance", "/api/risk", "/api/projection"):
        assert server.GETS[route]({}) == {"no_flex": True}
    assert "Portfolio brief" in server.GETS["/api/brief"]({})["markdown"]
    assert server.page_meta()["has_flex"] is False
