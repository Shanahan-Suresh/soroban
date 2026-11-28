import json
from pathlib import Path

import pytest
from conftest import make_accounts

from invest import actions, flex, health, portfolio, store, sync_ibkr, sync_live, views
from invest.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "flex_small.xml"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(store, "DATA", tmp_path)
    c = store.connect()
    make_accounts(c)
    return c


def test_parse_flex_fixture():
    st = flex.parse(FIXTURE.read_text(encoding="utf-8"))
    assert st.account_id == "U0000000"
    assert [p.symbol for p in st.positions] == ["AMZN", "AMZN   261218C00300000", "QQQ"]
    assert st.positions[1].underlying == "AMZN" and st.positions[1].value_usd == pytest.approx(-1250.0)
    assert st.positions_value_usd == pytest.approx(10000 + -1250 + 6000)
    assert st.net_liquidation == pytest.approx(9000.0)
    assert len(st.days) == 2 and st.days[-1].cash == pytest.approx(-5750.0)
    assert [c.kind for c in st.cash_flows] == ["dividend"]  # the summary copy is skipped
    assert st.trades[0].side == "BUY" and st.trades[0].underlying == "AMZN"


def test_sync_from_file_is_idempotent(conn):
    first = sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    assert first["new_trades"] == 1 and first["new_cash_flows"] == 1
    second = sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    assert second["new_trades"] == 0
    vals = store.rows(conn, "SELECT as_of, loan_usd FROM account_values WHERE account_id = 'ibkr' ORDER BY as_of")
    assert [v["as_of"] for v in vals] == ["2026-11-18", "2026-11-19"]
    assert vals[-1]["loan_usd"] == pytest.approx(5750.0)


def test_guard_counts_failed_fetches_and_ignores_file_loads(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    sync_ibkr.guard(conn, force=False)  # a file load sends nothing to IBKR
    store.insert(conn, "system", "syncs", {"account_id": "ibkr", "source": "flex", "started_at": store.now_iso(),
                                           "status": "failed", "actor": "system"})
    with pytest.raises(flex.FlexError, match="failed"):
        sync_ibkr.guard(conn, force=False)
    sync_ibkr.guard(conn, force=True)


def _live_read(tmp_path, trade_day):
    read = {
        "as_of": "2026-11-21",
        "positions": [
            {"contract_description": "AMZN", "position": 50, "market_price": 300.0, "market_value": 15000.0,
             "currency": "USD", "average_price": 250.0, "unrealized_pnl": 2500.0, "asset_class": "STK"},
            {"contract_description": "005380 @KRX", "position": 1, "market_price": 1000000, "market_value": 1000000,
             "currency": "KRW", "average_price": 1500000, "unrealized_pnl": -500000, "asset_class": "STK"},
            {"contract_description": "ABCDF @PINK", "position": 0, "market_price": 2.8, "market_value": 0,
             "currency": "USD", "average_price": 0, "unrealized_pnl": 0, "asset_class": "STK"}],
        "summary": {"currency": "USD", "net_liquidation": 9500.0, "total_cash_value": -6250.0},
        "balances": [{"currency": "BASE", "exchange_rate": 1}, {"currency": "USD", "exchange_rate": 1},
                     {"currency": "KRW", "exchange_rate": 0.00075}],
        "trades": [{"trade_id": "x.1", "symbol": "AMZN", "sec_type": "STK", "currency": "USD", "side": "BUY",
                    "size": 5, "price": 290.0, "trade_time": f"{trade_day}T17:11:53Z", "commission": 0.35,
                    "realized_pnl": 0}],
    }
    path = tmp_path / "live.json"
    path.write_text(json.dumps(read), encoding="utf-8")
    return path


def test_live_read_stands_in_until_flex_covers_it(conn, tmp_path):
    first = sync_live.run(conn, "agent:t", _live_read(tmp_path, "2026-11-19"))
    assert first["positions"] == 2 and first["new_trades"] == 1
    held = {p["symbol"]: p for p in portfolio.current_positions(conn)}
    assert set(held) == {"AMZN", "005380.KS"} and held["005380.KS"]["value_usd"] == pytest.approx(750.0)
    trade = store.one(conn, "SELECT * FROM trades WHERE source = 'live'")
    assert trade["trade_date"] == "2026-11-19" and trade["commission"] == pytest.approx(-0.35)
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)  # statement through 2026-11-19 replaces the live rows
    assert store.one(conn, "SELECT COUNT(*) n FROM trades WHERE source = 'live'")["n"] == 0
    again = sync_live.run(conn, "agent:t", _live_read(tmp_path, "2026-11-19"))
    assert again["new_trades"] == 0  # covered by Flex, so skipped
    assert sync_live.run(conn, "agent:t", _live_read(tmp_path, "2026-11-20"))["new_trades"] == 1
    store.insert(conn, "system", "syncs", {"account_id": "ibkr", "source": "flex", "started_at": store.now_iso(),
                                           "status": "failed", "actor": "system"})
    sync_live.run(conn, "agent:t", _live_read(tmp_path, "2026-11-20"))
    assert any(i["kind"] == "sync" and "failed" in i["title"] for i in health.items(conn, portfolio.snapshot(conn)))


