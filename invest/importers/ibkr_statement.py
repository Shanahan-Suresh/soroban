"""Import IBKR history older than the Flex window from files read once in the IBKR portal.

Two kinds of file, both JSON in `data/raw/`:
- An annual Activity Statement: `{"year": 2025, "tables": {"tblTransactions": [[class, cell, ...], ...],
  "tblCombInt": [...], ...}}`, each row the table row's class name and its cell texts.
- PortfolioAnalyst daily NAV: `{"rows": [[day, nav_usd, twr_pct], ...]}`, the Performance widget at Daily,
  Inception, TWR.

What is stored:
- Trades dated before the first Flex trade, with source `statement`. Flex owns every later trade.
- Monthly debit interest posted for months before the Flex window, one row per month on the month's last
  day, with source `statement`. The month the Flex window starts in keeps only the part Flex did not accrue.
- Every NAV day, with IBKR's cumulative TWR, into `nav_daily`.
Reruns skip rows already stored.
"""

from __future__ import annotations

import calendar
import json
import re
from datetime import date, timedelta
from pathlib import Path

from .. import store

DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}, \d{2}:\d{2}:\d{2}$")
OPT_RE = re.compile(r"^(\S+) \d{2}[A-Z]{3}\d{2} [\d.]+ [CP]$")
INT_RE = re.compile(r"^(\w{3}) Debit Interest for (\w{3})-(\d{4})$")
SECTIONS = {"Stocks": "STK", "Equity and Index Options": "OPT", "Forex": "CASH"}
MONTHS = {m: i for i, m in enumerate(calendar.month_abbr) if m}


def _num(s: str) -> float:
    return float(s.replace(",", "")) if s not in ("", "--") else 0.0


def parse_trades(rows: list[list[str]]) -> list[dict]:
    """Trade rows of a statement's Transactions table. Section and currency come from the one-cell rows
    above each block; each block's header row names its columns."""
    out, section, ccy, cols = [], None, None, []
    for r in rows:
        cls, cells = r[0], r[1:]
        if cls == "subtotal" or not cells:
            continue
        if len(cells) == 1:
            if cells[0] in SECTIONS:
                section = SECTIONS[cells[0]]
            elif re.fullmatch(r"[A-Z]{3}", cells[0]):
                ccy = cells[0]
            continue
        if cells[0] == "Symbol":
            cols = cells
            continue
        if len(cells) < 4 or not DT_RE.match(cells[1]) or section is None:
            continue
        get = lambda name: cells[cols.index(name)] if name in cols else ""  # noqa: E731
        symbol, qty, price = cells[0], _num(get("Quantity")), _num(get("T. Price"))
        m = OPT_RE.match(symbol)
        mult = 100.0 if section == "OPT" else 1.0
        out.append({
            "datetime": cells[1], "trade_date": cells[1][:10], "symbol": symbol,
            "underlying": m.group(1) if m else (symbol.split(".")[0] if section == "CASH" else symbol),
            "side": "BUY" if qty > 0 else "SELL", "quantity": abs(qty), "price": price, "currency": ccy,
            "commission": _num(get("Comm/Fee") or get("Comm in USD")), "realized_usd": _num(get("Realized P/L")),
            "asset_class": section, "multiplier": mult,
            "notional_usd": abs(_num(get("Proceeds"))) if section == "CASH" else abs(qty * price * mult),
            "code": get("Code"),
        })
    return out


def parse_interest(rows: list[list[str]] | None) -> list[dict]:
    out = []
    for r in rows or []:
        cells = r[1:]
        if len(cells) == 3 and (m := INT_RE.match(cells[1])):
            ccy, mon, yr = m.group(1), MONTHS[m.group(2)], int(m.group(3))
            last = date(yr, mon, calendar.monthrange(yr, mon)[1])
            out.append({"posted": cells[0], "month_end": last.isoformat(), "currency": ccy,
                        "amount": _num(cells[2])})
    return out


