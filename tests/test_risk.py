import datetime as dt

import pytest
from conftest import make_accounts

from invest import risk

NAMES = [
    {"symbol": "AMZN", "value": 50000.0, "beta": 1.0, "rate": 0.25},
    {"symbol": "META", "value": 4000.0, "beta": 0.5, "rate": 0.25},
    {"symbol": "SMALL", "value": 3000.0, "beta": 1.6, "rate": 0.40},
]
CASH = -34000.0


def test_drawdown_episodes_find_depth_and_recovery():
    series = [("2020-01-01", 100), ("2020-01-02", 80), ("2020-01-03", 50), ("2020-01-04", 101),
              ("2020-01-05", 90), ("2020-01-06", 95)]
    eps = risk.drawdown_episodes(series)
    assert eps[0]["depth"] == pytest.approx(-0.5)
    assert eps[0]["trough_day"] == "2020-01-03" and eps[0]["recovered_day"] == "2020-01-04"
    assert eps[0]["days_to_recover"] == 1
    assert eps[1]["peak_day"] == "2020-01-04" and eps[1]["recovered_day"] is None   # still open


def test_call_fall_matches_a_brute_sweep():
    f = risk.call_fall(CASH, NAMES)
    sweep = next(i / 100000 for i in range(100001) if risk.state(CASH, NAMES, i / 100000)["cushion"] <= 0)
    assert f == pytest.approx(sweep, abs=2e-5)
    assert risk.state(CASH, NAMES, f)["cushion"] == pytest.approx(0, abs=1e-6)


def test_call_fall_crosses_a_kink_where_a_name_hits_zero():
    names = [{"symbol": "X", "value": 100.0, "beta": 1.0, "rate": 0.3},
             {"symbol": "Y", "value": 100.0, "beta": 4.0, "rate": 0.3}]   # Y is gone at a 25% fall
    f = risk.call_fall(-40.0, names)
    assert f == pytest.approx(1 - 40 / 70)       # past the kink only X is left: -40 + 0.7 * 100 * (1 - f) = 0
    assert risk.state(-40.0, names, f)["cushion"] == pytest.approx(0, abs=1e-9)


def test_no_loan_means_no_call():
    assert risk.call_fall(1000.0, NAMES) is None


@pytest.mark.parametrize("way", ["deposit", "sell_stock", "sell_all"])
def test_each_defence_leaves_the_cushion_at_zero(way):
    f = 0.6
    d = risk.defend(CASH, NAMES, "AMZN", f)
    assert d["needed"]
    cash, names = CASH, [dict(n) for n in NAMES]
    if way == "deposit":
        cash += d["deposit"]
    elif way == "sell_stock":
        cash += d["sell_stock"]
        names[0]["value"] -= d["sell_stock"]
    else:
        total = sum(n["value"] for n in NAMES)
        k = d["sell_all"] / total
        cash += d["sell_all"]
        for n in names:
            n["value"] *= 1 - k
    assert risk.state(cash, names, f)["cushion"] == pytest.approx(0, abs=1e-6)


def test_weekly_beta_of_a_double_mover_is_two():
    fridays = []
    d = dt.date(2024, 1, 5)
    while len(fridays) < 60:
        fridays.append(d.isoformat())
        d += dt.timedelta(days=7)
    stock, other, px, po = [], [], 100.0, 100.0
    for i, day in enumerate(fridays):
        r = 0.02 if i % 3 else -0.03
        px *= 1 + r
        po *= 1 + 2 * r
        stock.append((day, px))
        other.append((day, po))
    b, weeks = risk.beta(stock, other, "2000-01-01")
    assert weeks == 59 and b == pytest.approx(2.0)


def test_calibration_needs_every_field(tmp_path, monkeypatch):
    from invest import store
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    conn = store.connect()
    make_accounts(conn)
    with pytest.raises(ValueError):
        risk.save_calibration(conn, "agent:test", 100.0, 0.0, "2026-11-22", "portal")
    risk.save_calibration(conn, "agent:test", 310.0, 1000.0, "2026-11-22", "portal")
    assert risk.calibration(conn)["maintenance"] == 310.0