def test_statement_deposits_import_once_and_set_gain(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)  # equity 9,000 USD
    rows = [{"day": "2024-02-22", "amount": 100, "currency": "GBP", "amount_usd": 125.0},
            {"day": "2024-02-22", "amount": 100, "currency": "GBP", "amount_usd": 125.0},  # same day and amount twice
            {"day": "2025-03-01", "amount": 8000, "currency": "USD", "amount_usd": 8000.0}]
    assert actions.import_deposits(conn, "agent:t", "ibkr", rows, "test statement") == 3
    assert actions.import_deposits(conn, "agent:t", "ibkr", rows, "test statement") == 0
    m = views.money_in(conn, "ibkr")
    assert m["first_deposit"] == "2024-02-22" and m["net_deposits_usd"] == pytest.approx(8250.0)
    assert m["gain_usd"] == pytest.approx(750.0)
    assert [y["year"] for y in m["by_year"]] == ["2024", "2025"]
    assert "net deposits 8,250 USD" in views.brief(conn)
    with pytest.raises(ValueError, match="source"):
        actions.import_deposits(conn, "agent:t", "ibkr", rows, " ")


def test_portfolio_merges_options_into_underlying(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    snap = portfolio.snapshot(conn)
    g = next(h for h in snap["holdings"] if h["symbol"] == "AMZN")
    assert g["value_usd"] == pytest.approx(8750.0) and g["options_usd"] == pytest.approx(-1250.0)
    assert snap["accessible_equity_usd"] == pytest.approx(9000.0)


def test_look_through_adds_etf_exposure(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    actions.load_etf(conn, "agent:test", "QQQ", {"AMZN": 0.1}, "2026-11-01", "issuer file")
    g = next(h for h in portfolio.holdings(conn) if h["symbol"] == "AMZN")
    assert g["indirect_usd"] == pytest.approx(600.0)


def test_every_write_is_audited(conn):
    before = conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    actions.add_note(conn, "agent:scout", "AMZN", "Cloud growth slowed")
    row = store.one(conn, "SELECT * FROM changes ORDER BY id DESC LIMIT 1")
    assert conn.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == before + 1
    assert row["actor"] == "agent:scout" and row["tbl"] == "notes"


def test_agents_cannot_write_owner_records(conn):
    with pytest.raises(actions.Forbidden):
        actions.set_thesis(conn, "agent:x", "AMZN", "because")
    with pytest.raises(actions.Forbidden):
        actions.add_decision(conn, "agent:x", "AMZN", "buy", "because")
    with pytest.raises(ValueError):
        store.check_actor("robot")


def test_accepting_a_proposal_writes_a_new_thesis_version(conn):
    actions.set_thesis(conn, "owner", "AMZN", "Search moat", conviction=4)
    pid = actions.propose_thesis(conn, "agent:x", "AMZN", "Add cloud", why_own="Search moat and cloud",
                                 sell_triggers=["Cloud margin falls two quarters"])
    actions.resolve_note(conn, "owner", pid, accept=True)
    th = health.current_thesis(conn, "AMZN")
    assert th["version"] == 2 and th["why_own"] == "Search moat and cloud" and th["conviction"] == 4
    assert store.one(conn, "SELECT text FROM sell_triggers")["text"].startswith("Cloud margin")


def test_health_flags_concentration_and_leverage(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    kinds = {i["kind"] for i in health.items(conn)}
    assert {"concentration", "leverage"} <= kinds


def test_thesis_max_weight_replaces_the_name_cap(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    conc = lambda: [i for i in health.items(conn) if i["kind"] == "concentration"]
    actions.set_thesis(conn, "owner", "AMZN", "Core holding", conviction=5, max_weight=1.0)
    assert conc() == []
    actions.set_thesis(conn, "owner", "AMZN", "Core holding", conviction=5, max_weight=0.5)
    assert [i["title"] for i in conc()] == ["AMZN is 59.3% of positions, own max 50%"]


def test_cli_json_and_agent_refusal(conn, capsys):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    assert main(["--json", "status"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["top_holdings"][0]["symbol"] == "AMZN"
    assert main(["--actor", "agent:x", "decision", "buy", "AMZN", "--reason", "x"]) == 2
    assert "Only the owner" in capsys.readouterr().err
    assert views.brief(conn).startswith("# Portfolio brief")


def test_edgar_parsing_keeps_full_years_and_latest_restatement():
    from invest import edgar
    sub = {"filings": {"recent": {"form": ["10-K", "8-K", "10-Q"], "filingDate": ["2026-02-04", "2026-01-01", "2025-10-29"],
                                  "reportDate": ["2025-12-31", "2025-12-31", "2025-09-30"],
                                  "accessionNumber": ["0001652044-26-000012", "x", "0001652044-25-000099"],
                                  "primaryDocument": ["goog-20251231.htm", "x.htm", "goog-20250930.htm"]}}}
    fl = edgar.filings_from("AMZN", 1652044, sub)
    assert [f["form"] for f in fl] == ["10-K"] and fl[0]["fiscal_year"] == 2025
    assert fl[0]["url"].endswith("/1652044/000165204426000012/goog-20251231.htm")
    year = {"start": "2025-01-01", "end": "2025-12-31", "fp": "FY", "form": "10-K"}
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {**year, "val": 100, "filed": "2026-02-04"},
        {**year, "val": 101, "filed": "2027-02-04"},                         # restated later: wins
        {"start": "2025-10-01", "end": "2025-12-31", "fp": "FY", "form": "10-K", "val": 30, "filed": "2026-02-04"},
    ]}}}}}
    ms = edgar.metrics_from("AMZN", facts, "system")
    assert [(m["key"], m["period"], m["value"]) for m in ms] == [("revenue", "FY2025", 101.0)]


