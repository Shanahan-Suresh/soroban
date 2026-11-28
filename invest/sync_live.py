"""Store a live read of IBKR, taken through the claude.ai IBKR connector, as a stopgap sync.

Use it only while Flex fails. A Claude session reads the connector (positions, account summary,
balances, recent trades) and saves the responses as one JSON file in `data/raw/`:
`{"as_of": "YYYY-MM-DD", "positions": [...], "summary": {...}, "balances": [...], "trades": [...]}`,
each list or object as the connector returned it. This module stores that file as a sync with
source `live`: its positions become the current IBKR positions, its net liquidation becomes that
day's account value, and its trades dated after the last Flex statement are stored with source `live`.

The connector gives no cash flows, daily equity, interest or fee detail, so Flex stays the record:
the next Flex sync deletes the live trades and account values its statement covers.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import store

LIVE_SYNCS = "SELECT id FROM syncs WHERE account_id = 'ibkr' AND source = 'live'"
MARKET_TZ = {"KRW": "Asia/Seoul"}


def symbol_of(description: str) -> str:
    """The connector's '005380 @KRX' or 'ABCDF @PINK' as the Flex symbol ('005380.KS', 'ABCDF')."""
    code, _, venue = description.partition(" @")
    return f"{code}.KS" if venue == "KRX" else code


def trade_day(trade_time: str, currency: str) -> str:
    """The trade date on its market's own calendar, as Flex dates it."""
    at = datetime.fromisoformat(trade_time.replace("Z", "+00:00"))
    return at.astimezone(ZoneInfo(MARKET_TZ.get(currency, "America/New_York"))).date().isoformat()


def last_statement(conn) -> str | None:
    row = store.one(conn, "SELECT MAX(statement_date) d FROM syncs WHERE account_id = 'ibkr' "
                          "AND source IN ('flex', 'file') AND status = 'ok'")
    return row["d"] if row else None


def run(conn, actor: str, path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    as_of = data["as_of"]
    fx = {b["currency"]: b["exchange_rate"] for b in data["balances"] if b["currency"] != "BASE"}
    positions = [p for p in data["positions"] if p["position"]]
    if any(p["asset_class"] != "STK" for p in positions):
        raise ValueError("only stock positions are mapped; the live read holds another kind")
    missing = {p["currency"] for p in positions} - fx.keys()
    if missing:
        raise ValueError(f"no exchange rate in the balances for {sorted(missing)}")
    after = last_statement(conn) or ""
    summary = data["summary"]
    with store.tx(conn):
        sync_id = store.insert(conn, actor, "syncs", {
            "account_id": "ibkr", "source": "live", "started_at": store.now_iso(), "statement_date": as_of,
            "raw_path": str(path), "status": "ok", "actor": actor,
        }, summary="IBKR live read (connector)")
        store.bulk(conn, actor, "positions", [{
            "sync_id": sync_id, "account_id": "ibkr", "symbol": symbol_of(p["contract_description"]),
            "underlying": symbol_of(p["contract_description"]), "asset_class": "STK",
            "quantity": p["position"], "mark": p["market_price"], "multiplier": 1.0, "currency": p["currency"],
            "fx_to_usd": fx[p["currency"]], "value_usd": p["market_value"] * fx[p["currency"]],
            "cost_usd": p["average_price"] * p["position"] * fx[p["currency"]], "avg_cost": p["average_price"],
            "unrealized_usd": p["unrealized_pnl"] * fx[p["currency"]],
        } for p in positions], summary=f"IBKR live positions for sync {sync_id}")
        conn.execute(f"DELETE FROM account_values WHERE account_id = 'ibkr' AND as_of = ? AND sync_id IN ({LIVE_SYNCS})",
                     (as_of,))
        cash = summary["total_cash_value"]
        store.insert(conn, actor, "account_values", {
            "account_id": "ibkr", "sync_id": sync_id, "as_of": as_of, "equity_usd": summary["net_liquidation"],
            "cash_usd": cash, "loan_usd": max(0.0, -cash), "currency": summary["currency"], "actor": actor,
        }, summary="IBKR net liquidation (live read)")
        new_trades = 0
        for t in data["trades"]:
            day = trade_day(t["trade_time"], t["currency"])
            if day <= after:
                continue
            rate = fx.get(t["currency"]) or (1.0 if t["currency"] == "USD" else None)
            if rate is None:
                raise ValueError(f"no exchange rate in the balances for {t['currency']}")
            cash_trade = t["sec_type"] == "CASH"
            cur = conn.execute(
                "INSERT OR IGNORE INTO trades (account_id, external_id, trade_date, symbol, underlying, side, "
                "quantity, price, currency, fx_to_usd, commission, realized_usd, asset_class, source, "
                "multiplier, notional_usd) VALUES ('ibkr',?,?,?,?,?,?,?,?,?,?,?,?, 'live', 1, ?)",
                (f"live:{t['trade_id']}", day, f"{t['symbol']}.{t['currency']}" if cash_trade else t["symbol"],
                 t["symbol"], t["side"], t["size"], t["price"], t["currency"], rate, -t["commission"],
                 t["realized_pnl"] * rate, "CASH" if cash_trade else t["sec_type"], t["size"] * t["price"] * rate))
            new_trades += cur.rowcount
        if new_trades:
            conn.execute("INSERT INTO changes (at, actor, tbl, action, after, summary) VALUES (?,?,?,?,?,?)",
                         (store.now_iso(), actor, "trades", "insert", f'{{"rows": {new_trades}}}',
                          f"{new_trades} new IBKR trades (live read)"))
    return {"sync_id": sync_id, "as_of": as_of, "positions": len(positions),
            "net_liquidation_usd": summary["net_liquidation"], "trades_after": after or None,
            "new_trades": new_trades}


def clear_covered(conn, through: str) -> None:
    """Called inside a Flex store: drop the live rows that the statement through `through` replaces."""
    conn.execute("DELETE FROM trades WHERE account_id = 'ibkr' AND source = 'live' AND trade_date <= ?", (through,))
    conn.execute(f"DELETE FROM account_values WHERE account_id = 'ibkr' AND as_of <= ? AND sync_id IN ({LIVE_SYNCS})",
                 (through,))
