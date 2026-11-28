"""Crash map for one stock: where its history says it can fall, where IBKR then calls the margin loan,
and what it takes to survive that fall.

The model: every IBKR position moves when the crashing stock falls by `f` (a fraction of today's price).
The stock itself moves by -f, every other holding by -beta * f (its beta to the stock), never below zero.
Equity is cash plus positions; the loan is negative cash. IBKR liquidates when equity drops under the
maintenance requirement, the sum of each position's value times its maintenance rate.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from . import portfolio, store

BETA_YEARS = 2
MIN_BETA_WEEKS = 40       # fewer overlapping weeks than this: the name falls one for one with the stock
DEFAULT_EXTRA = 0.05      # the owner's scenario: the stock's worst historical fall plus 5 points
FALLBACK_RATE = 5.3       # % a year, when no interest has been stored yet


# History ------------------------------------------------------------------------------------------

def closes(conn, symbol: str) -> list[tuple[str, float]]:
    return [(r["day"], r["close"]) for r in
            store.rows(conn, "SELECT day, close FROM price_history WHERE symbol = ? ORDER BY day", (symbol,))]


def drawdown_episodes(series: list[tuple[str, float]]) -> list[dict]:
    """Every fall from a high to the next new high, deepest first. An episode still open at the end has
    no recovery date."""
    out, peak_day, peak, trough_day, trough = [], None, None, None, None
    for day, px in series:
        if peak is None or px >= peak:
            if peak is not None and trough < peak:
                out.append(_episode(peak_day, peak, trough_day, trough, day))
            peak_day, peak, trough_day, trough = day, px, day, px
        elif px < trough:
            trough_day, trough = day, px
    if peak is not None and trough < peak:
        out.append(_episode(peak_day, peak, trough_day, trough, None))
    return sorted(out, key=lambda e: e["depth"])


def _episode(peak_day, peak, trough_day, trough, recovered) -> dict:
    d = lambda s: date.fromisoformat(s)  # noqa: E731
    return {
        "peak_day": peak_day, "peak": peak, "trough_day": trough_day, "trough": trough,
        "depth": trough / peak - 1, "recovered_day": recovered,
        "days_down": (d(trough_day) - d(peak_day)).days,
        "days_to_recover": (d(recovered) - d(trough_day)).days if recovered else None,
    }


def drawdowns(conn, symbol: str, top: int = 5) -> dict:
    """The stock's deepest falls since listing and where it stands against its all-time high."""
    series = closes(conn, symbol)
    if not series:
        return {"symbol": symbol, "history": False}
    high_day, high = max(series, key=lambda p: p[1])
    episodes = drawdown_episodes(series)
    worst = episodes[0]["depth"] if episodes else 0.0
    return {
        "symbol": symbol, "history": True, "first_day": series[0][0], "last_day": series[-1][0],
        "last_close": series[-1][1], "high": high, "high_day": high_day,
        "from_high": series[-1][1] / high - 1, "worst": worst,
        "episodes": [e for e in episodes if e["depth"] <= -0.2][:top] or episodes[:top],
    }


def _weekly_returns(series: list[tuple[str, float]], since: str) -> dict[str, float]:
    """Friday-to-Friday returns keyed by the week's Monday. Weekly, not daily: Asian names
    close hours before New York, so their daily moves land a day late and daily betas read too low."""
    last: dict[str, float] = {}
    for day, px in series:
        if day < since:
            continue
        d = date.fromisoformat(day)
        last[(d - timedelta(days=d.weekday())).isoformat()] = px
    weeks = sorted(last)
    return {w: last[w] / last[p] - 1 for p, w in zip(weeks, weeks[1:])}


def beta(stock: list[tuple[str, float]], other: list[tuple[str, float]], since: str) -> tuple[float | None, int]:
    rs, ro = _weekly_returns(stock, since), _weekly_returns(other, since)
    common = sorted(set(rs) & set(ro))
    if len(common) < MIN_BETA_WEEKS:
        return None, len(common)
    xs, ys = [rs[w] for w in common], [ro[w] for w in common]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((x - mx) ** 2 for x in xs)
    if var == 0:
        return None, len(common)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var, len(common)


