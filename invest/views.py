"""Read views for the page, the CLI and agents. Plain dicts, JSON-ready."""

from __future__ import annotations

import json
from datetime import date

from . import fx, health, portfolio, store, value


def _last_price(conn, symbol: str, positions: list[dict]) -> dict | None:
    """Newest known price: a synced mark or a fetched close, whichever is more recent."""
    best = None
    for p in positions:
        if p["underlying"] == symbol and p["asset_class"] != "OPT":
            best = {"price": p["mark"], "day": p["as_of"], "currency": p["currency"], "source": p["priced_from"]}
    row = store.one(conn, "SELECT * FROM prices WHERE symbol = ? ORDER BY day DESC LIMIT 1", (symbol,))
    if row and (best is None or (row["day"] or "") > (best["day"] or "")):
        best = {"price": row["close"], "day": row["day"], "currency": row["currency"], "source": row["source"]}
    return best


def ticker(conn, symbol: str, snap: dict | None = None) -> dict:
    symbol = symbol.upper()
    snap = snap or portfolio.snapshot(conn)
    holding = next((h for h in snap["holdings"] if h["symbol"] == symbol), None)
    inst = store.one(conn, "SELECT * FROM instruments WHERE symbol = ?", (symbol,))
    today = date.today()
    review = health.review_status(conn, holding or {"symbol": symbol, "type": (inst or {}).get("type", "stock")}, today)
    notes = store.rows(conn, "SELECT * FROM notes WHERE symbol = ? ORDER BY created_at DESC", (symbol,))
    for n in notes:
        n["payload"] = json.loads(n["payload"]) if n["payload"] else None
    in_etfs = store.rows(conn, """
        SELECT h.etf, h.weight, h.as_of, h.source FROM etf_holdings h
        JOIN (SELECT etf, MAX(as_of) AS as_of FROM etf_holdings GROUP BY etf) m ON m.etf = h.etf AND m.as_of = h.as_of
        WHERE h.constituent = ? ORDER BY h.weight DESC""", (symbol,))
    positions = portfolio.current_positions(conn)
    last_price = _last_price(conn, symbol, positions)
    fig = value.figures(conn, symbol, last_price)
    from .performance import results
    result = next((r for r in results(conn)["names"] if r["symbol"] == symbol), None)
    return {
        "symbol": symbol,
        "result": result,
        "instrument": inst,
        "holding": holding,
        "price": last_price,
        "value": fig,
        "valuation": value.current_valuation(conn, symbol),
        "valuation_inputs": value.suggested_inputs(fig),
        "thesis": health.current_thesis(conn, symbol),
        "thesis_history": store.rows(conn, "SELECT * FROM theses WHERE symbol = ? ORDER BY version DESC", (symbol,)),
        "triggers": store.rows(conn, "SELECT * FROM sell_triggers WHERE symbol = ? AND state != 'retired' "
                                     "ORDER BY id", (symbol,)),
        "review": review,
        "reviews": store.rows(conn, "SELECT * FROM reviews WHERE symbol = ? ORDER BY fiscal_year DESC, item",
                              (symbol,)),
        "filings": store.rows(conn, "SELECT * FROM filings WHERE symbol = ? ORDER BY period_end DESC LIMIT 12",
                              (symbol,)),
        "decisions": store.rows(conn, "SELECT * FROM decisions WHERE symbol = ? "
                                      "ORDER BY COALESCE(decided_on, '0000') DESC, id DESC", (symbol,)),
        "trades": store.rows(conn, "SELECT * FROM trades WHERE underlying = ? ORDER BY trade_date DESC, id DESC "
                                   "LIMIT 60", (symbol,)),
        "metrics": store.rows(conn, "SELECT * FROM metrics WHERE symbol = ? ORDER BY key, period DESC", (symbol,)),
        "notes": notes,
        "events": store.rows(conn, "SELECT * FROM events WHERE symbol = ? AND day >= ? ORDER BY day LIMIT 6",
                             (symbol, (today.replace(day=1)).isoformat())),
        "dividends_usd": (store.one(conn, "SELECT SUM(amount_usd) s FROM cash_flows WHERE symbol = ? "
                                          "AND kind IN ('dividend','withholding')", (symbol,)) or {}).get("s"),
        "in_etfs": in_etfs,
        "watch": store.one(conn, "SELECT * FROM watchlist WHERE symbol = ?", (symbol,)),
    }


