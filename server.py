"""Soroban page server: static files plus a JSON API over the `invest` package.

Binds 127.0.0.1 only. Writes from the page act as 'owner' and go through `invest.actions`, so
the audit log and the agent rules apply exactly as on the CLI. A POST must carry this server's own
Origin (or none) and a JSON body, so a website open in Chrome cannot write to it.
`python server.py [port]` runs it in a console; `Investments.pyw` is the Windows launcher.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from fnmatch import fnmatchcase as fnmatch
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from invest import actions, costs, fetch, fx, health, performance, plan, portfolio, risk, store, sync_ibkr, value, views  # noqa: E402

APP = "soroban"
HOST = "127.0.0.1"
PORT = 8846
IDLE_MINUTES = 240
THEMES = ("washi", "banknote")  # the default first; static/themes.css holds each one
STATIC = HERE / "static"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon",
         ".png": "image/png", ".woff2": "font/woff2", ".json": "application/json"}


def _code_version() -> str:
    h = hashlib.sha1()
    files = sorted([*HERE.glob("invest/**/*.py"), *HERE.glob("invest/migrations/*.sql"), HERE / "server.py",
                    *STATIC.glob("**/*")])
    for f in files:
        if f.is_file():
            h.update(f.name.encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


VERSION = _code_version()
_last_request = time.monotonic()
_sync_state = {"running": False, "last": None, "error": None}
_local = threading.local()


def conn():
    c = getattr(_local, "conn", None)
    if c is None:
        c = _local.conn = store.connect()
    return c


def theme() -> str:
    row = store.one(conn(), "SELECT value FROM settings WHERE key = 'ui_theme'")
    return row["value"] if row and row["value"] in THEMES else THEMES[0]


def page_meta() -> dict:
    """What every page needs before its first request: the accounts and whether an IBKR Flex account exists."""
    accts = store.rows(conn(), "SELECT id, name, broker, kind, currency, sync_mode FROM accounts ORDER BY sort_order")
    for a in accts:
        a["short"] = "IBKR" if a["sync_mode"] == "flex" else a["name"]
    return {"accounts": accts, "has_flex": any(a["sync_mode"] == "flex" for a in accts), "base": fx.base(conn())}


def post_base_currency(b):
    return fetch.set_base(conn(), "owner", str(b.get("currency") or ""))


def post_theme(b):
    if b.get("theme") not in THEMES:
        raise ValueError(f"theme must be one of {', '.join(THEMES)}")
    store.upsert(conn(), "owner", "settings", {"key": "ui_theme"}, {"value": b["theme"]}, f"Page theme: {b['theme']}")
    return {"theme": b["theme"]}


def _strip_lines(h: dict) -> dict:
    out = dict(h)
    out["lines"] = [{k: ln[k] for k in ("account_id", "symbol", "asset_class", "quantity", "mark", "currency",
                                        "value_usd", "cost_usd", "avg_cost", "unrealized_usd", "put_call",
                                        "strike", "expiry", "as_of", "priced_from")} for ln in h["lines"]]
    return out


# GET routes ---------------------------------------------------------------------------------------

def _scoped_snapshot(c, q):
    """The page's account scope: IBKR alone unless ?scope=all asks for every account."""
    scope = q.get("scope", "ibkr")
    if scope not in ("ibkr", "all"):
        raise ValueError("scope must be ibkr or all")
    return portfolio.snapshot(c, None if scope == "all" else scope)


def api_overview(q):
    c = conn()
    snap = _scoped_snapshot(c, q)
    for a in snap["accounts"]:
        a.pop("last_sync", None)
    snap["health"] = health.items(c, snap)  # before the lines are stripped
    snap["holdings"] = [_strip_lines(h) for h in snap["holdings"]]
    positions = portfolio.current_positions(c)
    for h in snap["holdings"]:
        h["value"] = value.summary(c, h["symbol"], views._last_price(c, h["symbol"], positions))
        th = health.current_thesis(c, h["symbol"])
        h["thesis"] = {k: th[k] for k in ("version", "written_at", "conviction", "target_weight", "max_weight")} if th else None
        rs = health.review_status(c, h, __import__("datetime").date.today())
        h["review"] = {"fiscal_year": rs["fiscal_year"], "item": rs["item"], "done": bool(rs["done"]),
                       "overdue": rs["overdue"], "due": rs["due"]}
        ev = store.one(c, "SELECT day FROM events WHERE symbol = ? AND kind = 'earnings' AND day >= date('now') "
                          "ORDER BY day LIMIT 1", (h["symbol"],))
        h["next_earnings"] = ev["day"] if ev else None
        h["open_triggers"] = (store.one(c, "SELECT COUNT(*) n FROM sell_triggers WHERE symbol = ? AND state IN "
                                           "('flagged','hit')", (h["symbol"],)) or {}).get("n", 0)
    snap["history"] = portfolio.history(c)
    snap["income"] = views.income(c)
    snap["money_in"] = views.money_in(c, "ibkr", snap, fx.Converter(c))   # in the base currency already
    snap["rules"] = {r["key"]: r["value"] for r in store.rows(c, "SELECT key, value FROM rules")}
    rate, why = risk.maintenance_rate(c)
    snap["maintenance"] = {"rate": rate, "source": why}
    snap["sync"] = dict(_sync_state)
    return snap