# The account --------------------------------------------------------------------------------------

def maintenance_rates(conn) -> tuple[float, dict[str, float]]:
    default = store.get_rule(conn, "maintenance_margin", 0.25)
    return default, {r["symbol"]: r["rate"] for r in store.rows(conn, "SELECT symbol, rate FROM margin_overrides")}


def calibration(conn) -> dict | None:
    row = store.one(conn, "SELECT value FROM settings WHERE key = 'margin_calibration'")
    return json.loads(row["value"]) if row else None


def save_calibration(conn, actor: str, maintenance: float, positions: float, day: str, source: str) -> dict:
    """The maintenance margin and gross position value IBKR's Balances page shows on one day."""
    if not (maintenance and positions and maintenance > 0 and positions > 0 and day and source):
        raise ValueError("maintenance, positions, day and source are all needed")
    date.fromisoformat(day)
    cal = {"maintenance": maintenance, "positions": positions, "day": day, "source": source}
    store.upsert(conn, store.check_actor(actor), "settings", {"key": "margin_calibration"},
                 {"value": json.dumps(cal)}, f"IBKR maintenance margin {maintenance:,.2f} on {day}")
    return cal


def loan_rate(conn) -> float:
    row = store.one(conn, "SELECT rate FROM interest_daily WHERE account_id = 'ibkr' AND currency = 'USD' "
                          "ORDER BY day DESC LIMIT 1")
    return row["rate"] if row and row["rate"] else FALLBACK_RATE


def book(conn) -> dict:
    """IBKR positions grouped by underlying, with cash (negative when borrowed) and each name's rate."""
    acct = next((a for a in portfolio.snapshot(conn, "ibkr")["accounts"] if a["id"] == "ibkr"), None)
    if not acct:
        raise ValueError("No IBKR account in the latest snapshot")
    default, overrides = maintenance_rates(conn)
    names: dict[str, dict] = {}
    for p in portfolio.current_positions(conn):
        if p["account_id"] != "ibkr":
            continue
        n = names.setdefault(p["underlying"], {"symbol": p["underlying"], "value": 0.0, "price": None,
                                               "rate": overrides.get(p["underlying"], default)})
        n["value"] += p["value_usd"] or 0.0
        if p["asset_class"] != "OPT":
            n["price"] = p["mark"]
            n["currency"] = p["currency"]
    positions = sum(n["value"] for n in names.values())
    # IBKR asks more than the flat rule for a concentrated or OTC holding and shows only the total. When
    # the owner's portal figure is saved, every rate is scaled so the model's total share matches it.
    cal, scale = calibration(conn), 1.0
    model = sum(n["rate"] * n["value"] for n in names.values()) / positions if positions else 0
    if cal and model:
        scale = (cal["maintenance"] / cal["positions"]) / model
        for n in names.values():
            n["rate"] = min(1.0, n["rate"] * scale)
    # The loan holds still between IBKR statements while the daily job moves prices, so equity is today's
    # positions plus the statement's cash, not the statement's equity.
    cash = acct.get("cash_usd") if acct.get("cash_usd") else acct["equity_usd"] - positions
    return {"equity": positions + cash, "positions": positions, "cash": cash,
            "loan": max(0.0, -cash), "as_of": acct.get("as_of"),
            "names": sorted(names.values(), key=lambda n: -n["value"]), "default_rate": default,
            "calibration": cal, "rate_scale": scale,
            "effective_rate": sum(n["rate"] * n["value"] for n in names.values()) / positions if positions else 0}


# The scenario maths -------------------------------------------------------------------------------

