"""The IBKR account's own history: how it grew, its worst falls, what was traded during them, and the
usual return and risk figures.

Returns are time-weighted, so a deposit is never counted as a gain. IBKR's own cumulative TWR
(PortfolioAnalyst, `nav_daily.twr_pct`) is the base. Days after the last PortfolioAnalyst read extend it from
Flex equity and dated transfers: r_t = (NAV_t - flow_t) / NAV_{t-1} - 1.
"""

from __future__ import annotations

import math
from calendar import monthrange
from datetime import date, timedelta

import numpy as np

from . import categories, fx, store
from .fetch import BENCHMARKS
from .risk import book, closes, drawdown_episodes, loan_rate

RISK_FREE = 0.04            # a year, roughly US T-bills over the account's life, for Sharpe and Sortino
MIN_FALL = -0.10            # falls shallower than this are not listed as episodes
BLOCK = 21                  # trading days per bootstrap block, about a month, so runs of bad days stay together
PATHS = 2000
BASES = {
    "inception": "the account's own days since it opened",
    "12m": "the account's own days in the last 12 months",
    "holdings": "today's holdings over their own last 20 years, at today's leverage",
}


def _weekday(d: str) -> bool:
    return date.fromisoformat(d).weekday() < 5


def transfers(conn, account_id: str = "ibkr", cv: fx.Converter | None = None) -> dict[str, float]:
    """Money put in (positive) or taken out by day, in US dollars, or in `cv`'s currency at each day's rate."""
    out: dict[str, float] = {}
    for r in store.rows(conn, "SELECT day, SUM(amount_usd) s FROM cash_flows WHERE account_id = ? AND kind = 'transfer' "
                              "GROUP BY day", (account_id,)):
        out[r["day"]] = r["s"] * (cv.factor(r["day"]) if cv else 1.0)
    return out


def daily(conn, account_id: str = "ibkr", ccy: str | None = None) -> list[dict]:
    """One row per trading day: NAV, money put in so far, and the TWR index (1.0 at inception), in `ccy`
    (the base currency when None). NAV and each deposit convert at their own day's rate, so the index also
    carries the exchange-rate move: in a base other than USD it is IBKR's index times S_t / S_0."""
    cv = fx.Converter(conn, ccy)
    f = cv.factor
    pa = store.rows(conn, "SELECT day, nav_usd, twr_pct FROM nav_daily WHERE account_id = ? ORDER BY day", (account_id,))
    flows = transfers(conn, account_id, cv)
    pa = [r for r in pa if _weekday(r["day"]) or r is pa[-1]]
    f0 = f(pa[0]["day"]) if pa else 1.0
    rows = [{"day": r["day"], "nav": r["nav_usd"] * f(r["day"]),
             "index": (1 + (r["twr_pct"] or 0) / 100) * f(r["day"]) / f0} for r in pa]
    last = rows[-1]["day"] if rows else ""
    for v in store.rows(conn, "SELECT as_of, equity_usd FROM account_values WHERE account_id = ? AND as_of > ? "
                              "ORDER BY as_of", (account_id, last)):
        nav = v["equity_usd"] * f(v["as_of"])
        if not rows:
            rows.append({"day": v["as_of"], "nav": nav, "index": 1.0})
            continue
        prev = rows[-1]
        r = (nav - flows.get(v["as_of"], 0.0)) / prev["nav"] - 1 if prev["nav"] else 0.0
        rows.append({"day": v["as_of"], "nav": nav, "index": prev["index"] * (1 + r)})
    put_in, days = 0.0, sorted(flows)
    i = 0
    peak = 0.0
    for row in rows:
        while i < len(days) and days[i] <= row["day"]:
            put_in += flows[days[i]]
            i += 1
        row["put_in"] = put_in
        peak = max(peak, row["index"])
        row["underwater"] = row["index"] / peak - 1
    return rows