def api_ticker(q):
    data = views.ticker(conn(), q["symbol"])
    if data["holding"]:
        data["holding"] = _strip_lines(data["holding"])
    return data


def api_search(_q):
    c = conn()
    held = {h["symbol"] for h in portfolio.holdings(c)}
    rows = store.rows(c, "SELECT symbol, name, type, sector FROM instruments ORDER BY symbol")
    for r in rows:
        r["held"] = r["symbol"] in held
    return rows


def api_accounts(_q):
    c = conn()
    positions = portfolio.current_positions(c)
    accts = portfolio.account_summaries(c, positions)
    for a in accts:
        a.pop("last_sync", None)
        a["syncs"] = store.rows(c, "SELECT id, source, started_at, statement_date, status, error, actor FROM syncs "
                                   "WHERE account_id = ? ORDER BY id DESC LIMIT 6", (a["id"],))
        a["positions"] = [p for p in positions if p["account_id"] == a["id"]]
        a["latest_value"] = store.one(c, "SELECT * FROM account_values WHERE account_id = ? ORDER BY as_of DESC LIMIT 1",
                                      (a["id"],))
    rates = [{"currency": r["pair"][3:], "per_usd": r["rate"], "day": r["day"]}
             for r in store.rows(c, "SELECT * FROM fx_rates WHERE (pair, day) IN "
                                    "(SELECT pair, MAX(day) FROM fx_rates GROUP BY pair) ORDER BY pair")]
    ibkr = {"query_id": store.setting(c, "ibkr_query_id"), "token": sync_ibkr.token_source(c)}
    return {"accounts": accts, "fx": rates, "base": fx.base(c), "ibkr": ibkr,
            "rules": store.rows(c, "SELECT * FROM rules ORDER BY key"), "sync": dict(_sync_state)}


def api_reviews(_q):
    c = conn()
    return {"reviews": store.rows(c, "SELECT * FROM reviews WHERE fiscal_year >= strftime('%Y','now') - 3"),
            "filings": store.rows(c, "SELECT symbol, form, fiscal_year, filed_on, url FROM filings "
                                     "WHERE form IN ('10-K','20-F','40-F') AND fiscal_year >= strftime('%Y','now') - 3"),
            "events": store.rows(c, "SELECT * FROM events WHERE day >= date('now') ORDER BY day")}


GETS = {
    "/api/reviews": api_reviews,
    "/api/overview": api_overview,
    "/api/ticker": api_ticker,
    "/api/search": api_search,
    "/api/accounts": api_accounts,
    "/api/health": lambda q: health.items(conn(), _scoped_snapshot(conn(), q)),
    "/api/journal": lambda q: views.journal(conn()),
    "/api/watchlist": lambda q: views.watchlist(conn()),
    "/api/activity": lambda q: views.activity(conn(), int(q.get("limit", 300))),
    "/api/brief": lambda q: {"markdown": views.brief(conn())},
    "/api/costs": lambda q: costs.report(conn()),
    "/api/plan": lambda q: plan.report(conn()),
    "/api/projection": lambda q: performance.project(conn(), q.get("basis", "inception"), int(q.get("years", 5)),
                                                      float(q.get("monthly", 0)) / fx.Converter(conn()).spot()),
    "/api/results": lambda q: performance.results(conn()),
    "/api/performance": lambda q: performance.report(conn()),
    "/api/risk": lambda q: risk.crash_map(conn(), q.get("symbol") or None,
                                          float(q["fall"]) if q.get("fall") else None,
                                          q.get("start", "ath"), float(q.get("buffer", 0))),
    "/api/value/calc": lambda q: value.calc(float(q["fcf_per_share"]), float(q["growth1"]), float(q["growth2"]),
                                            float(q["discount"]), float(q["terminal_multiple"]),
                                            _f(q.get("price"))),
}