def import_statement(conn, actor: str, data: dict, account_id: str = "ibkr") -> dict:
    year = data.get("year")
    trades = parse_trades(data["tables"].get("tblTransactions") or [])
    interest = parse_interest(data["tables"].get("tblCombInt"))
    first_flex = store.one(conn, "SELECT MIN(trade_date) d FROM trades WHERE account_id = ? AND source = 'flex'",
                           (account_id,))["d"] or "9999"
    flex_from = store.one(conn, "SELECT MIN(day) d FROM interest_daily WHERE account_id = ? AND source = 'flex'",
                          (account_id,))["d"] or "9999"
    new_trades = new_interest = 0
    seen: dict[str, int] = {}
    with store.tx(conn):
        for t in trades:
            if t["trade_date"] >= first_flex:
                continue
            base = f"stmt:{t['datetime']}:{t['symbol']}:{t['side']}:{t['quantity']:g}:{t['price']:g}"
            seen[base] = seen.get(base, 0) + 1
            cur = conn.execute(
                "INSERT OR IGNORE INTO trades (account_id, external_id, trade_date, symbol, underlying, side, quantity, "
                "price, currency, fx_to_usd, commission, realized_usd, asset_class, source, multiplier, notional_usd) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'statement', ?, ?)",
                (account_id, f"{base}:{seen[base]}", t["trade_date"], t["symbol"], t["underlying"], t["side"],
                 t["quantity"], t["price"], t["currency"], 1.0 if t["currency"] == "USD" else None, t["commission"],
                 t["realized_usd"], t["asset_class"], t["multiplier"], t["notional_usd"]))
            new_trades += cur.rowcount
        for i in interest:
            amount = i["amount"]
            if i["month_end"] >= flex_from:
                if i["month_end"][:7] != flex_from[:7]:
                    continue    # Flex holds this whole month
                accrued = store.one(conn, "SELECT COALESCE(SUM(interest_usd), 0) s FROM interest_daily WHERE "
                                          "account_id = ? AND currency = ? AND source = 'flex' AND substr(day, 1, 7) = ?",
                                    (account_id, i["currency"], flex_from[:7]))["s"]
                amount -= accrued   # both negative: the part of the month before Flex began
                day = (date.fromisoformat(flex_from) - timedelta(days=1)).isoformat()
            else:
                day = i["month_end"]
            cur = conn.execute(
                "INSERT OR IGNORE INTO interest_daily (account_id, day, currency, rate, principal, interest_usd, source) "
                "VALUES (?,?,?,NULL,NULL,?, 'statement')", (account_id, day, i["currency"], amount))
            new_interest += cur.rowcount
        if new_trades or new_interest:
            store._log(conn, actor, "trades", None, "insert", None,
                       {"trades": new_trades, "interest_months": new_interest},
                       f"IBKR {year} statement: {new_trades} older trades, {new_interest} interest months")
    return {"year": year, "trades_in_file": len(trades), "new_trades": new_trades,
            "interest_in_file": len(interest), "new_interest_rows": new_interest, "flex_trades_from": first_flex}


def import_nav(conn, actor: str, data: dict, account_id: str = "ibkr") -> dict:
    rows = [(account_id, d, nav, "IBKR PortfolioAnalyst", twr) for d, nav, twr in data["rows"]]
    with store.tx(conn):
        before = store.one(conn, "SELECT COUNT(*) n FROM nav_daily WHERE account_id = ?", (account_id,))["n"]
        conn.executemany("INSERT OR IGNORE INTO nav_daily (account_id, day, nav_usd, source, twr_pct) "
                         "VALUES (?,?,?,?,?)", rows)
        added = store.one(conn, "SELECT COUNT(*) n FROM nav_daily WHERE account_id = ?", (account_id,))["n"] - before
        if added:
            store._log(conn, actor, "nav_daily", None, "insert", None, {"rows": added},
                       f"{added} days of IBKR NAV from PortfolioAnalyst")
    return {"days_in_file": len(rows), "new_days": added,
            "from": rows[0][1] if rows else None, "to": rows[-1][1] if rows else None}


def import_file(conn, actor: str, path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "tables" in data:
        return import_statement(conn, actor, data)
    if "rows" in data:
        return import_nav(conn, actor, data)
    raise ValueError(f"{path}: neither a statement (tables) nor a NAV file (rows)")