def state(cash: float, names: list[dict], f: float) -> dict:
    """Positions, equity and the maintenance requirement after the stock falls by f."""
    pos = req = 0.0
    for n in names:
        v = n["value"] * max(0.0, 1 - n["beta"] * f)
        pos += v
        req += v * n["rate"]
    return {"positions": pos, "equity": cash + pos, "required": req, "cushion": cash + pos - req}


def call_fall(cash: float, names: list[dict]) -> float | None:
    """The fall in the stock at which equity meets the requirement. Each name's value is linear in f until
    it reaches zero, so the cushion is piecewise linear: solve each piece in closed form."""
    if state(cash, names, 0)["cushion"] <= 0:
        return 0.0
    kinks = sorted({1 / n["beta"] for n in names if n["beta"] > 0 and 1 / n["beta"] < 1} | {0.0, 1.0})
    for lo, hi in zip(kinks, kinks[1:]):
        c_lo, c_hi = state(cash, names, lo)["cushion"], state(cash, names, hi)["cushion"]
        if c_lo > 0 >= c_hi:
            return lo + (hi - lo) * c_lo / (c_lo - c_hi)
    return None   # even a fall to zero leaves equity above the requirement


def defend(cash: float, names: list[dict], stock: str, f: float) -> dict:
    """What it takes, done now, for the cushion to stay at or above zero after a fall of f.

    deposit: cash in, so the loan shrinks one for one.
    sell_stock: sell x of the stock; the loan falls by x and x of the stock no longer falls.
    sell_all: sell the same share k of every holding; the loan falls by k times all positions."""
    gap = -state(cash, names, f)["cushion"]
    if gap <= 0:
        return {"needed": False, "deposit": 0.0, "sell_stock": 0.0, "sell_all": 0.0, "sell_stock_short": False,
                "sell_all_short": False}
    s = next(n for n in names if n["symbol"] == stock)
    per_stock = 1 - (1 - s["rate"]) * max(0.0, 1 - f)          # cushion gained per dollar of the stock sold
    x = gap / per_stock
    total = sum(n["value"] for n in names)
    after = sum((1 - n["rate"]) * n["value"] * max(0.0, 1 - n["beta"] * f) for n in names)
    per_share = total - after                                  # cushion gained per unit share k sold
    k = gap / per_share if per_share > 0 else float("inf")
    return {"needed": True, "deposit": gap, "sell_stock": min(x, s["value"]), "sell_stock_short": x > s["value"],
            "sell_all": min(k, 1.0) * total, "sell_all_short": k > 1}


# The map ------------------------------------------------------------------------------------------