# POST routes --------------------------------------------------------------------------------------

def _f(v):
    return None if v in (None, "") else float(v)


def _i(v):
    return None if v in (None, "") else int(v)


def post_thesis(b):
    c = conn()
    tid = actions.set_thesis(c, "owner", b["symbol"], b.get("why_own", ""), b.get("risks", ""),
                             _i(b.get("conviction")), _f(b.get("target_weight")), _f(b.get("max_weight")),
                             b.get("horizon") or None)
    return {"thesis_id": tid}


def _sync_worker(force: bool):
    try:
        result = sync_ibkr.run(store.connect(), "owner", force=force)
        _sync_state.update(last=result, error=None)
    except Exception as exc:
        _sync_state.update(error=f"{type(exc).__name__}: {exc}")
    finally:
        _sync_state["running"] = False


def post_sync(b):
    if _sync_state["running"]:
        return {"started": False, "reason": "A sync is already running."}
    sync_ibkr.guard(conn(), bool(b.get("force")))  # raises with a readable reason
    _sync_state.update(running=True, error=None)
    threading.Thread(target=_sync_worker, args=(bool(b.get("force")),), daemon=True).start()
    return {"started": True}


def post_account(b):
    c, act = conn(), b.get("action")
    if act == "add":
        return {"id": actions.add_account(c, "owner", b.get("name", ""), b.get("kind", ""), b.get("currency", ""),
                                          b.get("sync_mode", ""), broker=b.get("broker"), role=b.get("role"))}
    if act == "edit":
        actions.edit_account(c, "owner", b["id"], **{k: b[k] for k in ("name", "broker", "role") if k in b})
        return {"id": b["id"]}
    if act == "remove":
        actions.remove_account(c, "owner", b["id"])
        return {"id": b["id"]}
    raise ValueError("action must be add, edit or remove")


def post_holdings(b):
    """A hand read typed into the page: every line the manual account holds now, plus its cash."""
    c = conn()
    lines = b.get("lines") or []
    need = {str(ln.get("currency") or "USD").upper() for ln in lines}
    need.add(actions._account(c, b["account_id"])["currency"])
    missing = [x for x in need if fx.rate(c, x) is None]
    if missing:
        fetch.refresh_fx(c, "owner", extra=missing)
    cash = b.get("cash")
    sid = actions.manual_snapshot(c, "owner", b["account_id"], lines, b.get("as_of") or time.strftime("%Y-%m-%d"),
                                  note=b.get("note") or None, cash=float(cash) if cash not in (None, "") else 0.0)
    return {"sync_id": sid, "lines": len(lines)}


def post_prices(_b):
    c = conn()
    return {"fx": fetch.refresh_fx(c, "owner"), "prices": fetch.refresh_prices(c, "owner"),
            "events": fetch.refresh_events(c, "owner"), "etfs": fetch.refresh_etf_holdings(c, "owner")}


# Base currency -----------------------------------------------------------------------------------
# Storage and the modules work in US dollars; a GET answer turns its money into the base currency here.
# Money is every key ending in `_usd` (except the rates in RATE_KEYS) plus the paths below, written with
# `#` for a list item and `*` for any key. A dict with a `day` converts at that day's rate, the rest at
# today's. Prices stay in their own currency. /api/performance converts itself, per day, because its returns
# change with the rate too.
RATE_KEYS = {"fx_to_usd", "per_usd"}
_PL = ["bought", "dividends", "open", "opt_bought", "options", "spent", "stock", "stock_taken", "taken", "total",
       "value", "best.total", "worst.total"]