def test_snapshot_scope_keeps_one_account(conn):
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)
    actions.manual_snapshot(conn, "owner", "backup", [{"symbol": "MSFT", "quantity": 2, "price": 400}],
                            "2026-01-01", cash_usd=100)
    actions.set_balance(conn, "owner", "pension", 1000, 0.25, as_of="2026-01-01")
    full = portfolio.snapshot(conn)
    assert full["scope"] == "all" and "MSFT" in {h["symbol"] for h in full["holdings"]}
    assert full["net_worth_usd"] == pytest.approx(9000 + 900 + 250)
    ibkr = portfolio.snapshot(conn, "ibkr")
    assert ibkr["scope"] == "ibkr" and [a["id"] for a in ibkr["accounts"]] == ["ibkr"]
    assert "MSFT" not in {h["symbol"] for h in ibkr["holdings"]}
    assert ibkr["net_worth_usd"] == pytest.approx(9000) and ibkr["locked_usd"] == 0
    assert sum(h["weight"] for h in ibkr["holdings"]) == pytest.approx(1.0)


def _edgar_year(conn, sym, fy, unit="USD", **vals):
    for k, v in vals.items():
        store.insert(conn, "system", "metrics", {"symbol": sym, "key": k, "period": f"FY{fy}", "value": v,
                                                  "unit": "USD per share" if k == "eps_diluted" else ("shares" if k == "shares_diluted" else unit),
                                                  "source": "SEC EDGAR", "recorded_at": "2026-11-22", "author": "system"})


def test_value_figures_and_dcf():
    from invest import value

    # 100 a share of FCF, no growth, 10% discount, 10x exit: 10 years of 100 discounted plus 1000 at year 10.
    flat = value.dcf(100, 0, 0, 0.10, 10)
    assert flat == pytest.approx(sum(100 / 1.1 ** y for y in range(1, 11)) + 1000 / 1.1 ** 10)
    g = value.implied_growth(value.dcf(5, 0.07, 0.07, 0.1, 15), 5, 0.1, 15)
    assert g == pytest.approx(0.07, abs=1e-6)
    assert value.implied_growth(100, -1, 0.1, 15) is None