def journal(conn) -> list[dict]:
    """Every decision with the price since, so past calls can be judged."""
    positions = portfolio.current_positions(conn)
    out = store.rows(conn, "SELECT * FROM decisions ORDER BY COALESCE(decided_on, '0000') DESC, id DESC")
    cache: dict[str, dict | None] = {}
    for d in out:
        if d["symbol"] not in cache:
            cache[d["symbol"]] = _last_price(conn, d["symbol"], positions)
        now = cache[d["symbol"]]
        d["price_now"] = now["price"] if now else None
        d["price_now_day"] = now["day"] if now else None
        if now and d["price"] and (d.get("currency") or "USD") == (now["currency"] or "USD"):
            d["move_since"] = now["price"] / d["price"] - 1
        else:
            d["move_since"] = None
    return out


def watchlist(conn) -> list[dict]:
    positions = portfolio.current_positions(conn)
    out = store.rows(conn, """SELECT w.*, i.name, i.sector FROM watchlist w
                              LEFT JOIN instruments i ON i.symbol = w.symbol ORDER BY w.status, w.added_on DESC""")
    for w in out:
        p = _last_price(conn, w["symbol"], positions)
        w["price"] = p["price"] if p else None
        w["price_day"] = p["day"] if p else None
        w["to_target"] = (w["target_price"] / p["price"] - 1) if p and w["target_price"] else None
        w["value"] = value.summary(conn, w["symbol"], p)
    return out


def activity(conn, limit: int = 200) -> list[dict]:
    return store.rows(conn, "SELECT id, at, actor, tbl, row_key, action, summary, before, after FROM changes "
                            "ORDER BY id DESC LIMIT ?", (limit,))


def income(conn) -> dict:
    """Dividends and margin interest over the last 365 days of cash flows."""
    rows = store.rows(conn, """SELECT kind, SUM(amount_usd) total FROM cash_flows
                               WHERE day >= date('now', '-365 day') GROUP BY kind""")
    by = {r["kind"]: r["total"] for r in rows}
    monthly = store.rows(conn, """SELECT substr(day, 1, 7) month, kind, SUM(amount_usd) total FROM cash_flows
                                  WHERE day >= date('now', '-365 day') AND kind IN ('dividend','withholding','interest')
                                  GROUP BY month, kind ORDER BY month""")
    return {"dividends_usd": (by.get("dividend") or 0) + (by.get("withholding") or 0),
            "interest_usd": by.get("interest") or 0, "fees_usd": by.get("fee") or 0, "monthly": monthly}


def money_in(conn, account_id: str = "ibkr", snap: dict | None = None, cv: fx.Converter | None = None) -> dict | None:
    """Money put into one account against what it is worth now. Deposits are every 'transfer' cash flow:
    Flex rows for the last 365 days, statement rows before that. Gain is equity minus net deposits, so
    it already counts trading, dividends, interest and fees. With `cv`, the `_usd` keys hold `cv`'s currency,
    as in every GET answer: each deposit at its own day's rate, equity at today's."""
    flows = store.rows(conn, "SELECT day, amount_usd FROM cash_flows WHERE account_id = ? AND kind = 'transfer' "
                             "ORDER BY day", (account_id,))
    if cv and cv.ccy != "USD":
        flows = [{"day": f["day"], "amount_usd": f["amount_usd"] * cv.factor(f["day"])} for f in flows]
    if not flows:
        return None
    snap = snap or portfolio.snapshot(conn)
    acct = next((a for a in snap["accounts"] if a["id"] == account_id), None)
    if not acct:
        return None
    deposits = sum(f["amount_usd"] for f in flows if f["amount_usd"] > 0)
    withdrawals = -sum(f["amount_usd"] for f in flows if f["amount_usd"] < 0)
    net = deposits - withdrawals
    years: dict[str, float] = {}
    for f in flows:
        years[f["day"][:4]] = years.get(f["day"][:4], 0.0) + f["amount_usd"]
    equity = acct["equity_usd"] * (cv.spot() if cv else 1.0)
    gain = equity - net
    return {"account_id": account_id, "first_deposit": flows[0]["day"], "deposits_usd": deposits,
            "withdrawals_usd": withdrawals, "net_deposits_usd": net, "equity_usd": equity,
            "as_of": acct["as_of"], "gain_usd": gain, "gain_pct": gain / net if net > 0 else None,
            "by_year": [{"year": y, "net_usd": v} for y, v in sorted(years.items())]}