MONEY_PATHS = {
    "/api/overview": ["holdings#.accounts.*", "income.monthly#.total"],
    "/api/ticker": ["holding.accounts.*"] + [f"result.{k}" for k in _PL],
    "/api/results": ["open", "taken", "total"] + [f"{g}#.{k}" for g in ("names", "groups", "sectors") for k in _PL],
    "/api/costs": [
        *[f"interest.{k}" for k in ("accrued_this_month", "deposit_to_cap", "equity", "last_12m", "loan",
                                     "per_year_now", "positions", "saved_at_cap", "total")],
        "joinable.saved", "joinable.top#.paid", "joinable.top#.value", "joinable.top#.as_one",
        *[f"months#.{k}" for k in ("interest", "options", "other", "stocks")],
        *[f"options.by_underlying#.{k}" for k in ("after", "before", "cost")],
        *[f"options.{k}" for k in ("cost", "cost_per_contract", "low_premium_cost", "premium", "result_after",
                                    "result_before")],
        "repricing.actual", "repricing.fixed", "repricing.tiered", "size_bands#.cost", "size_bands#.value",
        "size_bands#.from", "size_bands#.to",
        *[f"totals.{k}" for k in ("commission", "commission_12m", "fees", "options", "other", "stock_realized",
                                   "stock_value", "stocks")],
    ],
    "/api/plan": ["equity", "excess", "excess_at_next", "loan", "what_if_deposit", "steps#.excess_before",
                  "steps#.loan_after", "steps#.sold", "trims#.loan_after"],
    "/api/risk": ["account.*", "calibration.maintenance", "calibration.positions", "curve#.equity", "curve#.required",
                  "names#.value", "*.after.*", "*.defend.*", "*.interest_saved.*"],
    "/api/projection": ["start_equity", "loan", "call_level_now", "monthly", "end.p*", "end.put_in",
                        "end.call_level", "months#.p*", "months#.put_in", "months#.call_level", "bench.*.p*#"],
}
CONVERTS_ITSELF = {"/api/performance"}
OWN_KEYS = {"/api/overview": {"money_in"}}   # top-level keys a route already gives in the base currency


def to_base(route: str, out, cv: fx.Converter | None = None):
    """`out` with its money in the base currency (unchanged when the base is USD)."""
    cv = cv or fx.Converter(conn())
    if cv.ccy == "USD" or route in CONVERTS_ITSELF:
        return out
    pats = MONEY_PATHS.get(route, [])
    own = OWN_KEYS.get(route, set())

    def money(path: str, key: str) -> bool:
        return (key.endswith("_usd") and key not in RATE_KEYS) or any(fnmatch(path, p) for p in pats)

    def walk(o, path: str, day: str | None):
        if isinstance(o, dict):
            d = o.get("day") if isinstance(o.get("day"), str) and len(o["day"]) >= 10 else day
            for k, v in o.items():
                p = f"{path}.{k}" if path else k
                if p in own:
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool) and money(p, k):
                    o[k] = v * cv.factor(d)
                else:
                    walk(v, p, d)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                if isinstance(v, (int, float)) and not isinstance(v, bool) and any(fnmatch(path + "#", p) for p in pats):
                    o[i] = v * cv.factor(day)
                else:
                    walk(v, path + "#", day)

    walk(out, "", None)
    return out


def _flex_only(fn):
    """A route that needs IBKR history answers {"no_flex": true} until the first good Flex sync."""
    return lambda q: fn(q) if portfolio.has_flex_data(conn()) else {"no_flex": True}


for _route in ("/api/costs", "/api/projection", "/api/performance", "/api/risk"):
    GETS[_route] = _flex_only(GETS[_route])