def test_value_ratios_and_currency_guard(conn):
    from invest import value

    _edgar_year(conn, "ACME", 2023, revenue=1000, net_income=100, eps_diluted=1.0, operating_cash_flow=150, capex=50,
                equity=500, shares_diluted=100, cash=80, long_term_debt=30)
    _edgar_year(conn, "ACME", 2025, revenue=1210, net_income=121, eps_diluted=1.21, operating_cash_flow=170, capex=50,
                equity=600, shares_diluted=90, cash=100, long_term_debt=20)
    f = value.figures(conn, "ACME", {"price": 24.2, "currency": "USD"})
    assert f["pe"] == pytest.approx(20) and f["revenue_cagr"] == pytest.approx(0.10)
    assert f["fcf_yield"] == pytest.approx((120 / 90) / 24.2) and f["net_cash"] == 80
    assert f["share_change"] < 0 and f["price_comparable"]
    assert value.figures(conn, "ACME", {"price": 24.2, "currency": "TWD"}).get("pe") is None


def test_only_the_owner_saves_a_valuation_and_mos_follows_it(conn):
    from invest import value

    with pytest.raises(actions.Forbidden):
        actions.save_valuation(conn, "agent:x", "ACME", 2.0, 0.05, 0.03, 0.1, 15)
    r = actions.save_valuation(conn, "owner", "ACME", 2.0, 0.05, 0.03, 0.1, 15, price=20.0)
    s = value.summary(conn, "ACME", {"price": 20.0, "currency": "USD"})
    assert s["intrinsic"] == pytest.approx(r["intrinsic"]) and s["margin_of_safety"] == pytest.approx(1 - 20 / r["intrinsic"])


def test_edgar_share_counts_come_from_the_newest_filing():
    from invest import edgar

    def fact(end, val, accn, filed):
        return {"fp": "FY", "form": "10-K", "start": f"{int(end[:4])}-01-01", "end": end, "val": val, "accn": accn, "filed": filed}

    facts = {"facts": {"us-gaap": {"WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
        fact("2022-12-31", 2.5e9, "old", "2023-02-01"),       # before a 10-for-1 split, only in the old filing
        fact("2023-12-31", 24.8e9, "new", "2025-02-01"),
        fact("2024-12-31", 24.6e9, "new", "2025-02-01")]}}}}}
    rows = edgar.metrics_from("NVDA", facts, "system")
    assert sorted(r["period"] for r in rows if r["key"] == "shares_diluted") == ["FY2023", "FY2024"]


def test_page_scripts_never_hide_browser_globals():
    # A page-local `const window = ...` made window.invest undefined on the Reviews page, so every
    # review mark there failed after saving. Names here must stay the browser's own.
    import re
    pattern = re.compile(r"\b(?:const|let|var|function)\s+(window|document|location|history|navigator|localStorage|fetch|console)\b")
    hits = [f"{p.name}:{n}: {line.strip()}" for p in (Path(__file__).parents[1] / "static" / "js").rglob("*.js")
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if pattern.search(line)]
    assert not hits, hits


def test_statement_import_skips_flex_days_and_reruns_once(conn):
    from invest.importers import ibkr_statement
    sync_ibkr.run(conn, "system", xml_file=FIXTURE)     # Flex trades begin on the fixture's trade date
    first_flex = store.one(conn, "SELECT MIN(trade_date) d FROM trades")["d"]
    rows = [["", "Symbol", "Date/Time", "Quantity", "T. Price", "C. Price", "Proceeds", "Comm/Fee", "Basis",
             "Realized P/L", "MTM P/L", "Code"], ["", "Stocks"], ["", "USD"],
            ["", "MSFT", "2024-04-22, 10:00:00", "1", "400.0000", "405.0000", "-400.00", "-1.00", "401.00", "0.00", "5.00", "O"],
            ["", "MSFT", f"{first_flex}, 10:00:00", "-1", "410.0000", "410.0000", "410.00", "-1.00", "-401.00", "8.00", "0", "C"],
            ["subtotal", "Total MSFT", "0", "", "", "10.00", "-2.00", "0", "8.00", "5.00", ""],
            ["", "Equity and Index Options"], ["", "USD"],
            ["", "AMZN 15NOV24 250 C", "2024-10-15, 10:00:00", "3", "1.5000", "", "-450.00", "-1.95", "", "0.00", "", "O"]]
    data = {"year": 2024, "tables": {"tblTransactions": rows, "tblCombInt": [
        ["", "Date", "Description", "Amount"], ["", "USD"], ["", "2024-06-04", "USD Debit Interest for May-2024", "-20.00"]]}}
    first = ibkr_statement.import_statement(conn, "agent:test", data)
    assert first["new_trades"] == 2 and first["new_interest_rows"] == 1   # the Flex-day MSFT sale is skipped
    assert ibkr_statement.import_statement(conn, "agent:test", data)["new_trades"] == 0
    opt = store.one(conn, "SELECT * FROM trades WHERE symbol LIKE 'AMZN %'")
    assert opt["underlying"] == "AMZN" and opt["multiplier"] == 100 and opt["notional_usd"] == pytest.approx(450)
    assert store.one(conn, "SELECT day, interest_usd FROM interest_daily WHERE source = 'statement'") == \
        {"day": "2024-05-31", "interest_usd": -20.00}


