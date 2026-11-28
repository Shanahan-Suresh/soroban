"""Pull the IBKR account through Flex and store it as one sync.

The Flex token is read on every run and never written to disk: from the `IBKR_FLEX_TOKEN` environment
variable, else from the output of the command in the `ibkr_token_command` setting (for example a password
manager or a cloud secret store CLI). The query ID is the `ibkr_query_id` setting. A run refuses when
the last fetch (good or failed) is younger than the `ibkr_min_hours` rule, unless forced, because IBKR
locks the token after several fetches in a short time.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from . import flex, fx, store, sync_live

SETUP = ("IBKR is not set up. Save the Flex query ID (`invest ibkr setup --query-id N`) and give the token "
         "through the IBKR_FLEX_TOKEN environment variable or `invest ibkr setup --token-command '...'`. "
         "docs/ibkr-flex.md lists the Flex sections the query needs.")


def saved_query_id(conn) -> str:
    q = store.setting(conn, "ibkr_query_id")
    if not q:
        raise flex.FlexError(SETUP)
    return q


def token_source(conn) -> str | None:
    """Where the token comes from, without reading it: 'env', 'command' or None."""
    if os.environ.get("IBKR_FLEX_TOKEN"):
        return "env"
    return "command" if store.setting(conn, "ibkr_token_command") else None


def read_token(conn) -> str:
    env = os.environ.get("IBKR_FLEX_TOKEN")
    if env:
        return env.strip()
    cmd = store.setting(conn, "ibkr_token_command")
    if not cmd:
        raise flex.FlexError(SETUP)
    args = shlex.split(cmd)
    if os.name == "nt" and args and not Path(args[0]).suffix:
        args[0] = next((args[0] + ext for ext in (".cmd", ".exe", ".bat")
                        if any((Path(d) / (args[0] + ext)).exists() for d in os.environ.get("PATH", "").split(os.pathsep))),
                       args[0])
    proc = subprocess.run(args, capture_output=True, text=True, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0 or not proc.stdout.strip():
        raise flex.FlexError(f"The token command failed: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def last_fetch(conn) -> dict | None:
    """The last request sent to IBKR, good or failed. A failed request counts toward IBKR's rate limit too."""
    return store.one(conn, "SELECT * FROM syncs WHERE account_id='ibkr' AND source='flex' AND status IN ('ok','failed') "
                           "ORDER BY started_at DESC LIMIT 1")


def guard(conn, force: bool) -> None:
    last = last_fetch(conn)
    if force or not last:
        return
    hours = store.get_rule(conn, "ibkr_min_hours", 6)
    age = datetime.now().astimezone() - datetime.fromisoformat(last["started_at"])
    if age < timedelta(hours=hours):
        what = "sync" if last["status"] == "ok" else "fetch (it failed)"
        raise flex.FlexError(
            f"Last IBKR {what} was {age.seconds // 3600}h {age.seconds % 3600 // 60}m ago; the guard allows one "
            f"request every {hours:g}h to avoid IBKR's [1025] lockout. Use --force only if the last fetch failed."
        )


