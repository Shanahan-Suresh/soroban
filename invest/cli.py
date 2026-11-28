"""`invest`: the Soroban command line, for the owner and for agents.

Every command takes --json for machine output and --actor (default 'owner'). Agents must pass
--actor agent:<name>; the store refuses owner-only writes from an agent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from . import actions, categories, fetch, fx, health, plan, portfolio, store, sync_ibkr, sync_live, views


def _print(args, data, text_fn=None):
    if args.json or text_fn is None:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(text_fn(data))


def _money(v):
    return f"{v:,.0f}" if v is not None else "-"


def _job_actor(args) -> str:
    """Data jobs (sync, prices, FX, calendar) record 'system' unless an agent names itself."""
    return "system" if args.actor == "owner" else args.actor


def cmd_status(args, conn):
    snap = portfolio.snapshot(conn)
    items = health.items(conn, snap)
    data = {k: v for k, v in snap.items() if k not in ("holdings",)}
    data["top_holdings"] = [{k: h[k] for k in ("symbol", "weight", "value_usd", "exposure_weight")}
                            for h in snap["holdings"][:10]]
    data["open_items"] = len(items)
    data["high_items"] = [i["title"] for i in items if i["severity"] == "high"]
    for a in data["accounts"]:
        a.pop("last_sync", None)

    m = fx.Money(conn)   # text in the base currency; --json keeps US dollars

    def text(d):
        out = [f"Net worth {m(d['net_worth_usd'])}  (accessible {_money(m.value(d['accessible_equity_usd']))}, "
               f"locked {_money(m.value(d['locked_usd']))})",
               f"Positions {m(d['positions_usd'])}, loan {m(d['loan_usd'])}, "
               f"leverage {d['leverage']:.2f}x", ""]
        out += [f"  {a['name']:<22} {_money(m.value(a['equity_usd'])):>10} {m.code}  as of {a['as_of']}" for a in d["accounts"]]
        out += ["", "Top holdings:"]
        out += [f"  {h['symbol']:<10} {h['weight']:>6.1%}  {_money(m.value(h['value_usd'])):>10} {m.code}"
                for h in d["top_holdings"]]
        out += ["", f"{d['open_items']} open items" + (": " + "; ".join(d["high_items"]) if d["high_items"] else "")]
        return "\n".join(out)
    _print(args, data, text)


def cmd_holdings(args, conn):
    rows = portfolio.holdings(conn)
    for r in rows:
        r.pop("lines", None)
    m = fx.Money(conn)
    _print(args, rows, lambda rs: "\n".join(
        f"{r['symbol']:<10} {r['weight']:>6.1%} {_money(m.value(r['value_usd'])):>10} {m.code}  {r['sector'] or ''}"
        for r in rs))


def cmd_value(args, conn):
    """Value figures for one name, and a DCF run on the given or suggested inputs (never saved)."""
    from . import value

    sym = args.symbol.upper()
    price = views._last_price(conn, sym, portfolio.current_positions(conn))
    fig = value.figures(conn, sym, price)
    inputs = value.suggested_inputs(fig)
    for k in ("fcf_per_share", "growth1", "growth2", "discount", "terminal_multiple"):
        if getattr(args, k) is not None:
            inputs[k] = getattr(args, k)
    run = (value.calc(**inputs, price=price["price"] if fig.get("price_comparable") else None)
           if inputs["fcf_per_share"] and inputs["fcf_per_share"] > 0 else None)
    data = {"symbol": sym, "figures": fig, "inputs": inputs, "dcf": run,
            "saved_valuation": value.current_valuation(conn, sym)}

    def text(d):
        f = d["figures"]
        if not f["years"]:
            return f"{sym}: no EDGAR figures (not an SEC filer, or `invest edgar --symbol {sym}` has not run)."
        r = lambda v: f"{v:.1%}" if v is not None else "-"  # noqa: E731
        x = lambda v: f"{v:.1f}" if v is not None else "-"  # noqa: E731
        lines = [f"{sym} FY{f['fy']} ({f['currency']}), price {price['price'] if price else '-'}",
                 f"P/E {x(f.get('pe'))}  earnings yield {r(f.get('earnings_yield'))}  P/FCF {x(f.get('p_fcf'))}  "
                 f"FCF yield {r(f.get('fcf_yield'))}  P/B {x(f.get('pb'))}",
                 f"ROE avg {r(f.get('avg_roe'))}  revenue CAGR {r(f.get('revenue_cagr'))}  EPS CAGR {r(f.get('eps_cagr'))}  "
                 f"shares/yr {r(f.get('share_change'))}  net cash {_money(f.get('net_cash'))}"]
        if d["dcf"]:
            i = d["inputs"]
            lines.append(f"DCF on FCF/share {i['fcf_per_share']:.2f}, growth {i['growth1']:.0%} then {i['growth2']:.0%}, "
                         f"discount {i['discount']:.0%}, exit {i['terminal_multiple']:g}x: value {d['dcf']['intrinsic']:.2f}, "
                         f"margin of safety {r(d['dcf']['margin_of_safety'])}, price implies {r(d['dcf']['implied_growth'])} growth")
        if d["saved_valuation"]:
            v = d["saved_valuation"]
            lines.append(f"Owner's saved value {v['intrinsic']:.2f} ({v['saved_at'][:10]})")
        return "\n".join(lines)

    _print(args, data, text)


def cmd_ticker(args, conn):
    data = views.ticker(conn, args.symbol)
    if data["holding"]:
        data["holding"].pop("lines", None)
    _print(args, data)


def cmd_health(args, conn):
    _print(args, health.items(conn), lambda its: "\n".join(
        f"[{i['severity']:<6}] {i['title']}" + (f"  ({i['detail']})" if i["detail"] else "") for i in its) or "Nothing open.")


def cmd_brief(args, conn):
    print(views.brief(conn))


def cmd_sync(args, conn):
    if args.target != "ibkr":
        raise SystemExit("only `invest sync ibkr` exists; a manual account is read by hand (`invest snapshot`)")
    if args.live:
        result = sync_live.run(conn, _job_actor(args), Path(args.live))
    else:
        result = sync_ibkr.run(conn, _job_actor(args), force=args.force,
                               xml_file=Path(args.file) if args.file else None)
    _print(args, result)


def cmd_account(args, conn):
    if args.action == "add":
        aid = actions.add_account(conn, args.actor, args.name, args.kind, args.currency, args.sync_mode,
                                  broker=args.broker, role=args.role, account_id=args.id)
        _print(args, {"account_id": aid})
        return
    if args.action == "edit":
        actions.edit_account(conn, args.actor, args.id, **{k: getattr(args, k) for k in ("name", "broker", "role")
                                                            if getattr(args, k) is not None})
    elif args.action == "remove":
        actions.remove_account(conn, args.actor, args.id)
    rows = store.rows(conn, "SELECT * FROM accounts ORDER BY sort_order")
    _print(args, rows, lambda rs: "\n".join(
        f"{r['id']:<14} {r['name']:<24} {r['kind']:<10} {r['currency']}  {r['sync_mode']}" for r in rs) or "No accounts yet.")


def cmd_groups(args, conn):
    if args.action == "set":
        actions.set_group(conn, args.actor, args.symbol, args.group)
    elif args.action == "import":
        n = actions.import_groups(conn, args.actor, json.loads(Path(args.file).read_text(encoding="utf-8")))
        _print(args, {"set": n})
        return
    groups: dict[str, list[str]] = {}
    for sym, grp in sorted(categories.load(conn).items()):
        groups.setdefault(grp, []).append(sym)
    _print(args, groups, lambda g: "\n".join(f"{k}: {', '.join(v)}" for k, v in sorted(g.items())) or "No groups saved.")


def cmd_plan(args, conn):
    if args.action == "set":
        _print(args, actions.set_plan(conn, args.actor, json.loads(Path(args.file).read_text(encoding="utf-8"))))
    elif args.action == "clear":
        actions.set_plan(conn, args.actor, None)
        _print(args, {"cleared": True})
    else:
        _print(args, plan.config(conn) or {})


def cmd_setting(args, conn):
    if args.key == "base_currency" and args.value is not None:
        fetch.set_base(conn, args.actor, args.value)      # also fetches its rates
    elif args.key and args.value is not None:
        actions.set_setting(conn, args.actor, args.key, args.value)
    known = {r["key"]: r["value"] for r in store.rows(conn, "SELECT key, value FROM settings")}
    rows = [{"key": k, "value": known.get(k), "what": v} for k, v in actions.SETTINGS.items()]
    if args.key:
        rows = [r for r in rows if r["key"] == args.key]
    _print(args, rows, lambda rs: "\n".join(f"{r['key']:<20} {r['value'] or '-':<30} {r['what']}" for r in rs))


def cmd_ibkr(args, conn):
    if args.action == "setup":
        if args.query_id:
            actions.set_setting(conn, args.actor, "ibkr_query_id", args.query_id)
        if args.token_command is not None:
            actions.set_setting(conn, args.actor, "ibkr_token_command", args.token_command)
    has_acct = bool(store.one(conn, "SELECT 1 FROM accounts WHERE sync_mode = 'flex'"))
    data = {"account": has_acct, "query_id": store.setting(conn, "ibkr_query_id"),
            "token_source": sync_ibkr.token_source(conn)}
    _print(args, data, lambda d: "\n".join([
        f"Flex account: {'yes' if d['account'] else 'none (invest account add --sync-mode flex ...)'}",
        f"Query ID:     {d['query_id'] or 'not set (invest ibkr setup --query-id N)'}",
        f"Token:        {d['token_source'] or 'not set (IBKR_FLEX_TOKEN, or invest ibkr setup --token-command ...)'}"]))


def cmd_prices(args, conn):
    _print(args, fetch.refresh_prices(conn, _job_actor(args)))


def cmd_sectors(args, conn):
    _print(args, fetch.fill_sectors(conn, _job_actor(args)))


def cmd_history(args, conn):
    _print(args, fetch.refresh_history(conn, _job_actor(args), full=args.full))


def cmd_etfs(args, conn):
    _print(args, fetch.refresh_etf_holdings(conn, _job_actor(args)))


def cmd_events(args, conn):
    _print(args, fetch.refresh_events(conn, _job_actor(args)))


def cmd_edgar(args, conn):
    from . import edgar
    if args.user_agent:
        edgar.set_user_agent(conn, args.actor, args.user_agent)
        _print(args, {"saved": "SEC contact"})
        return
    _print(args, edgar.refresh(conn, _job_actor(args), [s.upper() for s in args.symbol] or None))


def cmd_fx(args, conn):
    _print(args, fetch.refresh_fx(conn, _job_actor(args)))


def cmd_snapshot(args, conn):
    lines = actions.read_lines(args.file)
    missing = [c for c in {str(ln.get("currency") or "USD").upper() for ln in lines} if fx.rate(conn, c) is None]
    if missing:
        fetch.refresh_fx(conn, _job_actor(args), extra=missing)
    sid = actions.manual_snapshot(conn, args.actor, args.account, lines, args.date or date.today().isoformat(),
                                  cash_usd=args.cash_usd, note=args.note, cash=args.cash)
    _print(args, {"sync_id": sid, "lines": len(lines)})


def cmd_deposits(args, conn):
    if args.action == "import":
        rows = json.loads(Path(args.file).read_text(encoding="utf-8"))
        n = actions.import_deposits(conn, args.actor, args.account, rows, args.source)
        _print(args, {"new_rows": n, "rows_in_file": len(rows)})
        return
    cv = fx.Converter(conn)
    m = views.money_in(conn, args.account, cv=None if args.json else cv)   # text in the base currency
    ccy = "USD" if args.json else cv.ccy

    def text(d):
        if not d:
            return f"No deposits recorded for {args.account}."
        pct = f" ({d['gain_pct']:+.1%})" if d["gain_pct"] is not None else ""
        out = [f"Since {d['first_deposit']}: deposited {_money(d['deposits_usd'])} {ccy}, withdrew "
               f"{_money(d['withdrawals_usd'])} {ccy}, net {_money(d['net_deposits_usd'])} {ccy}",
               f"Equity {_money(d['equity_usd'])} {ccy} on {d['as_of']}: gain {d['gain_usd']:+,.0f} {ccy}{pct}", ""]
        out += [f"  {y['year']}  {_money(y['net_usd']):>10} {ccy}" for y in d["by_year"]]
        return "\n".join(out)
    _print(args, m, text)


def cmd_statement(args, conn):
    from .importers import ibkr_statement
    _print(args, [ibkr_statement.import_file(conn, args.actor, Path(f)) for f in args.file])


def cmd_margin(args, conn):
    from . import risk
    if args.action == "set":
        _print(args, risk.save_calibration(conn, args.actor, args.maintenance, args.positions, args.day, args.source))
        return
    cal = risk.calibration(conn)
    _print(args, cal or {}, lambda d: "No maintenance figure saved." if not d else
           f"IBKR maintenance {_money(d['maintenance'])} USD on {_money(d['positions'])} USD of positions "
           f"({d['maintenance'] / d['positions']:.1%}) on {d['day']}, from {d['source']}")


def cmd_note(args, conn):
    nid = actions.add_note(conn, args.actor, args.symbol, args.body, kind=args.kind, source_url=args.source)
    _print(args, {"note_id": nid})


def cmd_propose(args, conn):
    nid = actions.propose_thesis(conn, args.actor, args.symbol, args.body, why_own=args.why, risks=args.risks,
                                 conviction=args.conviction, target_weight=args.target, max_weight=args.max,
                                 horizon=args.horizon, sell_triggers=args.trigger or [])
    _print(args, {"proposal_id": nid})


def cmd_thesis(args, conn):
    tid = actions.set_thesis(conn, args.actor, args.symbol, args.why, args.risks or "", args.conviction,
                             args.target, args.max, args.horizon)
    for t in args.trigger or []:
        actions.add_trigger(conn, args.actor, args.symbol, t)
    _print(args, {"thesis_id": tid})


def cmd_trigger(args, conn):
    actions.flag_trigger(conn, args.actor, args.id, args.note or "", state=args.state)
    _print(args, {"ok": True})


def cmd_review(args, conn):
    if args.undo:
        actions.unmark_review(conn, args.actor, args.symbol, args.fy, args.item)
    else:
        actions.mark_review(conn, args.actor, args.symbol, args.fy, args.item, args.notes or "")
    _print(args, {"ok": True})


def cmd_decision(args, conn):
    did = actions.add_decision(conn, args.actor, args.symbol, args.action, args.reason, args.date, args.qty,
                               args.price, args.currency, args.account)
    _print(args, {"decision_id": did})


def cmd_metric(args, conn):
    actions.set_metric(conn, args.actor, args.symbol, args.key, args.period, args.value, args.source, args.unit)
    _print(args, {"ok": True})


def cmd_watch(args, conn):
    if args.remove:
        actions.unwatch(conn, args.actor, args.symbol)
    else:
        actions.watch(conn, args.actor, args.symbol, args.reason or "", args.revisit_if, args.target)
    _print(args, {"ok": True})


def cmd_etf(args, conn):
    weights = json.loads(Path(args.file).read_text(encoding="utf-8"))
    n = actions.load_etf(conn, args.actor, args.etf, weights, args.as_of, args.source)
    _print(args, {"rows": n})


def cmd_rule(args, conn):
    if args.key:
        actions.set_rule(conn, args.actor, args.key, args.value)
    _print(args, store.rows(conn, "SELECT * FROM rules ORDER BY key"))


def cmd_balance(args, conn):
    actions.set_balance(conn, args.actor, args.account, args.amount, args.usd_per_unit, args.as_of, args.note)
    _print(args, {"ok": True})


def cmd_instrument(args, conn):
    fields = {k: v for k, v in vars(args).items()
              if k in ("name", "type", "sector", "themes", "country", "cik", "yahoo", "description") and v}
    actions.update_instrument(conn, args.actor, args.symbol, **fields)
    _print(args, store.one(conn, "SELECT * FROM instruments WHERE symbol = ?", (args.symbol.upper(),)))


def cmd_activity(args, conn):
    _print(args, views.activity(conn, args.limit), lambda rs: "\n".join(
        f"{r['at'][:16]}  {r['actor']:<18} {r['action']:<6} {r['tbl']:<14} {r['summary'] or ''}" for r in rs))


def cmd_backup(args, conn):
    from . import upkeep
    _print(args, upkeep.backup(conn))


def cmd_export(args, conn):
    from . import upkeep
    _print(args, {"written": str(upkeep.export_xlsx(conn, args.path))})


def cmd_daily(args, conn):
    """The scheduled job: FX, prices, calendar, weekly EDGAR, then a backup. One failure does not
    stop the rest. IBKR never syncs here: each sync is started by hand, because of IBKR's rate limit."""
    from . import edgar, upkeep
    out = {}
    for name, job in [("fx", lambda: fetch.refresh_fx(conn, _job_actor(args))),
                      ("prices", lambda: fetch.refresh_prices(conn, _job_actor(args))),
                      ("events", lambda: fetch.refresh_events(conn, _job_actor(args))),
                      ("history", lambda: fetch.refresh_history(conn, _job_actor(args),
                                                                full=__import__("datetime").date.today().weekday() == 5)),
                      ("edgar", lambda: edgar.refresh(conn, _job_actor(args)) if edgar.due(conn)
                       else {"skipped": "ran in the last 7 days"}),
                      ("backup", lambda: upkeep.backup(conn))]:
        try:
            out[name] = job()
        except Exception as exc:
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    _print(args, out)
    if any(isinstance(v, dict) and "error" in v for v in out.values()):
        sys.exit(1)