def _activity(conn, start: str, end: str, account_id: str = "ibkr", rate: float = 1.0) -> dict:
    """What was done between two days, both included: trades by kind, costs, results and deposits. Money is
    in US dollars times `rate` (the base currency's rate on the last day)."""
    trades = store.rows(conn, "SELECT asset_class, side, notional_usd, commission, fx_to_usd, realized_usd "
                              "FROM trades WHERE account_id = ? AND trade_date BETWEEN ? AND ?", (account_id, start, end))
    by = lambda cls: [t for t in trades if t["asset_class"] == cls]  # noqa: E731
    stk = by("STK")
    usd = lambda t, k: (t[k] or 0) * (t["fx_to_usd"] or 1)  # noqa: E731
    put_in = store.one(conn, "SELECT COALESCE(SUM(amount_usd), 0) s FROM cash_flows WHERE account_id = ? AND "
                             "kind = 'transfer' AND day BETWEEN ? AND ?", (account_id, start, end))["s"]
    return {
        "stock_trades": len(stk), "option_trades": len(by("OPT")),
        "stock_bought": rate * sum(t["notional_usd"] or 0 for t in stk if t["side"] == "BUY"),
        "stock_sold": rate * sum(t["notional_usd"] or 0 for t in stk if t["side"] == "SELL"),
        "commission": -rate * sum(usd(t, "commission") for t in trades),
        "option_realized": rate * sum(usd(t, "realized_usd") for t in by("OPT")),
        "stock_realized": rate * sum(usd(t, "realized_usd") for t in stk),
        "put_in": rate * put_in,
    }


def episodes(conn, rows: list[dict], account_id: str = "ibkr", cv: fx.Converter | None = None) -> list[dict]:
    """Falls in the TWR index of 10% or more, deepest first, each with what was done on the way down and on
    the way back up."""
    nav = {r["day"]: r for r in rows}
    out = []
    for e in drawdown_episodes([(r["day"], r["index"]) for r in rows]):
        if e["depth"] > MIN_FALL:
            continue
        end = e["recovered_day"] or rows[-1]["day"]
        p, t = nav[e["peak_day"]], nav[e["trough_day"]]
        out.append({**e, "nav_peak": p["nav"], "nav_trough": t["nav"],
                    "money_lost": t["nav"] - p["nav"] - (t["put_in"] - p["put_in"]),
                    "falling": _activity(conn, e["peak_day"], e["trough_day"], account_id,
                                         cv.factor(e["trough_day"]) if cv else 1.0),
                    "recovering": _activity(conn, e["trough_day"], end, account_id, cv.factor(end) if cv else 1.0)})
    return out


def worst_days(conn, rows: list[dict], n: int = 5, account_id: str = "ibkr",
               cv: fx.Converter | None = None) -> list[dict]:
    days = [{"day": b["day"], "return": b["index"] / a["index"] - 1, "nav_before": a["nav"], "nav": b["nav"]}
            for a, b in zip(rows, rows[1:])]
    worst = sorted(days, key=lambda d: d["return"])[:n]
    for d in worst:
        d["activity"] = _activity(conn, d["day"], d["day"], account_id, cv.factor(d["day"]) if cv else 1.0)
    return worst


def stats(rows: list[dict], risk_free: float = RISK_FREE) -> dict:
    if len(rows) < 3:
        return {}
    rets = [b["index"] / a["index"] - 1 for a, b in zip(rows, rows[1:])]
    years = (date.fromisoformat(rows[-1]["day"]) - date.fromisoformat(rows[0]["day"])).days / 365.25
    total = rows[-1]["index"] / rows[0]["index"] - 1
    cagr = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else None
    mean = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(252)
    down = [min(0.0, r - risk_free / 252) for r in rets]
    dvol = math.sqrt(sum(d * d for d in down) / len(down)) * math.sqrt(252)
    max_dd = min(r["underwater"] for r in rows)
    ann = mean * 252
    return {
        "from": rows[0]["day"], "to": rows[-1]["day"], "years": years, "total_return": total, "cagr": cagr,
        "volatility": vol, "max_drawdown": max_dd, "risk_free": risk_free,
        "sharpe": (ann - risk_free) / vol if vol else None,
        "sortino": (ann - risk_free) / dvol if dvol else None,
        "calmar": cagr / -max_dd if cagr is not None and max_dd < 0 else None,
        "up_days": sum(r > 0 for r in rets) / len(rets),
    }


def yearly(rows: list[dict]) -> list[dict]:
    out, start = [], rows[0] if rows else None
    for a, b in zip(rows, rows[1:] + [None]):
        if b is None or b["day"][:4] != a["day"][:4]:
            out.append({"year": int(a["day"][:4]), "return": a["index"] / start["index"] - 1,
                        "partial": start is rows[0] or b is None, "nav_end": a["nav"]})
            start = a
    return out