def run(conn, actor: str, force: bool = False, xml_file: Path | None = None, query_id: str | None = None) -> dict:
    """Fetch (or load `xml_file`) and store. Returns a summary dict."""
    if xml_file is None:
        guard(conn, force)
    started = store.now_iso()
    sync_id = store.insert(conn, actor, "syncs", {
        "account_id": "ibkr", "source": "flex" if xml_file is None else "file",
        "started_at": started, "status": "running", "actor": actor,
    }, summary="IBKR sync started")
    try:
        if xml_file is None:
            xml = flex.fetch_xml(read_token(conn), query_id or saved_query_id(conn))
            raw_dir = store.DATA / "raw"
            raw_dir.mkdir(parents=True, exist_ok=True)
            raw = raw_dir / f"ibkr-{datetime.now():%Y%m%d-%H%M%S}.xml"
            raw.write_text(xml, encoding="utf-8")
        else:
            raw = Path(xml_file)
            xml = raw.read_text(encoding="utf-8")
        st = flex.parse(xml)
        if st.base_currency.upper() != "USD":
            from .fetch import refresh_fx_history
            days = [d.day for d in st.days] + [t.trade_date for t in st.trades] + [c.day for c in st.cash_flows]
            refresh_fx_history(conn, actor, st.base_currency, first=min(days + [st.statement_date or "9999"]))
            to_usd_pivot(conn, st)
        result = store_statement(conn, actor, sync_id, st)
        store.update(conn, actor, "syncs", {"id": sync_id},
                     {"status": "ok", "statement_date": st.statement_date, "raw_path": str(raw)},
                     summary=f"IBKR sync: {len(st.positions)} positions, NAV {st.net_liquidation}")
        return {"sync_id": sync_id, **result}
    except Exception as exc:
        store.update(conn, actor, "syncs", {"id": sync_id}, {"status": "failed", "error": str(exc)[:500]},
                     summary="IBKR sync failed")
        raise


def _instrument_type(p: flex.Position) -> str:
    if p.asset_class == "OPT":
        return "option"
    if p.sub_category.upper() == "ETF":
        return "etf"
    return "stock"


def to_usd_pivot(conn, st: flex.Statement) -> None:
    """Flex gives an account's money in its own base currency (`fxRateToBase`). For a base other than USD,
    turn every figure into US dollars, the pivot of the `_usd` columns, at the ECB rate of its own day."""
    ccy = st.base_currency.upper()
    if ccy == "USD":
        return

    def k(day):
        r = fx.usd_per(conn, ccy, day)
        if r is None:
            raise ValueError(f"no exchange rate for {ccy}: run `invest fx` first")
        return r

    f = k(st.statement_date)
    for p in st.positions:
        p.fx_to_usd *= f
        p.value_usd *= f
        p.cost_usd = p.cost_usd * f if p.cost_usd is not None else None
        p.unrealized_usd = p.unrealized_usd * f if p.unrealized_usd is not None else None
    for t in st.trades:
        r = k(t.trade_date)
        t.fx_to_usd *= r
        t.realized_usd *= r
    for i in st.interest:
        i.interest_usd *= k(i.day)
    for d in st.days:
        r = k(d.day)
        d.total, d.cash, d.stock, d.options = d.total * r, d.cash * r, d.stock * r, d.options * r
    for c in st.cash_flows:
        c.fx_to_usd *= k(c.day)
    if st.net_liquidation is not None:
        st.net_liquidation *= k(st.nav_to or st.statement_date)
    st.base_currency = "USD"


