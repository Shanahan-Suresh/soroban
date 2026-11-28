"""What trading has cost the IBKR account and why: commission by kind and month, cost per order, the option
result before and after costs, same-week orders that could have been one, Fixed against Tiered pricing,
and margin interest against putting money in.

Commission is stored in each trade's currency, so every sum multiplies by `fx_to_usd`. IBKR's realized P/L
is after commission on both legs, so an option result before costs adds the commission back.

An "order" here is every fill of one symbol and side on one day: IBKR charges its minimum per order, and the
statements do not carry order ids for the older trades.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta

from . import fx, store
from .risk import book, loan_rate

# IBKR Pro, US stocks and US options, lowest volume tier. Read 2026-11-22 from
# interactivebrokers.com.au/en/pricing/commissions-stocks.php and commissions-options.php.
# Fixed includes exchange and clearing fees; transaction fees on sales (SEC, FINRA TAF) pass through on both.
# US options are offered on Tiered only.
PRICING = {
    "stock_tiered": {"per_share": 0.0035, "min": 0.35, "max_pct": 0.01},
    "stock_fixed": {"per_share": 0.005, "min": 1.00, "max_pct": 0.01},
    "option_tiered": {"per_contract": 0.65, "low_premium": 0.50, "lowest_premium": 0.25, "min": 1.00},
    "source": "IBKR Pro pricing pages (interactivebrokers.com.au), read 2026-11-22",
}
SIZE_BANDS = [0, 250, 500, 1000, 2500, 5000, 10000, float("inf")]


def _broker(plan: dict, shares: float, value: float) -> float:
    fee = max(plan["min"], plan["per_share"] * shares)
    return min(fee, plan["max_pct"] * value) if value > 0 else fee


def _fees(t: dict) -> dict:
    try:
        return json.loads(t["fees_detail"]) if t.get("fees_detail") else {}
    except ValueError:
        return {}


def _trades(conn, account_id: str) -> list[dict]:
    out = store.rows(conn, "SELECT trade_date, symbol, underlying, side, quantity, price, currency, fx_to_usd, commission, "
                           "realized_usd, asset_class, multiplier, notional_usd, fees_detail, source FROM trades "
                           "WHERE account_id = ? ORDER BY trade_date", (account_id,))
    for t in out:
        fx = t["fx_to_usd"] or 1.0
        t["cost"] = -(t["commission"] or 0) * fx
        t["realized"] = (t["realized_usd"] or 0) * fx
        t["value"] = t["notional_usd"] or abs(t["quantity"] * t["price"] * (t["multiplier"] or 1)) * fx
    return out


def orders(trades: list[dict]) -> list[dict]:
    """Fills of one symbol and side on one day, joined into one order."""
    by: dict[tuple, dict] = {}
    for t in trades:
        k = (t["trade_date"], t["symbol"], t["side"], t["asset_class"])
        o = by.setdefault(k, {"day": t["trade_date"], "symbol": t["symbol"], "underlying": t["underlying"],
                              "side": t["side"], "kind": t["asset_class"], "currency": t["currency"],
                              "shares": 0.0, "value": 0.0, "cost": 0.0, "broker": 0.0, "regulatory": 0.0,
                              "detail": True, "price": t["price"], "realized": 0.0})
        f = _fees(t)
        o["shares"] += t["quantity"]
        o["value"] += t["value"]
        o["cost"] += t["cost"]
        o["realized"] += t["realized"]
        o["detail"] = o["detail"] and bool(f)
        o["broker"] += -(f.get("broker") or 0)
        o["regulatory"] += -(f.get("regulatory") or 0)
    return list(by.values())


def _month(d: str) -> str:
    return d[:7]


def by_month(trades: list[dict], interest: list[dict]) -> list[dict]:
    m: dict[str, dict] = defaultdict(lambda: {"stocks": 0.0, "options": 0.0, "other": 0.0, "interest": 0.0,
                                              "stock_trades": 0, "option_trades": 0})
    for t in trades:
        row = m[_month(t["trade_date"])]
        if t["asset_class"] == "OPT":
            row["options"] += t["cost"]
            row["option_trades"] += 1
        elif t["asset_class"] == "STK":
            row["stocks"] += t["cost"]
            row["stock_trades"] += 1
        else:
            row["other"] += t["cost"]
    for i in interest:
        m[_month(i["day"])]["interest"] += -i["interest_usd"]
    if m:   # every month from the first to the last, empty ones included, so the chart's time axis is even
        y, mo = map(int, min(m).split("-"))
        while f"{y:04d}-{mo:02d}" < max(m):
            m[f"{y:04d}-{mo:02d}"]
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return [{"month": k, **v} for k, v in sorted(m.items())]


def size_bands(stock_orders: list[dict]) -> list[dict]:
    out = []
    for lo, hi in zip(SIZE_BANDS, SIZE_BANDS[1:]):
        os_ = [o for o in stock_orders if lo <= o["value"] < hi]
        value = sum(o["value"] for o in os_)
        cost = sum(o["cost"] for o in os_)
        out.append({"from": lo, "to": None if hi == float("inf") else hi, "orders": len(os_), "value": value,
                    "cost": cost, "cost_pct": cost / value if value else None})
    return out


def repricing(stock_orders: list[dict]) -> dict:
    """USD stock orders under each plan. Tiered adds the exchange, clearing and regulatory fees IBKR passed
    on; Fixed includes all but the transaction fees on sales."""
    usd = [o for o in stock_orders if o["currency"] == "USD"]
    tiered = fixed = actual = 0.0
    at_min_t = at_min_f = 0
    for o in usd:
        bt = _broker(PRICING["stock_tiered"], o["shares"], o["value"])
        bf = _broker(PRICING["stock_fixed"], o["shares"], o["value"])
        third = max(0.0, o["cost"] - o["broker"]) if o["detail"] else max(0.0, o["cost"] - bt)
        reg = o["regulatory"] if o["detail"] else 0.0
        tiered += bt + third
        fixed += bf + (reg if o["side"] == "SELL" else 0.0)
        actual += o["cost"]
        at_min_t += bt == PRICING["stock_tiered"]["min"]
        at_min_f += bf == PRICING["stock_fixed"]["min"]
    return {"orders": len(usd), "actual": actual, "tiered": tiered, "fixed": fixed,
            "orders_at_min_tiered": at_min_t, "orders_at_min_fixed": at_min_f,
            "plan_now": "Tiered" if abs(actual - tiered) <= abs(actual - fixed) else "Fixed"}


def joinable(stock_orders: list[dict]) -> dict:
    """USD stock orders of the same name and side in the same week, against one order for the lot."""
    weeks: dict[tuple, list[dict]] = defaultdict(list)
    for o in stock_orders:
        if o["currency"] == "USD":
            y, w, _ = date.fromisoformat(o["day"]).isocalendar()
            weeks[(o["symbol"], o["side"], y, w)].append(o)
    groups, saved = [], 0.0
    plan = PRICING["stock_tiered"]
    for (sym, side, y, w), os_ in weeks.items():
        if len(os_) < 2:
            continue
        paid = sum(_broker(plan, o["shares"], o["value"]) for o in os_)
        one = _broker(plan, sum(o["shares"] for o in os_), sum(o["value"] for o in os_))
        if paid - one > 0.005:
            saved += paid - one
            groups.append({"symbol": sym, "side": side, "week_of": os_[0]["day"], "orders": len(os_),
                           "value": sum(o["value"] for o in os_), "paid": paid, "as_one": one})
    groups.sort(key=lambda g: g["as_one"] - g["paid"])
    return {"groups": len(groups), "orders": sum(g["orders"] for g in groups), "saved": saved, "top": groups[:8]}


def options(trades: list[dict]) -> dict:
    opt = [t for t in trades if t["asset_class"] == "OPT"]
    cost = sum(t["cost"] for t in opt)
    contracts = sum(t["quantity"] for t in opt)
    premium = sum(t["value"] for t in opt)
    after = sum(t["realized"] for t in opt)
    net: dict[str, float] = defaultdict(float)
    for t in opt:
        net[t["symbol"]] += t["quantity"] if t["side"] == "BUY" else -t["quantity"]
    low = [t for t in opt if t["price"] < 0.10]
    by_under: dict[str, dict] = defaultdict(lambda: {"trades": 0, "cost": 0.0, "after": 0.0})
    for t in opt:
        u = by_under[t["underlying"]]
        u["trades"] += 1
        u["cost"] += t["cost"]
        u["after"] += t["realized"]
    under = sorted(({"underlying": k, **v, "before": v["after"] + v["cost"]} for k, v in by_under.items()),
                   key=lambda r: -r["cost"])
    return {"trades": len(opt), "contracts": contracts, "cost": cost, "premium": premium,
            "cost_per_contract": cost / contracts if contracts else None,
            "cost_pct_of_premium": cost / premium if premium else None,
            "result_after": after, "result_before": after + cost,
            "contracts_listed": len(net), "low_premium_trades": len(low),
            "low_premium_cost": sum(t["cost"] for t in low), "by_underlying": under[:10]}


def interest(conn, account_id: str, rows: list[dict]) -> dict:
    b = book(conn)
    rate = loan_rate(conn) / 100
    cap = store.get_rule(conn, "leverage_cap", 1.6)
    loan, equity, positions = b["loan"], b["equity"], b["positions"]
    to_cap = max(0.0, positions / cap - equity)
    year_ago = (date.fromisoformat(b["as_of"]) - timedelta(days=365)).isoformat() if b.get("as_of") else ""
    unposted = store.one(conn, "SELECT COALESCE(SUM(interest_usd), 0) s FROM interest_daily WHERE account_id = ? "
                               "AND source = 'flex' AND substr(day, 1, 7) = ?",
                         (account_id, (b.get("as_of") or "")[:7]))["s"]
    return {
        "total": -sum(r["interest_usd"] for r in rows),
        "last_12m": -sum(r["interest_usd"] for r in rows if r["day"] > year_ago),
        "accrued_this_month": -unposted, "rate": rate, "loan": loan, "equity": equity, "positions": positions,
        "leverage": positions / equity if equity else None, "leverage_cap": cap,
        "per_year_now": loan * rate, "per_1000": 1000 * rate,
        "deposit_to_cap": to_cap, "saved_at_cap": min(to_cap, loan) * rate,
    }


def findings(r: dict, m: fx.Money) -> list[dict]:
    """Plain facts with numbers, the biggest first: a figure, a short label, one line more, with money in the
    base currency (`m`). None is a buy or sell call."""
    out = []
    t, o, rp, j, i = r["totals"], r["options"], r["repricing"], r["joinable"], r["interest"]
    if o["trades"] and t["commission"]:
        out.append({"key": "options", "fig": f"{o['cost'] / t['commission']:.0%}",
                    "lab": "of all commission went on options",
                    "more": f"Options were {o['trades'] / t['trades']:.0%} of trades. After costs they "
                            f"{'made' if o['result_after'] >= 0 else 'lost'} {m(abs(o['result_after']))}."})
    out.append({"key": "interest", "fig": m.fig(i['per_year_now']),
                "lab": "of margin interest a year at today's loan",
                "more": f"{m(i['last_12m'])} in the last 12 months, against {m(t['commission_12m'])} of commission."})
    out.append({"key": "per_1000", "fig": m.fig(i['per_1000'], convert=False),
                "lab": f"less interest a year for each 1,000 {m.code} put in",
                "more": f"The loan is {m(i['loan'])} at {i['rate']:.2%}."})
    if i["deposit_to_cap"] > 0:
        out.append({"key": "cap", "fig": m.fig(i['deposit_to_cap']),
                    "lab": f"put in brings leverage to your {i['leverage_cap']:.1f}x cap",
                    "more": f"Leverage is {i['leverage']:.2f}x now. That saves about {m(i['saved_at_cap'])} a year."})
    if t["stocks"]:
        out.append({"key": "stocks", "fig": m.fig(t['stocks']),
                    "lab": "of commission on all stock trades together",
                    "more": f"{t['stock_cost_pct']:.2%} of the value traded. Bigger orders would save little."})
    if rp["orders"]:
        cheaper = "Tiered" if rp["tiered"] <= rp["fixed"] else "Fixed"
        out.append({"key": "plan", "fig": cheaper, "lab": "is the cheaper IBKR plan for your stock orders",
                    "more": f"You are on {rp['plan_now']}. Tiered {m(rp['tiered'])} against Fixed {m(rp['fixed'])} "
                            f"for the same {rp['orders']} US orders."})
    worst = max(r["months"], key=lambda m: m["stocks"] + m["options"] + m["other"], default=None)
    if worst:
        c = worst["stocks"] + worst["options"] + worst["other"]
        out.append({"key": "month", "fig": m.fig(c), "lab": f"of commission in {date.fromisoformat(worst['month'] + '-01'):%B %Y}, the costliest month",
                    "more": f"{worst['stock_trades'] + worst['option_trades']} trades, {worst['option_trades']} of them options."})
    for f in out:
        f["text"] = f"{f['fig']} {f['lab']}. {f['more']}"
    return out


def report(conn, account_id: str = "ibkr") -> dict:
    trades = _trades(conn, account_id)
    ints = store.rows(conn, "SELECT day, interest_usd FROM interest_daily WHERE account_id = ? ORDER BY day", (account_id,))
    os_ = orders(trades)
    stock = [o for o in os_ if o["kind"] == "STK"]
    last = trades[-1]["trade_date"] if trades else date.today().isoformat()
    year_ago = (date.fromisoformat(last) - timedelta(days=365)).isoformat()
    fees = store.one(conn, "SELECT COALESCE(SUM(amount_usd), 0) s FROM cash_flows WHERE account_id = ? AND kind = 'fee'",
                     (account_id,))["s"]
    commission = sum(t["cost"] for t in trades)
    stock_value = sum(o["value"] for o in stock)
    totals = {
        "trades": len(trades), "orders": len(os_), "commission": commission,
        "commission_12m": sum(t["cost"] for t in trades if t["trade_date"] > year_ago),
        "stocks": sum(t["cost"] for t in trades if t["asset_class"] == "STK"),
        "options": sum(t["cost"] for t in trades if t["asset_class"] == "OPT"),
        "other": sum(t["cost"] for t in trades if t["asset_class"] not in ("STK", "OPT")),
        "fees": -fees, "stock_value": stock_value,
        "stock_cost_pct": sum(o["cost"] for o in stock) / stock_value if stock_value else None,
        "stock_realized": sum(t["realized"] for t in trades if t["asset_class"] == "STK"),
        "from": trades[0]["trade_date"] if trades else None,
    }
    r = {"totals": totals, "months": by_month(trades, ints), "size_bands": size_bands(stock),
         "repricing": repricing(stock), "joinable": joinable(stock), "options": options(trades),
         "interest": interest(conn, account_id, ints), "pricing": PRICING}
    r["findings"] = findings(r, fx.Money(conn))
    return r