def brief(conn) -> str:
    """A markdown summary sized for an agent prompt."""
    snap = portfolio.snapshot(conn)
    items = health.items(conn, snap)
    inc = income(conn)
    m = fx.Money(conn)   # every amount in the base currency
    lines = [f"# Portfolio brief, {snap['as_of']}, in {m.code}", ""]
    lines.append(f"- Net worth {m(snap['net_worth_usd'])}: accessible equity {m(snap['accessible_equity_usd'])}, "
                 f"locked {m(snap['locked_usd'])} (not tradeable).")
    lev = f", leverage {snap['leverage']:.2f}x of accessible equity" if snap.get("leverage") is not None else ""
    lines.append(f"- Positions {m(snap['positions_usd'])}, margin loan {m(snap['loan_usd'])}{lev}.")
    from . import costs, performance, risk
    flex = portfolio.has_flex_data(conn)
    maint, maint_src = risk.maintenance_rate(conn)
    for a in snap["accounts"]:
        cushion = portfolio.margin_cushion(a, maint)
        if cushion is not None:
            lines.append(f"- {a['name']}: a margin call comes after an even {cushion:.0%} fall in its positions "
                         f"(at {maint_src}).")
    c = risk.call_summary(conn) if flex else None
    if c:
        lines.append(f"- Largest IBKR holding {c['symbol']} at {c['price']:,.2f}: the call comes if it falls "
                     f"{c['call_fall']:.0%} to {c['call_price']:,.2f}, the other holdings moving by their beta "
                     f"({-c['call_from_high']:.0%} below its high; worst fall since listing {-(c['worst'] or 0):.0%}).")
    from .plan import summary as plan_summary
    pl = plan_summary(conn) if flex else None
    if pl:
        lines.append(f"- Sell-off plan (Plan page): " + (f"sell {pl['what']} now; " if pl["sell_now"] else
                     f"next sale {pl['what']} if {pl['symbol']} reaches {pl['price']:,.2f}; ") +
                     f"the rule keeps room for its worst day ({pl['need']:.1%}), room now {pl['room']:.1%}.")
    rows = performance.daily(conn) if flex else []
    s = performance.stats(rows, performance.risk_free(conn)) if rows else None
    if s:
        lines.append(f"- IBKR time-weighted return since {s['from']}: {s['total_return']:+.0%} ({s['cagr']:+.0%} a year); "
                     f"worst fall {-s['max_drawdown']:.0%}, now {-rows[-1]['underwater']:.0%} below its best point.")
    k = costs.report(conn) if flex else None
    if k and k["totals"]["trades"]:
        lines.append(f"- IBKR costs, last 12 months: commission {m(k['totals']['commission_12m'])}, margin interest "
                     f"{m(k['interest']['last_12m'])}. Options since the first trade: {m(k['options']['result_after'], sign=True)} "
                     f"after {m(k['options']['cost'])} of commission.")
    lines.append(f"- Last 365 days: dividends {m(inc['dividends_usd'])} after tax, margin interest "
                 f"{m(inc['interest_usd'])}.")
    mi = money_in(conn, "ibkr", snap, m.cv) if flex else None
    if mi:     # already in the base currency
        pct = f" ({mi['gain_pct']:+.0%})" if mi["gain_pct"] is not None else ""
        lines.append(f"- Interactive Brokers since {mi['first_deposit']}: net deposits {mi['net_deposits_usd']:,.0f} "
                     f"{m.code}, equity {mi['equity_usd']:,.0f} {m.code} on {mi['as_of']}, gain "
                     f"{mi['gain_usd']:+,.0f} {m.code}{pct}.")
    lines += ["", "## Accounts", ""]
    for a in snap["accounts"]:
        lev = f", leverage {a['leverage']:.2f}x" if a.get("leverage") else ""
        lines.append(f"- {a['name']} ({a['kind']}, {a['sync_mode']}): equity {m(a['equity_usd'])} as of "
                     f"{a['as_of']}{lev}")
    lines += ["", "## Holdings (weight of accessible positions)", "",
              f"| Symbol | Weight | Value {m.code} | P/L % | Sector | Thesis | Conviction |", "|---|---|---|---|---|---|---|"]
    for h in snap["holdings"]:
        th = health.current_thesis(conn, h["symbol"])
        pl = f"{h['unrealized_pct']:+.0%}" if h["unrealized_pct"] is not None else "n/a"
        lines.append(f"| {h['symbol']} | {h['weight']:.1%} | {m.value(h['value_usd']):,.0f} | {pl} | {h['sector'] or ''} | "
                     f"{'v' + str(th['version']) if th else 'none'} | {th['conviction'] if th and th['conviction'] else ''} |")
    lines += ["", "## Open items", ""]
    lines += [f"- [{i['severity']}] {i['title']}" + (f": {i['detail']}" if i["detail"] else "") for i in items] or ["- none"]
    lines += ["", "Write back with `invest note add`, `invest propose thesis`, `invest review mark`, "
                  "`invest trigger flag` (always pass `--actor agent:<name>`). Theses and decisions are the owner's."]
    return "\n".join(lines)