def risk_free(conn) -> float:
    """A year's risk-free return for Sharpe and Sortino: the `risk_free_rate` setting, else RISK_FREE."""
    return float(store.setting(conn, "risk_free_rate") or RISK_FREE)


def report(conn, account_id: str = "ibkr") -> dict:
    """The Performance page, in the base currency: every figure is converted here, at each day's rate."""
    cv = fx.Converter(conn)
    rows = daily(conn, account_id, cv.ccy)
    if not rows:
        return {"rows": [], "currency": cv.ccy}
    return {
        "currency": cv.ccy, "rows": rows, "stats": stats(rows, risk_free(conn)), "years": yearly(rows),
        "episodes": episodes(conn, rows, account_id, cv),
        "worst_days": worst_days(conn, rows, account_id=account_id, cv=cv),
        "bench": benchmarks(conn, rows, cv),
        "source": "IBKR PortfolioAnalyst daily NAV and TWR, then Flex equity and transfers",
    }


def benchmarks(conn, rows: list[dict], cv: fx.Converter | None = None) -> dict:
    """QQQ and SPY on the account's own days: the return since the account opened, and what the same
    deposits and withdrawals would be worth had each gone into the fund on its day, with no loan. Closes
    are price only, so the funds' dividends (under 1.5% a year) are left out."""
    out = {}
    for sym in BENCHMARKS:
        cl = closes(conn, sym)
        if not cl:
            continue
        j, px, p0, units, prev_in = 0, None, None, 0.0, 0.0
        ret, value = [], []
        for r in rows:
            while j < len(cl) and cl[j][0] <= r["day"]:
                px = cl[j][1] * (cv.factor(cl[j][0]) if cv else 1.0)
                j += 1
            if px is None:
                ret.append(None)
                value.append(None)
                continue
            p0 = p0 or px
            units += (r["put_in"] - prev_in) / px
            prev_in = r["put_in"]
            ret.append(px / p0 - 1)
            value.append(units * px)
        out[sym] = {"ret": ret, "value": value}
    return out


def _closes_returns(conn, symbol: str, since: str) -> np.ndarray:
    cl = [c for d, c in closes(conn, symbol) if d >= since and c]
    return np.array([b / a - 1 for a, b in zip(cl, cl[1:])])


def _holdings_returns(conn) -> tuple[np.ndarray, str]:
    """Daily returns of today's IBKR holdings, weighted by value, over their last 20 years, then levered to
    today's leverage with today's loan rate taken off. A day counts when names holding half the value or more
    have a close."""
    b = book(conn)
    names = [n for n in b["names"] if n["value"] > 0]
    total = sum(n["value"] for n in names) or 1
    since = (date.today() - timedelta(days=365 * 20)).isoformat()
    per: dict[str, dict[str, float]] = {}
    for n in names:
        cl = [(d, c) for d, c in closes(conn, n["symbol"]) if d >= since and c]
        per[n["symbol"]] = {b2[0]: b2[1] / a[1] - 1 for a, b2 in zip(cl, cl[1:])}
    days = sorted({d for r in per.values() for d in r})
    out = []
    for d in days:
        have = [(n["value"], per[n["symbol"]][d]) for n in names if d in per[n["symbol"]]]
        w = sum(v for v, _ in have)
        if w >= total / 2:
            out.append(sum(v * r for v, r in have) / w)
    lev = b["positions"] / b["equity"] if b["equity"] > 0 else 1.0
    rate = loan_rate(conn) / 100
    rets = lev * np.array(out) - (lev - 1) * rate / 252
    return rets, days[0] if days else ""


