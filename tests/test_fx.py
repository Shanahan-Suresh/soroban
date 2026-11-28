"""The base currency: series convert at each day's rate, point figures at today's, prices never."""

from pathlib import Path

import pytest
from conftest import make_accounts

from invest import actions, fetch, fx, performance, store, sync_ibkr, views

DAYS = ["2026-11-16", "2026-11-17", "2026-11-18"]          # Monday to Wednesday
GBP = {"2026-11-16": 0.80, "2026-11-17": 0.78, "2026-11-18": 0.75}
FIXTURE = Path(__file__).parent / "fixtures" / "flex_small.xml"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(fetch, "refresh_fx_history", lambda *a, **k: {"rows": 0})   # no network in tests
    c = store.connect()
    make_accounts(c)
    store.bulk(c, "system", "fx_rates", [{"day": d, "pair": "USDGBP", "rate": r, "source": "test"}
                                         for d, r in GBP.items()], "fx")
    return c


def _history(conn):
    store.bulk(conn, "system", "nav_daily", [
        {"account_id": "ibkr", "day": d, "nav_usd": nav, "twr_pct": twr, "source": "test"}
        for d, nav, twr in zip(DAYS, (1000.0, 1100.0, 1050.0), (0.0, 10.0, 5.0))], "nav")
    store.bulk(conn, "system", "cash_flows", [
        {"account_id": "ibkr", "external_id": f"t{i}", "day": d, "kind": "transfer", "amount": a, "currency": "USD",
         "amount_usd": a, "source": "test"} for i, (d, a) in enumerate([(DAYS[0], 1000.0), (DAYS[2], 200.0)])], "flows")


def test_gbp_twr_is_usd_twr_times_the_rate_move(conn):
    _history(conn)
    usd, gbp = performance.daily(conn, ccy="USD"), performance.daily(conn, ccy="GBP")
    for u, g in zip(usd, gbp):
        assert g["nav"] == pytest.approx(u["nav"] * GBP[u["day"]])
        assert g["index"] == pytest.approx(u["index"] * GBP[u["day"]] / GBP[DAYS[0]])
    s_usd, s_gbp = performance.stats(usd), performance.stats(gbp)
    assert 1 + s_gbp["total_return"] == pytest.approx((1 + s_usd["total_return"]) * 0.75 / 0.80)


def test_deposits_convert_at_their_own_day(conn):
    _history(conn)
    rows = performance.daily(conn, ccy="GBP")
    assert rows[-1]["put_in"] == pytest.approx(1000 * 0.80 + 200 * 0.75)
    store.bulk(conn, "system", "account_values", [{"account_id": "ibkr", "as_of": DAYS[2], "equity_usd": 1050.0,
                                                    "cash_usd": 0.0, "loan_usd": 0.0, "currency": "USD",
                                                    "actor": "system"}], "values")
    snap = {"accounts": [{"id": "ibkr", "equity_usd": 1050.0, "as_of": DAYS[2]}]}
    m = views.money_in(conn, "ibkr", snap, fx.Converter(conn, "GBP"))
    assert m["net_deposits_usd"] == pytest.approx(950.0)
    assert m["gain_usd"] == pytest.approx(1050 * 0.75 - 950.0)


def test_benchmark_converts_each_close(conn):
    _history(conn)
    store.bulk(conn, "system", "price_history", [{"symbol": "QQQ", "day": d, "close": c, "source": "test"}
                                                 for d, c in zip(DAYS, (500.0, 510.0, 520.0))], "closes")
    cv = fx.Converter(conn, "GBP")
    b = performance.benchmarks(conn, performance.daily(conn, ccy="GBP"), cv)["QQQ"]
    assert b["ret"][-1] == pytest.approx(520 * 0.75 / (500 * 0.80) - 1)
    units = 1000 * 0.80 / (500 * 0.80) + 200 * 0.75 / (520 * 0.75)
    assert b["value"][-1] == pytest.approx(units * 520 * 0.75)


def test_payload_pass_scales_money_and_leaves_prices(conn, monkeypatch):
    import server
    monkeypatch.setattr(server, "conn", lambda: conn)
    actions.set_setting(conn, "owner", "base_currency", "gbp")
    out = server.to_base("/api/overview", {
        "net_worth_usd": 100.0, "history": [{"day": DAYS[0], "total_usd": 100.0}],
        "holdings": [{"symbol": "X", "price": 50.0, "avg_cost": 40.0, "fx_to_usd": 1.0, "value_usd": 100.0,
                      "accounts": {"ibkr": 100.0}}],
        "money_in": {"net_deposits_usd": 7.0}})
    assert out["net_worth_usd"] == pytest.approx(75.0)                 # today's rate
    assert out["history"][0]["total_usd"] == pytest.approx(80.0)       # that day's rate
    h = out["holdings"][0]
    assert (h["price"], h["avg_cost"], h["fx_to_usd"]) == (50.0, 40.0, 1.0)
    assert h["value_usd"] == pytest.approx(75.0) and h["accounts"]["ibkr"] == pytest.approx(75.0)
    assert out["money_in"]["net_deposits_usd"] == 7.0                  # converts itself
    risk = server.to_base("/api/risk", {"scenario": {"target_price": 120.0, "after": {"equity": 1000.0},
                                                     "defend": {"deposit": 400.0}}})
    assert risk["scenario"]["target_price"] == 120.0
    assert (risk["scenario"]["after"]["equity"], risk["scenario"]["defend"]["deposit"]) == pytest.approx((750.0, 300.0))


def test_base_setting_rules_and_text(conn):
    with pytest.raises(ValueError, match="no exchange rate for EUR"):
        actions.set_setting(conn, "owner", "base_currency", "eur")
    with pytest.raises(actions.Forbidden):
        actions.set_setting(conn, "agent:x", "base_currency", "GBP")
    with pytest.raises(ValueError, match="fraction a year"):
        actions.set_setting(conn, "owner", "risk_free_rate", "4%")
    actions.set_setting(conn, "owner", "base_currency", "gbp")
    m = fx.Money(conn)
    assert (fx.base(conn), m(1000), m(-1000, sign=True), m.fig(1000)) == ("GBP", "750 GBP", "-750 GBP", "£750")
    actions.set_setting(conn, "owner", "risk_free_rate", "0.02")
    assert performance.risk_free(conn) == 0.02


def test_flex_in_a_gbp_base_lands_in_dollars(conn, tmp_path):
    xml = FIXTURE.read_text(encoding="utf-8").replace('<AccountInformation accountId="U0000000" currency="USD"',
                                                       '<AccountInformation accountId="U0000000" currency="GBP"')
    gbp_file = tmp_path / "gbp.xml"
    gbp_file.write_text(xml, encoding="utf-8")
    sync_ibkr.run(conn, "system", xml_file=gbp_file)
    v = store.one(conn, "SELECT equity_usd, currency FROM account_values WHERE account_id = 'ibkr' AND as_of = '2026-11-18'")
    assert v["equity_usd"] == pytest.approx(9500 / 0.75) and v["currency"] == "USD"
    p = store.one(conn, "SELECT value_usd, mark FROM positions WHERE symbol = 'AMZN'")
    assert p["mark"] == 250 and p["value_usd"] == pytest.approx(40 * 250 / 0.75)