def cmd_demo(args, conn):
    from . import demo
    path = Path(args.db or store.DATA / "demo.db")
    out = demo.build(path, offline=args.offline, replace=args.replace)
    _print(args, out, lambda d: f"Demo DB at {d['db']}: {d['trades']} trades from {d['from']} to {d['to']}, "
                                f"prices from {d['prices']}.\nOpen it: python -m invest --db {d['db']} serve")


def cmd_serve(args, conn):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import server
    print(f"Soroban on http://127.0.0.1:{args.port}/ ({store.db_path()})")
    server.serve(args.port)


def cmd_sql(args, conn):
    """Read-only SQL for agents that need a view the CLI lacks."""
    ro = store.connect_readonly()
    _print(args, store.rows(ro, args.query))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="invest", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--actor", default="owner", help="'owner' or 'agent:<name>'")
    p.add_argument("--db", help="the DB file to use (default data/invest.db, or the INVEST_DB variable)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        sp.add_argument("--actor", default=argparse.SUPPRESS)
        return sp

    add("status", cmd_status, "totals, accounts, top holdings, open items")
    sp = add("demo", cmd_demo, "build a demo DB of a fictional investor (default data/demo.db; --db picks the file)")
    sp.add_argument("--offline", action="store_true", help="seeded prices and rates: no network, the same DB each time")
    sp.add_argument("--replace", action="store_true", help="build over an existing demo DB")
    add("serve", cmd_serve, "run the page on 127.0.0.1").add_argument("--port", type=int, default=8846)
    add("holdings", cmd_holdings, "every company with weight and value")
    add("ticker", cmd_ticker, "everything about one symbol").add_argument("symbol")
    sp = add("value", cmd_value, "value figures and a DCF for one symbol (inputs override the suggested ones)")
    sp.add_argument("symbol")
    sp.add_argument("--fcf-per-share", dest="fcf_per_share", type=float)
    sp.add_argument("--growth1", type=float, help="yearly growth for years 1-5, as a fraction")
    sp.add_argument("--growth2", type=float, help="yearly growth for years 6-10, as a fraction")
    sp.add_argument("--discount", type=float, help="discount rate, as a fraction")
    sp.add_argument("--terminal-multiple", dest="terminal_multiple", type=float)
    add("health", cmd_health, "open items: rule breaches, reviews, triggers, proposals")
    add("brief", cmd_brief, "markdown summary for an agent prompt")
    sp = add("sync", cmd_sync, "fetch IBKR through Flex (one fetch, guarded)")
    sp.add_argument("target", choices=["ibkr"])
    sp.add_argument("--force", action="store_true", help="skip the minimum-gap guard")
    sp.add_argument("--file", help="load a saved Flex XML instead of fetching")
    sp.add_argument("--live", help="store a connector read saved as JSON (a stopgap while Flex fails)")
    sp = add("edgar", cmd_edgar, "refresh SEC filing links and yearly revenue, net income and EPS")
    sp.add_argument("--symbol", action="append", default=[], help="only this name (repeatable)")
    sp.add_argument("--user-agent", help="save the SEC contact (a name and an email) and stop")
    sp = add("account", cmd_account, "list accounts, or add, edit or remove one (owner)")
    sp.add_argument("action", nargs="?", default="list", choices=["list", "add", "edit", "remove"])
    sp.add_argument("--id", help="edit, remove: the account id; add: an id instead of one made from the name")
    sp.add_argument("--name")
    sp.add_argument("--kind", choices=list(actions.KINDS), default="tradeable")
    sp.add_argument("--currency", default="USD", help="add: the account's own currency")
    sp.add_argument("--sync-mode", dest="sync_mode", choices=list(actions.SYNC_MODES), default="manual",
                    help="flex: IBKR Flex sync; manual: share counts you type in; balance: a locked balance")
    sp.add_argument("--broker")
    sp.add_argument("--role", help="one line: what the account is for")
    sp = add("groups", cmd_groups, "stock groups by what a company does, for the Wins and losses tab")
    sp.add_argument("action", nargs="?", default="list", choices=["list", "set", "import"])
    sp.add_argument("symbol", nargs="?")
    sp.add_argument("group", nargs="?", help="set: the group; leave it out to clear the stock's group")
    sp.add_argument("--file", help='import: JSON {"Group": ["SYM", ...]}')
    sp = add("plan", cmd_plan, "the sell-off plan: show it, set it from a JSON file, or clear it (owner)")
    sp.add_argument("action", nargs="?", default="show", choices=["show", "set", "clear"])
    sp.add_argument("--file", help='set: JSON {"core": "SYM", "order": [{"symbols": ["A"], "label": "A", "why": "..."}]}')
    sp = add("setting", cmd_setting, "list settings, or set one (owner); an empty value clears it")
    sp.add_argument("key", nargs="?", choices=list(actions.SETTINGS))
    sp.add_argument("value", nargs="?")
    sp = add("ibkr", cmd_ibkr, "IBKR Flex setup: the query ID and where the token comes from")
    sp.add_argument("action", nargs="?", default="status", choices=["status", "setup"])
    sp.add_argument("--query-id", dest="query_id")
    sp.add_argument("--token-command", dest="token_command",
                    help="a command that prints the Flex token; an empty string clears it")
    add("prices", cmd_prices, "refresh closes for manual-account, watchlist and journal names")
    add("fx", cmd_fx, "refresh the ECB rate of every currency in use")
    add("sectors", cmd_sectors, "sector from Yahoo for every traded stock without one")
    add("history", cmd_history, "daily closes since listing for held names (last 30 days unless --full)"
        ).add_argument("--full", action="store_true", help="refetch every name from its listing (catches splits)")
    add("etfs", cmd_etfs, "refresh the top-10 holdings of each held ETF from Yahoo (look-through)")
    add("events", cmd_events, "refresh earnings and ex-dividend dates for held stocks and watched names")
    sp = add("snapshot", cmd_snapshot, "record a hand read of a manual account")
    sp.add_argument("account")
    sp.add_argument("--file", required=True, help="a CSV with a header row (symbol, quantity, price, currency, "
                    "avg_cost, name) or a JSON list of the same; currency defaults to USD")
    sp.add_argument("--date", help="the day of the read (default today)")
    sp.add_argument("--cash", type=float, help="cash in the account's own currency")
    sp.add_argument("--cash-usd", type=float, default=0.0, help="cash in US dollars (when --cash is not given)")
    sp.add_argument("--note")
    sp = add("deposits", cmd_deposits, "money put in against equity now, or import statement deposits")
    sp.add_argument("action", nargs="?", default="show", choices=["show", "import"])
    sp.add_argument("--account", default="ibkr")
    sp.add_argument("--file", help="import: JSON list of {day, amount, currency, amount_usd}")
    sp.add_argument("--source", default="", help="import: the statement the rows come from")
    sp = add("statement", cmd_statement, "import IBKR history older than Flex: annual statements, PortfolioAnalyst NAV")
    sp.add_argument("action", choices=["import"])
    sp.add_argument("--file", nargs="+", required=True, help="JSON files saved in data/raw")
    sp = add("margin", cmd_margin, "the maintenance margin IBKR shows, which the crash map scales its rates to")
    sp.add_argument("action", nargs="?", default="show", choices=["show", "set"])
    sp.add_argument("--maintenance", type=float, help="set: Maintenance Margin, USD")
    sp.add_argument("--positions", type=float, help="set: Securities Gross Position Value, USD")
    sp.add_argument("--day", help="set: YYYY-MM-DD the figure was read")
    sp.add_argument("--source", default="IBKR portal, Portfolio > Balances")
    sp = add("note", cmd_note, "add a note, assessment or alert")
    sp.add_argument("action", choices=["add"])
    sp.add_argument("symbol", nargs="?")
    sp.add_argument("--body", required=True)
    sp.add_argument("--kind", default="note", choices=["note", "assessment", "alert"])
    sp.add_argument("--source", help="URL the note rests on")
    sp = add("propose", cmd_propose, "propose a thesis change for the owner to accept")
    sp.add_argument("what", choices=["thesis"])
    sp.add_argument("symbol")
    sp.add_argument("--body", required=True, help="why the change is proposed")
    sp.add_argument("--why")
    sp.add_argument("--risks")
    sp.add_argument("--conviction", type=int)
    sp.add_argument("--target", type=float, help="target weight as a fraction")
    sp.add_argument("--max", type=float, help="max weight as a fraction")
    sp.add_argument("--horizon")
    sp.add_argument("--trigger", action="append", help="a sell trigger (repeatable)")
    sp = add("thesis", cmd_thesis, "owner: write a thesis version")
    sp.add_argument("symbol")
    sp.add_argument("--why", required=True)
    sp.add_argument("--risks")
    sp.add_argument("--conviction", type=int)
    sp.add_argument("--target", type=float)
    sp.add_argument("--max", type=float)
    sp.add_argument("--horizon")
    sp.add_argument("--trigger", action="append")
    sp = add("trigger", cmd_trigger, "flag a sell trigger (agents), or set its state (owner)")
    sp.add_argument("action", choices=["flag"])
    sp.add_argument("id", type=int)
    sp.add_argument("--note")
    sp.add_argument("--state", default="flagged", choices=["flagged", "hit", "watching", "retired"])
    sp = add("review", cmd_review, "mark a review item done")
    sp.add_argument("action", choices=["mark"])
    sp.add_argument("symbol")
    sp.add_argument("--fy", type=int, required=True)
    sp.add_argument("--item", required=True, choices=list(actions.REVIEW_ITEMS))
    sp.add_argument("--notes")
    sp.add_argument("--undo", action="store_true")
    sp = add("decision", cmd_decision, "owner: record a buy, add, trim, sell, pass or watch")
    sp.add_argument("action", choices=["buy", "add", "trim", "sell", "pass", "watch"])
    sp.add_argument("symbol")
    sp.add_argument("--reason", required=True)
    sp.add_argument("--date")
    sp.add_argument("--qty", type=float)
    sp.add_argument("--price", type=float)
    sp.add_argument("--currency")
    sp.add_argument("--account")
    sp = add("metric", cmd_metric, "record a dated fact with its source")
    sp.add_argument("action", choices=["set"])
    sp.add_argument("symbol")
    sp.add_argument("key")
    sp.add_argument("period")
    sp.add_argument("value", type=float)
    sp.add_argument("--source", required=True)
    sp.add_argument("--unit")
    sp = add("watch", cmd_watch, "add or remove a watchlist name")
    sp.add_argument("action", choices=["add", "remove"])
    sp.add_argument("symbol")
    sp.add_argument("--reason")
    sp.add_argument("--revisit-if")
    sp.add_argument("--target", type=float)
    sp.set_defaults(remove=False)
    sp = add("etf", cmd_etf, "load ETF constituent weights for look-through")
    sp.add_argument("action", choices=["load"])
    sp.add_argument("etf")
    sp.add_argument("--file", required=True, help='JSON {"AAPL": 0.12, ...} as fractions')
    sp.add_argument("--as-of", required=True)
    sp.add_argument("--source", required=True)
    sp = add("rule", cmd_rule, "list rules, or set one (owner)")
    sp.add_argument("key", nargs="?")
    sp.add_argument("value", nargs="?", type=float)
    sp = add("balance", cmd_balance, "owner: set a locked account balance")
    sp.add_argument("account")
    sp.add_argument("amount", type=float)
    sp.add_argument("--usd-per-unit", type=float, required=True)
    sp.add_argument("--as-of")
    sp.add_argument("--note")
    sp = add("instrument", cmd_instrument, "set name, sector, themes, CIK or Yahoo symbol")
    sp.add_argument("symbol")
    for f in ("name", "type", "sector", "themes", "country", "cik", "yahoo", "description"):
        sp.add_argument(f"--{f}")
    add("activity", cmd_activity, "the change log").add_argument("--limit", type=int, default=40)
    add("sql", cmd_sql, "read-only SQL").add_argument("query")
    add("backup", cmd_backup, "copy the DB to data/backups (keeps 14), and weekly to the backup_offsite_dir setting")
    add("export", cmd_export, "write a read-only Excel copy (default: the export_path setting, else Documents)"
        ).add_argument("path", nargs="?")
    add("daily", cmd_daily, "scheduled job: FX, prices, calendar, price history (full on Saturdays), "
                            "EDGAR, backup (no IBKR sync)")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "watch":
        args.remove = args.action == "remove"
    if args.db and args.cmd != "demo":
        os.environ["INVEST_DB"] = str(Path(args.db).resolve())
    conn = None if args.cmd in ("demo", "serve") else store.connect()   # those open their own
    try:
        args.fn(args, conn)
    except (actions.Forbidden, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # surfaced to agents as one line plus a non-zero exit
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0