def crash_map(conn, symbol: str | None = None, fall: float | None = None, start: str = "ath",
              buffer: float = 0.0) -> dict:
    """Everything the Stress page draws for a crash in one IBKR holding.

    symbol: the crashing stock, the largest IBKR holding by default.
    fall: the fall from the starting point as a fraction; default the stock's worst fall plus 5 points.
    start: 'ath' measures the fall from the all-time high (so part of it may have happened already),
           'today' from today's price.
    buffer: extra fall, in points, the defences must also survive."""
    if start not in ("ath", "today"):
        raise ValueError("start must be ath or today")
    b = book(conn)
    stocks = [n for n in b["names"] if n["price"] is not None]
    if not stocks:
        raise ValueError("No IBKR stock positions")
    symbol = symbol or stocks[0]["symbol"]
    s = next((n for n in b["names"] if n["symbol"] == symbol), None)
    if s is None or s["price"] is None:
        raise ValueError(f"{symbol} is not an IBKR stock holding")
    dd = drawdowns(conn, symbol)
    worst = dd["worst"] if dd["history"] else -0.5
    scenario_fall = fall if fall is not None else min(0.95, -worst + DEFAULT_EXTRA)

    since = (date.today() - timedelta(days=365 * BETA_YEARS)).isoformat()
    stock_series = closes(conn, symbol)
    names = []
    for n in b["names"]:
        if n["symbol"] == symbol:
            bt, weeks, how = 1.0, None, "the stock"
        else:
            bt, weeks = beta(stock_series, closes(conn, n["symbol"]), since)
            how = "measured" if bt is not None else "one for one (too little history)"
            bt = bt if bt is not None else 1.0
        names.append({**n, "beta": bt, "beta_weeks": weeks, "beta_how": how,
                      "weight": n["value"] / b["positions"] if b["positions"] else 0})

    # Price the fall reaches, and the fall from today's price it means.
    price = s["price"]
    high = max(dd["high"], price) if dd["history"] else price
    def from_today(fall_from_start: float, where: str) -> tuple[float, float]:
        target = (high if where == "ath" else price) * (1 - fall_from_start)
        return target, max(0.0, 1 - target / price)

    def scenario(where: str) -> dict:
        target, f = from_today(scenario_fall, where)
        f_buf = min(1.0, f + buffer)
        after = state(b["cash"], names, f)
        return {"start": where, "target_price": target, "fall_from_today": f, "after": after,
                "called": after["cushion"] < 0, "defend": defend(b["cash"], names, symbol, f_buf),
                "defend_fall": f_buf}

    cf = call_fall(b["cash"], names)
    curve = []
    for i in range(0, 91):
        f = i / 100
        st = state(b["cash"], names, f)
        curve.append({"fall": f, "price": price * (1 - f), "equity": st["equity"], "required": st["required"]})
    rate = loan_rate(conn)
    sc = {"ath": scenario("ath"), "today": scenario("today")}
    for v in sc.values():
        d = v["defend"]
        v["interest_saved"] = {k: d[k] * rate / 100 for k in ("deposit", "sell_stock", "sell_all")}
    return {
        "symbol": symbol, "price": price, "as_of": b["as_of"], "choices": [n["symbol"] for n in stocks],
        "account": {k: b[k] for k in ("equity", "positions", "cash", "loan")},
        "maintenance_default": b["default_rate"], "maintenance_effective": b["effective_rate"],
        "calibration": b["calibration"], "loan_rate": rate,
        "history": dd, "scenario_fall": scenario_fall, "fall_is_default": fall is None,
        "extra": DEFAULT_EXTRA, "high": high,
        "names": [{k: n[k] for k in ("symbol", "value", "weight", "beta", "beta_weeks", "beta_how", "rate")}
                  for n in names],
        "call": None if cf is None else {"fall": cf, "price": price * (1 - cf),
                                         "from_high": price * (1 - cf) / high - 1},
        "scenario": sc[start], "other": sc["today" if start == "ath" else "ath"], "start": start,
        "buffer": buffer, "curve": curve,
    }


def maintenance_rate(conn) -> tuple[float, str]:
    """The maintenance rate to use for an even fall: IBKR's own figure when it is saved, else the rule."""
    cal = calibration(conn)
    if cal and cal.get("positions"):
        return cal["maintenance"] / cal["positions"], f"IBKR's own {cal['maintenance'] / cal['positions']:.0%} maintenance ({cal['day']})"
    rate = store.get_rule(conn, "maintenance_margin", 0.25)
    return rate, f"{rate:.0%} maintenance"


def call_summary(conn) -> dict | None:
    """The single-stock call for the largest IBKR holding, sized for the brief and the open-items list."""
    try:
        r = crash_map(conn)
    except Exception:  # noqa: BLE001 - no IBKR holdings or no price history yet
        return None
    if not r.get("call") or r["call"].get("fall") is None:
        return None
    h, s = r["history"], r["scenario"]
    return {"symbol": r["symbol"], "price": r["price"], "call_fall": r["call"]["fall"], "call_price": r["call"]["price"],
            "call_from_high": r["call"]["from_high"], "high": r["high"], "worst": h.get("worst"),
            "scenario_fall": r["scenario_fall"], "called": s["called"],
            "deposit": s["defend"].get("deposit"), "sell_stock": s["defend"].get("sell_stock")}
