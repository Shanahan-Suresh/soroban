"""Read model: the current portfolio across every account, merged by company.

Tradeable accounts use the positions of their latest good sync. A manual account keeps
its share counts from its last hand read, but each line is revalued with a newer close from
`prices` when one exists. Locked accounts contribute their latest balance to net worth only.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from . import fx as fxmod, store


def latest_syncs(conn) -> dict[str, dict]:
    out = {}
    for r in store.rows(conn, """
        SELECT s.* FROM syncs s
        JOIN (SELECT account_id, MAX(id) AS id FROM syncs WHERE status = 'ok' GROUP BY account_id) m ON m.id = s.id
    """):
        out[r["account_id"]] = r
    return out


def has_flex_data(conn) -> bool:
    """True once the IBKR account has a good sync: the margin, cost and history pages need one."""
    return bool(store.one(conn, "SELECT 1 FROM syncs s JOIN accounts a ON a.id = s.account_id "
                                "WHERE a.sync_mode = 'flex' AND s.status = 'ok' LIMIT 1"))


def latest_price(conn, symbol: str, after: str) -> dict | None:
    return store.one(conn, "SELECT * FROM prices WHERE symbol = ? AND day > ? ORDER BY day DESC LIMIT 1",
                     (symbol, after))


def current_positions(conn) -> list[dict]:
    syncs = latest_syncs(conn)
    accounts = {a["id"]: a for a in store.rows(conn, "SELECT * FROM accounts")}
    out = []
    for acct_id, sync in syncs.items():
        acct = accounts.get(acct_id)
        if not acct or acct["kind"] != "tradeable":
            continue
        for p in store.rows(conn, "SELECT * FROM positions WHERE sync_id = ?", (sync["id"],)):
            p["as_of"] = sync["statement_date"]
            p["priced_from"] = "sync"
            if acct["sync_mode"] == "manual":
                newer = latest_price(conn, p["symbol"], sync["statement_date"] or "")
                if newer:
                    fx = fxmod.usd_per(conn, p["currency"], newer["day"]) or p["fx_to_usd"]
                    p["mark"], p["fx_to_usd"] = newer["close"], fx
                    p["value_usd"] = p["quantity"] * newer["close"] * p["multiplier"] * fx
                    if p["cost_usd"] is not None:
                        p["unrealized_usd"] = p["value_usd"] - p["cost_usd"]
                    p["as_of"], p["priced_from"] = newer["day"], newer["source"]
            out.append(p)
    return out


def account_summaries(conn, positions: list[dict]) -> list[dict]:
    syncs = latest_syncs(conn)
    by_acct = defaultdict(float)
    for p in positions:
        by_acct[p["account_id"]] += p["value_usd"]
    out = []
    for a in store.rows(conn, "SELECT * FROM accounts ORDER BY sort_order"):
        val = store.one(conn, "SELECT * FROM account_values WHERE account_id = ? ORDER BY as_of DESC LIMIT 1",
                        (a["id"],)) or {}
        sync = syncs.get(a["id"])
        if a["kind"] == "locked":
            equity = val.get("equity_usd") or 0.0
            out.append({**a, "positions_usd": 0.0, "equity_usd": equity, "cash_usd": 0.0, "loan_usd": 0.0,
                        "as_of": val.get("as_of"), "balance_native": val.get("balance_native"),
                        "note": val.get("note"), "last_sync": None})
            continue
        positions_usd = by_acct.get(a["id"], 0.0)
        cash = val.get("cash_usd") or 0.0
        if a["sync_mode"] == "manual":
            equity = positions_usd + cash  # revalued lines + the cash of the last read
        else:
            equity = val.get("equity_usd") if val.get("equity_usd") is not None else positions_usd + cash
        out.append({**a, "positions_usd": positions_usd, "equity_usd": equity, "cash_usd": cash,
                    "loan_usd": val.get("loan_usd") or 0.0, "as_of": (sync or {}).get("statement_date") or val.get("as_of"),
                    "note": val.get("note"), "last_sync": sync,
                    "leverage": positions_usd / equity if equity else None})
    return out


def look_through(conn) -> dict[str, dict]:
    """Constituent weights per ETF from the newest `etf_holdings` load of each fund."""
    out: dict[str, dict] = defaultdict(dict)
    for r in store.rows(conn, """
        SELECT h.* FROM etf_holdings h
        JOIN (SELECT etf, MAX(as_of) AS as_of FROM etf_holdings GROUP BY etf) m ON m.etf = h.etf AND m.as_of = h.as_of
    """):
        out[r["etf"]][r["constituent"]] = r["weight"]
    return out


def holdings(conn, positions: list[dict] | None = None) -> list[dict]:
    """One row per company (options folded into their underlying), sorted by value."""
    positions = positions if positions is not None else current_positions(conn)
    instruments = {i["symbol"]: i for i in store.rows(conn, "SELECT * FROM instruments")}
    groups: dict[str, dict] = {}
    for p in positions:
        key = p["underlying"]
        g = groups.setdefault(key, {
            "symbol": key, "value_usd": 0.0, "stock_usd": 0.0, "options_usd": 0.0, "cost_usd": 0.0,
            "unrealized_usd": 0.0, "has_cost": True, "accounts": defaultdict(float), "lines": [],
        })
        g["value_usd"] += p["value_usd"]
        if p["asset_class"] == "OPT":
            g["options_usd"] += p["value_usd"]
        else:
            g["stock_usd"] += p["value_usd"]
        if p["cost_usd"] is None:
            g["has_cost"] = False
        else:
            g["cost_usd"] += p["cost_usd"]
        g["unrealized_usd"] += p["unrealized_usd"] or 0.0
        g["accounts"][p["account_id"]] += p["value_usd"]
        g["lines"].append(p)
    total = sum(g["value_usd"] for g in groups.values()) or 1.0
    lt = look_through(conn)
    indirect: dict[str, float] = defaultdict(float)
    for etf, weights in lt.items():
        if etf in groups:
            for constituent, w in weights.items():
                indirect[constituent] += groups[etf]["value_usd"] * w
    out = []
    for key, g in groups.items():
        inst = instruments.get(key, {})
        g["accounts"] = dict(g["accounts"])
        g.update({
            "name": inst.get("name") or key, "type": inst.get("type") or "stock", "sector": inst.get("sector"),
            "themes": [t for t in (inst.get("themes") or "").split(",") if t], "country": inst.get("country"),
            "currency": inst.get("currency"), "weight": g["value_usd"] / total,
            "indirect_usd": indirect.get(key, 0.0),
            "unrealized_pct": g["unrealized_usd"] / g["cost_usd"] if g["has_cost"] and g["cost_usd"] else None,
        })
        g["exposure_usd"] = g["value_usd"] + g["indirect_usd"]
        g["exposure_weight"] = g["exposure_usd"] / total
        out.append(g)
    out.sort(key=lambda g: g["value_usd"], reverse=True)
    return out


def breakdown(rows: list[dict], field: str) -> list[dict]:
    total = sum(r["value_usd"] for r in rows) or 1.0
    acc: dict[str, float] = defaultdict(float)
    for r in rows:
        if field == "themes":
            for t in r["themes"] or ["untagged"]:
                acc[t] += r["value_usd"]
        else:
            acc[r.get(field) or "Untagged"] += r["value_usd"]
    return sorted(({"key": k, "value_usd": v, "weight": v / total} for k, v in acc.items()),
                  key=lambda x: x["value_usd"], reverse=True)


def currency_breakdown(positions: list[dict]) -> list[dict]:
    total = sum(p["value_usd"] for p in positions) or 1.0
    acc: dict[str, float] = defaultdict(float)
    for p in positions:
        acc[p["currency"]] += p["value_usd"]
    return sorted(({"key": k, "value_usd": v, "weight": v / total} for k, v in acc.items()),
                  key=lambda x: x["value_usd"], reverse=True)


def snapshot(conn, only: str | None = None) -> dict:
    """The whole portfolio, or with `only` set to an account id, that one account alone
    (no locked balances, so net worth is that account's equity)."""
    positions = current_positions(conn)
    accounts = account_summaries(conn, positions)
    if only:
        positions = [p for p in positions if p["account_id"] == only]
        accounts = [a for a in accounts if a["id"] == only]
    rows = holdings(conn, positions)
    tradeable = [a for a in accounts if a["kind"] == "tradeable"]
    locked = [a for a in accounts if a["kind"] == "locked"]
    positions_usd = sum(a["positions_usd"] for a in tradeable)
    equity = sum(a["equity_usd"] for a in tradeable)
    locked_usd = sum(a["equity_usd"] for a in locked)
    return {
        "as_of": date.today().isoformat(),
        "scope": only or "all",
        "positions_usd": positions_usd,
        "accessible_equity_usd": equity,
        "loan_usd": sum(a["loan_usd"] for a in tradeable),
        "locked_usd": locked_usd,
        "net_worth_usd": equity + locked_usd,
        "leverage": positions_usd / equity if equity else None,
        "unrealized_usd": sum(r["unrealized_usd"] for r in rows),
        "accounts": accounts,
        "holdings": rows,
        "by_sector": breakdown(rows, "sector"),
        "by_theme": breakdown(rows, "themes"),
        "by_country": breakdown(rows, "country"),
        "by_currency": currency_breakdown(positions),
        "by_account": [{"key": a["name"], "value_usd": a["positions_usd"],
                        "weight": a["positions_usd"] / (positions_usd or 1)} for a in tradeable],
    }


def history(conn) -> list[dict]:
    """Daily accessible equity: IBKR's own days, plus the other accounts' latest value on or before."""
    ibkr = store.rows(conn, "SELECT as_of, equity_usd, loan_usd FROM account_values WHERE account_id = 'ibkr' ORDER BY as_of")
    others = defaultdict(list)
    for r in store.rows(conn, "SELECT account_id, as_of, equity_usd FROM account_values WHERE account_id != 'ibkr' ORDER BY as_of"):
        others[r["account_id"]].append(r)
    out = []
    for d in ibkr:
        point = {"day": d["as_of"], "ibkr_usd": d["equity_usd"], "loan_usd": d["loan_usd"]}
        for acct, vals in others.items():
            prior = [v for v in vals if v["as_of"] <= d["as_of"]]
            point[f"{acct}_usd"] = prior[-1]["equity_usd"] if prior else None
        out.append(point)
    return out


def margin_cushion(account: dict, maintenance: float) -> float | None:
    """The even fall in an account's positions at which equity drops under the maintenance share.
    Equity after a fall f is P(1-f) - L; the call comes when that is under m * P(1-f)."""
    loan, pos = account.get("loan_usd") or 0, account.get("positions_usd") or 0
    if loan <= 0 or pos <= 0:
        return None
    return max(0.0, 1 - loan / (pos * (1 - maintenance)))