def simulate(rets: np.ndarray, eq0: float, loan: float, k: float, years: int, monthly: float, paths: int,
             seed: int, start: str) -> tuple[list[dict], float | None]:
    """Month-end percentiles of equity over `years`, drawing month-long runs of `rets` at random. A path
    counts as called once its equity drops below (loan - money put in) x k, k = r / (1 - r) for the
    maintenance rate r. Returns the months (the start first) and the share called within a year."""
    rng = np.random.default_rng(seed)
    n_days = years * 12 * BLOCK
    starts = rng.integers(0, len(rets) - BLOCK, size=(paths, n_days // BLOCK))
    draw = rets[(starts[:, :, None] + np.arange(BLOCK)).reshape(paths, -1)]
    eq = np.full(paths, eq0, dtype=float)
    called = np.zeros(paths, dtype=bool)
    called_1y, put_in = None, 0.0
    first = date.fromisoformat(start)
    months = [{"day": start, "p10": eq0, "p25": eq0, "p50": eq0, "p75": eq0, "p90": eq0,
               "put_in": eq0, "call_level": loan * k, "called": 0.0}]
    for d in range(n_days):
        eq = np.maximum(0.0, eq * (1 + draw[:, d]))
        called |= eq < max(0.0, loan - put_in) * k
        if (d + 1) % BLOCK == 0:
            eq += monthly
            put_in += monthly
            m = (d + 1) // BLOCK
            y, mo = first.year + (first.month - 1 + m) // 12, (first.month - 1 + m) % 12 + 1
            q = np.percentile(eq, [10, 25, 50, 75, 90])
            months.append({"day": date(y, mo, monthrange(y, mo)[1]).isoformat(),
                           "p10": q[0], "p25": q[1], "p50": q[2], "p75": q[3], "p90": q[4],
                           "put_in": eq0 + put_in, "call_level": max(0.0, loan - put_in) * k,
                           "called": float(called.mean())})
            if m == 12:
                called_1y = float(called.mean())
    return months, called_1y


def project(conn, basis: str = "inception", years: int = 5, monthly: float = 0.0, paths: int = PATHS,
            seed: int = 7, account_id: str = "ibkr") -> dict:
    """Carry the past forward: draw month-long runs of past daily returns at random, 2,000 times, and
    follow the equity with a deposit at each month's end. A path is called when its equity drops below the
    level where IBKR's maintenance equals equity, with the loan at today's size less what was put in."""
    if basis not in BASES:
        raise ValueError(f"basis is one of {', '.join(BASES)}")
    years = max(1, min(10, int(years)))
    rows = daily(conn, account_id, "USD")      # margin math runs in the account's own dollars
    if basis == "holdings":
        rets, since = _holdings_returns(conn)
    else:
        idx = np.array([r["index"] for r in rows])
        rets = idx[1:] / idx[:-1] - 1
        since = rows[0]["day"]
        if basis == "12m":
            rets, since = rets[-252:], rows[max(0, len(rows) - 253)]["day"]
    if len(rets) < BLOCK * 3:
        return {"basis": basis, "error": "Not enough history for this basis."}
    b = book(conn)
    eq0, loan = b["equity"], b["loan"]
    k = b["effective_rate"] / (1 - b["effective_rate"])   # equity at the call = loan x r / (1 - r)
    months, called_1y = simulate(rets, eq0, loan, k, years, monthly, paths, seed, b["as_of"])
    bench = {}
    for sym in BENCHMARKS:      # the same money and deposits in the fund, no loan, drawn from the same stretch of days
        br = _closes_returns(conn, sym, since)
        if len(br) >= BLOCK * 3:
            bm, _ = simulate(br, eq0, 0.0, 0.0, years, monthly, paths, seed, b["as_of"])
            bench[sym] = {"p50": [m["p50"] for m in bm], "p10": [m["p10"] for m in bm], "p90": [m["p90"] for m in bm],
                          "yearly": float(np.prod(1 + br) ** (252 / len(br)) - 1)}
    put_in = monthly * years * 12
    end = months[-1]
    return {
        "basis": basis, "basis_text": BASES[basis], "years": years, "monthly": monthly, "paths": paths,
        "history_from": since, "history_days": int(len(rets)), "start_equity": eq0, "start_day": b["as_of"],
        "loan": loan, "call_level_now": loan * k,
        "months": months, "bench": bench,
        "end": end, "called_by_end": end["called"], "called_1y": called_1y,
        "median_yearly": (end["p50"] / (eq0 + put_in)) ** (1 / years) - 1 if eq0 + put_in > 0 and end["p50"] > 0 else None,
        "history_yearly": float(np.prod(1 + rets) ** (252 / len(rets)) - 1),
    }


def results(conn, account_id: str = "ibkr") -> dict:
    """Profit and loss by stock and by sector since the account opened: profit taken on stock sales and on
    options (both after commission), dividends after tax, and the gain or loss still open on what is held.
    Options count under the stock they are on. Each percent is the result over all the money spent buying
    (shares, option premium, or both), so a stock bought, sold and bought again counts each purchase."""
    from .portfolio import current_positions

    names: dict[str, dict] = {}

    def row(sym: str) -> dict:
        return names.setdefault(sym, {"symbol": sym, "stock_taken": 0.0, "options": 0.0, "dividends": 0.0,
                                      "open": 0.0, "value": 0.0, "trades": 0, "bought": 0.0, "opt_bought": 0.0})
    for t in store.rows(conn, "SELECT underlying, asset_class, side, notional_usd, realized_usd, fx_to_usd FROM trades "
                              "WHERE account_id = ? AND asset_class IN ('STK', 'OPT')", (account_id,)):
        r = row(t["underlying"])
        r["stock_taken" if t["asset_class"] == "STK" else "options"] += (t["realized_usd"] or 0) * (t["fx_to_usd"] or 1)
        r["trades"] += 1
        if t["side"] == "BUY":
            r["bought" if t["asset_class"] == "STK" else "opt_bought"] += abs(t["notional_usd"] or 0)
    for d in store.rows(conn, "SELECT symbol, SUM(amount_usd) s FROM cash_flows WHERE account_id = ? AND "
                              "kind IN ('dividend', 'withholding') AND symbol IS NOT NULL GROUP BY symbol", (account_id,)):
        row(d["symbol"])["dividends"] += d["s"]
    for p in current_positions(conn):
        if p["account_id"] != account_id:
            continue
        r = row(p["underlying"])
        r["open"] += p["unrealized_usd"] or 0
        r["value"] += p["value_usd"] or 0
    info = {i["symbol"]: i for i in store.rows(conn, "SELECT symbol, name, sector FROM instruments")}
    out = []
    for r in names.values():
        r["taken"] = r["stock_taken"] + r["options"] + r["dividends"]
        r["total"] = r["taken"] + r["open"]
        r["sector"] = (info.get(r["symbol"]) or {}).get("sector") or "Not tagged"
        r["name"] = (info.get(r["symbol"]) or {}).get("name")
        r["held"] = r["value"] > 0
        spent = r["bought"] + r["opt_bought"]
        r["pct"] = r["total"] / spent if spent >= 1 else None
        r["stock_pct"] = (r["stock_taken"] + r["open"] + r["dividends"]) / r["bought"] if r["bought"] >= 1 else None
        r["options_pct"] = r["options"] / r["opt_bought"] if r["opt_bought"] >= 1 else None
        out.append(r)
    out.sort(key=lambda r: -r["total"])
    groups = categories.load(conn)
    for r in out:
        r["group"] = categories.group_of(r["symbol"], r["sector"], groups)

    def by(key: str) -> list[dict]:
        acc: dict[str, dict] = {}
        for r in out:
            s = acc.setdefault(r[key], {"sector": r[key], "taken": 0.0, "open": 0.0, "total": 0.0, "spent": 0.0,
                                        "names": 0, "best": None, "worst": None})
            s["spent"] += r["bought"] + r["opt_bought"]
            s["bought"] = s.get("bought", 0.0) + r["bought"]
            s["stock"] = s.get("stock", 0.0) + r["stock_taken"] + r["open"] + r["dividends"]
            s["taken"] += r["taken"]
            s["open"] += r["open"]
            s["total"] += r["total"]
            s["names"] += 1
            if s["best"] is None or r["total"] > s["best"]["total"]:
                s["best"] = {"symbol": r["symbol"], "total": r["total"]}
            if s["worst"] is None or r["total"] < s["worst"]["total"]:
                s["worst"] = {"symbol": r["symbol"], "total": r["total"]}
        for s in acc.values():
            s["pct"] = s["total"] / s["spent"] if s["spent"] >= 1 else None
            s["stock_pct"] = s["stock"] / s["bought"] if s["bought"] >= 1 else None
        return sorted(acc.values(), key=lambda s: -s["total"])
    return {
        "names": out, "groups": by("group"), "sectors": by("sector"),
        "taken": sum(r["taken"] for r in out), "open": sum(r["open"] for r in out),
        "total": sum(r["total"] for r in out),
    }