def test_performance_extends_twr_without_counting_a_deposit(conn):
    from invest import performance
    conn.executemany("INSERT INTO nav_daily (account_id, day, nav_usd, source, twr_pct) VALUES ('ibkr',?,?,'t',?)",
                     [("2026-01-05", 1000.0, 0.0), ("2026-01-06", 1100.0, 10.0)])
    conn.executemany("INSERT INTO account_values (account_id, as_of, equity_usd, cash_usd, loan_usd, currency, actor) "
                     "VALUES ('ibkr',?,?,0,0,'USD','system')", [("2026-01-07", 1600.0), ("2026-01-08", 1440.0)])
    conn.execute("INSERT INTO cash_flows (account_id, external_id, day, kind, amount, currency, amount_usd, source) "
                 "VALUES ('ibkr','d1','2026-01-07','transfer',500,'USD',500,'t')")
    rows = performance.daily(conn)
    assert [round(r["index"], 4) for r in rows] == [1.0, 1.1, 1.1, 0.99]   # the 500 deposit is not a gain
    assert rows[-1]["put_in"] == 500 and rows[-1]["underwater"] == pytest.approx(-0.1)
    years = performance.yearly(rows)
    assert years == [{"year": 2026, "return": pytest.approx(-0.01), "partial": True, "nav_end": 1440.0}]


def test_costs_reprice_and_join_same_week_orders():
    from invest import costs
    assert costs._broker(costs.PRICING["stock_tiered"], 1, 300) == 0.35          # the minimum
    assert costs._broker(costs.PRICING["stock_tiered"], 1000, 50000) == pytest.approx(3.5)
    assert costs._broker(costs.PRICING["stock_fixed"], 1, 20) == pytest.approx(0.20)   # 1% of value caps it
    mk = lambda day, sh, val: {"day": day, "symbol": "X", "side": "BUY", "currency": "USD", "shares": sh,  # noqa: E731
                               "value": val, "cost": 0.36, "broker": 0.35, "regulatory": 0.0, "detail": True}
    os_ = [mk("2026-11-16", 10, 500), mk("2026-11-18", 10, 500), mk("2026-11-25", 10, 500)]
    j = costs.joinable(os_)
    assert j["groups"] == 1 and j["orders"] == 2 and j["saved"] == pytest.approx(0.35)
    rp = costs.repricing(os_)
    assert rp["plan_now"] == "Tiered" and rp["fixed"] == pytest.approx(3.0)


def test_projection_counts_deposits_and_the_call_level():
    import numpy as np
    from invest import performance
    flat = np.zeros(200)
    months, called_1y = performance.simulate(flat, 1000, 2000, 0.5, 1, 100, 50, 1, "2026-11-20")
    assert len(months) == 13 and months[-1]["p10"] == months[-1]["p90"] == pytest.approx(2200)
    assert months[-1]["call_level"] == pytest.approx(400) and called_1y == 0
    crash = np.full(200, -0.01)        # 1% down every day: equity falls below loan x k = 1000 within a year
    months, called_1y = performance.simulate(crash, 1500, 2000, 0.5, 1, 0, 20, 1, "2026-11-20")
    assert called_1y == 1 and months[1]["day"] == "2026-12-31"