def store_statement(conn, actor: str, sync_id: int, st: flex.Statement) -> dict:
    with store.tx(conn):
        sync_live.clear_covered(conn, st.nav_to or st.statement_date)
        store.bulk(conn, actor, "positions", [{
            "sync_id": sync_id, "account_id": "ibkr", "symbol": p.symbol, "underlying": p.underlying,
            "asset_class": p.asset_class, "quantity": p.quantity, "mark": p.mark, "multiplier": p.multiplier,
            "currency": p.currency, "fx_to_usd": p.fx_to_usd, "value_usd": p.value_usd, "cost_usd": p.cost_usd,
            "avg_cost": p.avg_cost, "unrealized_usd": p.unrealized_usd, "put_call": p.put_call,
            "strike": p.strike, "expiry": p.expiry, "open_date": p.open_date,
        } for p in st.positions], summary=f"IBKR positions for sync {sync_id}")
        for p in st.positions:
            if p.asset_class == "OPT":
                continue
            existing = store.one(conn, "SELECT * FROM instruments WHERE symbol = ?", (p.symbol,))
            fill = {"name": p.description.title() if p.description else None, "type": _instrument_type(p),
                    "exchange": p.exchange or None, "currency": p.currency, "conid": p.conid or None,
                    "isin": p.isin or None}
            if existing is None:
                store.insert(conn, actor, "instruments", {"symbol": p.symbol, **fill}, summary="new from IBKR")
            else:
                missing = {k: v for k, v in fill.items() if v and not existing.get(k)}
                if missing:
                    store.update(conn, actor, "instruments", {"symbol": p.symbol}, missing)
        positions_usd = st.positions_value_usd
        history = [d for d in st.days if d.day != (st.nav_to or st.statement_date)]
        if history:
            conn.executemany(
                "INSERT OR IGNORE INTO account_values (account_id, sync_id, as_of, equity_usd, cash_usd, loan_usd, "
                "currency, actor) VALUES ('ibkr', ?, ?, ?, ?, ?, ?, ?)",
                [(sync_id, d.day, d.total, d.cash, max(0.0, -d.cash), st.base_currency, actor) for d in history])
        if st.net_liquidation is not None:
            last_day = st.days[-1] if st.days and st.days[-1].day == st.nav_to else None
            cash = last_day.cash if last_day else st.net_liquidation - positions_usd
            conn.execute("DELETE FROM account_values WHERE account_id = 'ibkr' AND as_of = ?",
                         (st.nav_to or st.statement_date,))
            store.insert(conn, actor, "account_values", {
                "account_id": "ibkr", "sync_id": sync_id, "as_of": st.nav_to or st.statement_date,
                "equity_usd": st.net_liquidation, "cash_usd": cash, "loan_usd": max(0.0, -cash),
                "currency": st.base_currency, "actor": actor,
            }, summary="IBKR net liquidation")
        new_flows = 0
        for c in st.cash_flows:
            cur = conn.execute(
                "INSERT OR IGNORE INTO cash_flows (account_id, external_id, day, kind, symbol, amount, currency, "
                "amount_usd, description, source) VALUES ('ibkr',?,?,?,?,?,?,?,?, 'flex')",
                (c.external_id, c.day, c.kind, c.symbol, c.amount, c.currency, c.amount * c.fx_to_usd,
                 c.description))
            new_flows += cur.rowcount
        new_trades = 0
        for t in st.trades:
            if not t.external_id:
                continue
            fees = json.dumps(t.fees) if t.fees else None
            cur = conn.execute(
                "INSERT OR IGNORE INTO trades (account_id, external_id, trade_date, symbol, underlying, side, "
                "quantity, price, currency, fx_to_usd, commission, realized_usd, asset_class, source, "
                "multiplier, notional_usd, fees_detail) VALUES ('ibkr',?,?,?,?,?,?,?,?,?,?,?,?, 'flex',?,?,?)",
                (t.external_id, t.trade_date, t.symbol, t.underlying, t.side, t.quantity, t.price, t.currency,
                 t.fx_to_usd, t.commission, t.realized_usd, t.asset_class, t.multiplier, t.notional_usd, fees))
            new_trades += cur.rowcount
            if not cur.rowcount:  # stored before these columns existed
                conn.execute("UPDATE trades SET multiplier = ?, notional_usd = ?, fees_detail = COALESCE(fees_detail, ?) "
                             "WHERE external_id = ? AND multiplier IS NULL",
                             (t.multiplier, t.notional_usd, fees, t.external_id))
        conn.executemany(
            "INSERT OR REPLACE INTO interest_daily (account_id, day, currency, rate, principal, interest_usd, source) "
            "VALUES ('ibkr',?,?,?,?,?, 'flex')",
            [(i.day, i.currency, i.rate, i.principal, i.interest_usd) for i in st.interest])
        if new_trades:
            conn.execute("INSERT INTO changes (at, actor, tbl, action, after, summary) VALUES (?,?,?,?,?,?)",
                         (store.now_iso(), actor, "trades", "insert", f'{{"rows": {new_trades}}}',
                          f"{new_trades} new IBKR trades"))
    return {
        "statement_date": st.statement_date, "positions": len(st.positions),
        "positions_value_usd": round(positions_usd, 2), "net_liquidation_usd": st.net_liquidation,
        "trades_seen": len(st.trades), "new_trades": new_trades, "new_cash_flows": new_flows,
        "days_of_history": len(st.days), "sections": sorted(st.sections),
    }