POSTS = {
    "/api/thesis": post_thesis,
    "/api/trigger/add": lambda b: {"id": actions.add_trigger(conn(), "owner", b["symbol"], b["text"])},
    "/api/trigger/state": lambda b: actions.flag_trigger(conn(), "owner", int(b["id"]), b.get("note", ""), b["state"]),
    "/api/review": lambda b: actions.mark_review(conn(), "owner", b["symbol"], int(b["fiscal_year"]), b["item"],
                                                 b.get("notes", "")),
    "/api/review/undo": lambda b: actions.unmark_review(conn(), "owner", b["symbol"], int(b["fiscal_year"]), b["item"]),
    "/api/decision": lambda b: {"id": actions.add_decision(
        conn(), "owner", b["symbol"], b["action"], b.get("reason", ""), b.get("decided_on") or None,
        _f(b.get("quantity")), _f(b.get("price")), b.get("currency") or None, b.get("account_id") or None,
        review_after=b.get("review_after") or None)},
    "/api/decision/update": lambda b: actions.update_decision(conn(), "owner", int(b["id"]),
                                                              **{k: v for k, v in b.items() if k != "id"}),
    "/api/note": lambda b: {"id": actions.add_note(conn(), "owner", b.get("symbol") or None, b["body"],
                                                   b.get("kind", "note"), b.get("source_url") or None)},
    "/api/note/resolve": lambda b: actions.resolve_note(conn(), "owner", int(b["id"]), bool(b["accept"])),
    "/api/watch": lambda b: actions.watch(conn(), "owner", b["symbol"], b.get("reason", ""),
                                          b.get("revisit_if") or None, _f(b.get("target_price"))),
    "/api/unwatch": lambda b: actions.unwatch(conn(), "owner", b["symbol"]),
    "/api/rule": lambda b: actions.set_rule(conn(), "owner", b["key"], float(b["value"])),
    "/api/balance": lambda b: actions.set_balance(conn(), "owner", b["account_id"], float(b["balance"]),
                                                  float(b["usd_per_unit"]), b.get("as_of") or None, b.get("note")),
    "/api/instrument": lambda b: actions.update_instrument(conn(), "owner", b["symbol"],
                                                           **{k: v for k, v in b.items() if k != "symbol"}),
    "/api/valuation": lambda b: actions.save_valuation(
        conn(), "owner", b["symbol"], float(b["fcf_per_share"]), float(b["growth1"]), float(b["growth2"]),
        float(b["discount"]), float(b["terminal_multiple"]), _f(b.get("price")), b.get("currency") or "USD",
        b.get("note") or None),
    "/api/sync": post_sync,
    "/api/prices": post_prices,
    "/api/theme": post_theme,
    "/api/base_currency": post_base_currency,
    "/api/plan": lambda b: {"plan": actions.set_plan(conn(), "owner", b.get("plan"))},
    "/api/setting": lambda b: actions.set_setting(conn(), "owner", b["key"], b.get("value")),
    "/api/account": post_account,
    "/api/holdings": post_holdings,
}


class Handler(BaseHTTPRequestHandler):
    server_version = "Soroban/1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        global _last_request
        _last_request = time.monotonic()
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/ping":
            return self._json({"app": APP, "version": VERSION, "pid": os.getpid()})
        if url.path in GETS:
            try:
                return self._json(to_base(url.path, GETS[url.path](q)))
            except (ValueError, KeyError) as exc:
                return self._json({"error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
        rel = unquote(url.path).lstrip("/") or "index.html"
        target = (STATIC / rel).resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            target = STATIC / "index.html"  # client-side routes fall back to the page
        body = target.read_bytes()
        if target.name == "index.html":  # the saved theme is in the first paint, so the page never flashes
            shown = q["theme"] if q.get("theme") in THEMES else theme()  # ?theme= previews without saving
            body = body.replace(b'<html lang="en">', f'<html lang="en" data-theme="{shown}">'.encode())
            meta = json.dumps(page_meta(), ensure_ascii=False).replace("</", "<\\/")
            body = body.replace(b"</head>", f'<script type="application/json" id="meta">{meta}</script></head>'.encode())
        self._send(200, body, TYPES.get(target.suffix, "application/octet-stream"))

    def do_POST(self):
        global _last_request
        _last_request = time.monotonic()
        path = urlparse(self.path).path
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin not in (f"http://{host}",):
            return self._json({"error": "cross-origin write refused"}, 403)
        if path == "/api/quit":
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return self._json({"ok": True})
        if path not in POSTS:
            return self._json({"error": "not found"}, 404)
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._json({"error": "JSON body required"}, 415)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            result = POSTS[path](body)
            return self._json(result if result is not None else {"ok": True})
        except actions.Forbidden as exc:
            return self._json({"error": str(exc)}, 403)
        except (ValueError, KeyError, sync_ibkr.flex.FlexError) as exc:
            return self._json({"error": str(exc)}, 400)
        except Exception as exc:
            traceback.print_exc()
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)


def _idle_watch(server):
    while True:
        time.sleep(60)
        if time.monotonic() - _last_request > IDLE_MINUTES * 60 and not _sync_state["running"]:
            server.shutdown()
            return


def serve(port: int = PORT, on_ready=None) -> None:
    server = ThreadingHTTPServer((HOST, port), Handler)
    threading.Thread(target=_idle_watch, args=(server,), daemon=True).start()
    if on_ready:
        threading.Thread(target=on_ready, args=(f"http://{HOST}:{port}/",), daemon=True).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    print(f"Soroban on http://{HOST}:{port}/")
    serve(port)