def test_benchmark_replays_each_deposit_on_its_day_and_groups_fall_back_to_the_sector(monkeypatch):
    from invest import performance
    from invest.categories import group_of
    rows = [{"day": "2026-01-02", "put_in": 100.0}, {"day": "2026-01-05", "put_in": 100.0},
            {"day": "2026-01-06", "put_in": 300.0}]
    px = {"QQQ": [("2026-01-02", 10.0), ("2026-01-05", 20.0), ("2026-01-06", 20.0)], "SPY": []}
    monkeypatch.setattr(performance, "closes", lambda conn, sym: px[sym])
    b = performance.benchmarks(None, rows)
    assert "SPY" not in b
    assert b["QQQ"]["ret"] == [0, 1, 1]
    assert b["QQQ"]["value"] == [pytest.approx(100), pytest.approx(200), pytest.approx(400)]   # 10 units, then 10 more at 20
    assert group_of("ZZSPACE", "Communication Services", {"ZZSPACE": "Space"}) == "Space"
    assert group_of("ZZNEW", "Health Care", {"ZZSPACE": "Space"}) == "Health Care"
    assert group_of("ZZNEW", None) == "Other" and group_of("ZZNEW", "Not tagged") == "Other"


def test_plan_sells_in_order_at_the_price_where_the_room_meets_the_worst_day():
    from invest import plan
    names = [{"symbol": "G", "value": 50000.0, "rate": 0.3, "beta": 1.0},
             {"symbol": "A", "value": 3000.0, "rate": 0.3, "beta": 0.2},
             {"symbol": "B", "value": 2000.0, "rate": 0.3, "beta": 0.5}]
    order = [{"symbols": ["A"], "label": "A", "why": ""}, {"symbols": ["X"], "label": "X", "why": ""},
             {"symbols": ["B"], "label": "B", "why": ""}]
    cash, need = -32000.0, 0.126
    assert plan.room(cash, names, 0) > need
    r = plan.ladder(cash, names, 100.0, need, order, "G")
    held = [s for s in r["steps"] if s["held"]]
    assert [s["label"] for s in held] == ["A", "B"] and not r["steps"][1]["held"]
    assert held[0]["price"] >= held[1]["price"]
    # at each sale price the room had just shrunk to the worst day, and the sale gives it back
    x0 = held[0]["fall"]
    assert abs(plan.room(cash, names, x0) - need) < 1e-6
    # a sale that leaves too little room is joined by the next one at the same price
    for s, after in zip(held, held[1:]):
        assert s["room_after"] >= need or after["fall"] == s["fall"]
    # once only G is left, each trim brings the room back to at least the worst day
    assert r["trims"] and all(t["sell"] >= 0 for t in r["trims"])
    assert r["trims"][0]["price"] <= held[-1]["price"]


class _Resp:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def test_fetch_xml_polls_past_the_sendrequest_budget():
    """[1019] on GetStatement keeps polling the same reference code beyond the SendRequest retries."""
    sent = '<FlexStatementResponse><Status>Success</Status><ReferenceCode>R1</ReferenceCode><Url>https://x/get</Url></FlexStatementResponse>'
    busy = '<FlexStatementResponse><Status>Warn</Status><ErrorCode>1019</ErrorCode><ErrorMessage>in progress</ErrorMessage></FlexStatementResponse>'
    replies = [sent] + [busy] * (len(flex.BACKOFF) + 3) + ["<FlexQueryResponse/>"]
    calls, waits = [], []

    def get(url, params, **_):
        calls.append((url, params["q"]))
        return _Resp(replies.pop(0))

    assert flex.fetch_xml("tok", "Q", sleep=waits.append, get=get) == "<FlexQueryResponse/>"
    assert calls[0] == (flex.SEND_URL, "Q") and sum(u == flex.SEND_URL for u, _ in calls) == 1
    assert all(q == "R1" for _, q in calls[1:])
    assert waits == flex.POLL[:len(flex.BACKOFF) + 3]


def test_fetch_xml_gives_up_after_the_poll_budget():
    sent = '<FlexStatementResponse><Status>Success</Status><ReferenceCode>R1</ReferenceCode><Url>https://x/get</Url></FlexStatementResponse>'
    busy = '<FlexStatementResponse><Status>Warn</Status><ErrorCode>1019</ErrorCode><ErrorMessage>in progress</ErrorMessage></FlexStatementResponse>'
    replies = iter([sent] + [busy] * 100)
    with pytest.raises(flex.FlexError, match="GetStatement retries.*1019"):
        flex.fetch_xml("tok", "Q", sleep=lambda s: None, get=lambda *a, **k: _Resp(next(replies)))
