"""The offline demo builds and every page reads it; the plan setting and stock groups keep their rules."""

import pytest
from conftest import make_accounts

from invest import actions, categories, demo, performance, plan, store, views


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(store, "DATA", tmp_path)
    c = store.connect()
    make_accounts(c)
    return c


def test_offline_demo_builds_and_every_route_reads_it(tmp_path, monkeypatch):
    path = tmp_path / "demo.db"
    out = demo.build(path, offline=True)
    assert out["prices"] == "seeded" and out["trades"] > 50
    with pytest.raises(ValueError, match="--replace"):
        demo.build(path, offline=True)
    monkeypatch.setenv("INVEST_DB", str(path))
    import server
    monkeypatch.setattr(server, "_local", __import__("threading").local())
    c = server.conn()
    for route, q in [("/api/overview", {"scope": "all"}), ("/api/accounts", {}), ("/api/health", {"scope": "all"}),
                     ("/api/costs", {}), ("/api/plan", {}), ("/api/results", {}), ("/api/performance", {}),
                     ("/api/risk", {}), ("/api/journal", {}), ("/api/ticker", {"symbol": "MSFT"})]:
        assert "no_flex" not in server.GETS[route](q), route
    months = len({d[:7] for d in (r["day"] for r in performance.daily(c))})
    m = views.money_in(c, "ibkr")
    assert m["net_deposits_usd"] == pytest.approx(demo.FIRST_DEPOSIT + demo.MONTHLY * (months - 1))
    assert plan.report(c)["symbol"] == "MSFT" and store.setting(c, "demo") == "1"


def test_demo_never_replaces_real_data(tmp_path, monkeypatch, conn):
    real = tmp_path / "t.db"                       # the fixture's DB: real data, no demo marker
    with pytest.raises(ValueError, match="not a demo DB"):
        demo.build(real, offline=True, replace=True)
    assert store.one(conn, "SELECT COUNT(*) n FROM accounts")["n"] == 3


def test_plan_setting_and_groups(conn):
    assert plan.report(conn).get("unset")
    with pytest.raises(actions.Forbidden):
        actions.set_plan(conn, "agent:x", {"core": "MSFT", "order": []})
    with pytest.raises(ValueError, match="core holding"):
        actions.set_plan(conn, "owner", {"core": "MSFT", "order": [{"symbols": ["MSFT"]}]})
    saved = actions.set_plan(conn, "owner", {"core": "msft", "order": [{"symbols": ["aapl", " "], "why": "first"}]})
    assert saved["core"] == "MSFT" and saved["order"] == [{"symbols": ["AAPL"], "label": "AAPL", "why": "first"}]
    assert saved["what_if_deposit"] == 1000 and saved["trim_rows"] == 5
    actions.set_plan(conn, "owner", None)
    assert plan.report(conn).get("unset")
    assert actions.import_groups(conn, "owner", {"Chips": ["nvda", "AMD"]}) == 2
    actions.set_group(conn, "agent:x", "AMD", None)
    groups = categories.load(conn)
    assert groups == {"NVDA": "Chips"}
