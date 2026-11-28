"""A demo DB for a fictional investor: `python -m invest demo` writes data/demo.db.

Three accounts: an IBKR margin account replayed day by day from real closes (deposits, buys, quarterly
trims, a few call options, margin interest, dividends), a second broker typed in by hand, and a locked
pension. Then theses, sell triggers, decisions, reviews, journal notes, a watchlist, a saved valuation,
stock groups and a sell-off plan. Online it takes Yahoo closes and ECB rates; `--offline` draws seeded
prices instead, so the build needs no network and gives the same DB each time.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from . import actions, fetch, store

YEARS = 3
TARGETS = {"MSFT": 0.30, "AAPL": 0.10, "NVDA": 0.10, "AMZN": 0.10, "GOOGL": 0.08, "QQQ": 0.08, "META": 0.07,
           "COST": 0.06, "V": 0.06, "JPM": 0.05}
GROSS = 1.6                 # positions over equity the replay aims for
FIRST_DEPOSIT, MONTHLY = 30_000.0, 1_500.0
YIELD = {"MSFT": 0.008, "AAPL": 0.005, "COST": 0.006, "V": 0.007, "JPM": 0.022, "QQQ": 0.006, "GOOGL": 0.004,
         "META": 0.003, "VOO": 0.013, "KO": 0.03}
LOAN_RATE = {"2023": 6.83, "2024": 6.33, "2025": 5.83, "2026": 5.33}     # % a year, IBKR-like benchmark + 1.5
MANUAL = [("VOO", 15), ("KO", 60), ("SAP.DE", 25)]
INSTRUMENTS = {
    "MSFT": ("Microsoft", "stock", "Information Technology", "US"),
    "AAPL": ("Apple", "stock", "Information Technology", "US"),
    "NVDA": ("NVIDIA", "stock", "Information Technology", "US"),
    "AMZN": ("Amazon.com", "stock", "Consumer Discretionary", "US"),
    "GOOGL": ("Alphabet Class A", "stock", "Communication Services", "US"),
    "META": ("Meta Platforms", "stock", "Communication Services", "US"),
    "COST": ("Costco Wholesale", "stock", "Consumer Staples", "US"),
    "V": ("Visa", "stock", "Financials", "US"),
    "JPM": ("JPMorgan Chase", "stock", "Financials", "US"),
    "QQQ": ("Invesco QQQ Trust", "etf", None, "US"),
    "VOO": ("Vanguard S&P 500 ETF", "etf", None, "US"),
    "KO": ("Coca-Cola", "stock", "Consumer Staples", "US"),
    "SAP.DE": ("SAP", "stock", "Information Technology", "DE"),
    "SPY": ("SPDR S&P 500 ETF", "etf", None, "US"),
}
# Offline price paths: a start price, a yearly drift, a beta to one shared market path, and the name's own
# yearly volatility on top of it.
SYNTH = {"MSFT": (240, 0.18, 1.1, 0.18), "AAPL": (130, 0.15, 1.1, 0.20), "NVDA": (15, 0.55, 1.8, 0.40),
         "AMZN": (95, 0.20, 1.2, 0.25), "GOOGL": (90, 0.20, 1.1, 0.24), "META": (120, 0.35, 1.3, 0.32),
         "COST": (480, 0.18, 0.7, 0.15), "V": (205, 0.12, 0.9, 0.14), "JPM": (130, 0.15, 1.0, 0.18),
         "QQQ": (270, 0.16, 1.15, 0.06), "VOO": (350, 0.12, 1.0, 0.03), "KO": (58, 0.05, 0.5, 0.12),
         "SAP.DE": (95, 0.22, 0.9, 0.20), "SPY": (380, 0.12, 1.0, 0.03)}
MARKET_VOL = 0.17
OWNER, AGENT = "owner", "agent:analyst"


def build(path: Path, offline: bool = False, replace: bool = False) -> dict:
    """Write the demo DB at `path` and return a short summary."""
    path = Path(path)
    if path.exists():
        if not replace:
            raise ValueError(f"{path} exists; pass --replace to build the demo over it")
        if store.db_path().resolve() == path.resolve() and not _is_demo(path):
            raise ValueError(f"{path} is not a demo DB; the demo never replaces real data")
        for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            p.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = store.connect(path)
    today = date.today()
    start = date(today.year - YEARS, today.month, 1)
    _accounts(conn)
    _instruments(conn)
    if offline:
        _synthetic_closes(conn, start, today)
        _synthetic_fx(conn, start)
    else:
        fetch.refresh_history(conn, "system", {s: s for s in INSTRUMENTS}, full=True)
        for ccy in ("EUR",):
            fetch.refresh_fx_history(conn, "system", ccy, first=start.isoformat())
    closes = _closes(conn)
    days = [d for d, _ in closes["QQQ"] if d >= start.isoformat()]
    replay = _replay(conn, closes, days)
    _manual_and_pension(conn, closes, days)
    _journal(conn, closes, days[-1])
    if not offline:
        for job in (fetch.refresh_etf_holdings, fetch.refresh_events):
            try:
                job(conn, "system")
            except Exception:  # extras: the demo stands without them
                pass
    store.set_setting(conn, "system", "demo", "1", "Demo DB")
    conn.close()
    return {"db": str(path), "from": days[0], "to": days[-1], "prices": "seeded" if offline else "Yahoo Finance",
            **replay}


def _is_demo(path: Path) -> bool:
    import sqlite3
    try:
        c = sqlite3.connect(path)
        row = c.execute("SELECT value FROM settings WHERE key = 'demo'").fetchone()
        c.close()
        return bool(row)
    except sqlite3.Error:
        return False


def _accounts(conn) -> None:
    actions.add_account(conn, OWNER, "Interactive Brokers", "tradeable", "USD", "flex", broker="IBKR",
                        role="Main account, on margin")
    actions.add_account(conn, OWNER, "Second broker", "tradeable", "USD", "manual", account_id="second",
                        broker="Other", role="Long-term holdings, typed in by hand")
    actions.add_account(conn, OWNER, "Company pension", "locked", "EUR", "balance", account_id="pension",
                        role="Locked until retirement")


def _instruments(conn) -> None:
    for sym, (name, typ, sector, country) in INSTRUMENTS.items():
        store.upsert(conn, "system", "instruments", {"symbol": sym}, {
            "name": name, "type": typ, "sector": sector, "country": country,
            "currency": "EUR" if sym.endswith(".DE") else "USD", "exchange": "XETRA" if sym.endswith(".DE") else None})


def _synthetic_closes(conn, start: date, today: date) -> None:
    rng = np.random.default_rng(7)
    first = date(start.year - 5, 1, 2)
    days = np.arange(np.datetime64(first), np.datetime64(today), dtype="datetime64[D]")
    days = [str(d) for d in days[np.is_busday(days)]]
    market = rng.normal(0.0, MARKET_VOL / math.sqrt(252), len(days))
    rows = []
    for sym, (p0, mu, beta, own) in SYNTH.items():
        var = (beta * MARKET_VOL) ** 2 + own * own
        steps = (mu - var / 2) / 252 + beta * market + rng.normal(0.0, own / math.sqrt(252), len(days))
        rows += [{"symbol": sym, "day": d, "close": round(float(p0 * math.exp(s)), 2), "source": "demo"}
                 for d, s in zip(days, np.cumsum(steps))]
    store.bulk(conn, "system", "price_history", rows, "demo closes")


def _synthetic_fx(conn, start: date) -> None:
    store.bulk(conn, "system", "fx_rates", [{"day": start.isoformat(), "pair": p, "rate": r, "source": "demo"}
                                            for p, r in (("USDGBP", 0.79), ("USDEUR", 0.92))], "demo rates")


def _closes(conn) -> dict[str, list[tuple[str, float]]]:
    out = defaultdict(list)
    for r in store.rows(conn, "SELECT symbol, day, close FROM price_history ORDER BY symbol, day"):
        out[r["symbol"]].append((r["day"], r["close"]))
    return out


def _price_on(closes: dict, days: list[str]) -> dict[str, dict[str, float]]:
    """Each name's close on each replay day, the last earlier close filling a gap."""
    out = {}
    for sym, series in closes.items():
        j, px, row = 0, None, {}
        for d in days:
            while j < len(series) and series[j][0] <= d:
                px = series[j][1]
                j += 1
            if px is not None:
                row[d] = px
        out[sym] = row
    return out


def _commission(n: float, price: float) -> float:
    return -min(max(1.0, 0.005 * abs(n)), 0.01 * abs(n) * price)


def _replay(conn, closes: dict, days: list[str]) -> dict:
    """The IBKR account day by day. Writes trades, cash flows, daily interest, NAV and the last positions."""
    px = _price_on(closes, days)
    rng = np.random.default_rng(11)
    shares, cost, opened = defaultdict(int), defaultdict(float), {}
    cash, accrued, ext = 0.0, 0.0, 0
    trades, flows, interest, navs = [], [], [], []
    index, prev_nav = 1.0, None
    open_call = None
    window = (date.fromisoformat(days[-1]) - timedelta(days=365)).isoformat()

    def trade(d, sym, side, n, price, realized=0.0, opt=None):
        nonlocal cash, ext
        ext += 1
        mult = 100 if opt else 1
        com = -max(1.0, 0.65 * n) if opt else _commission(n, price)
        cash += (-1 if side == "BUY" else 1) * n * price * mult + com
        trades.append({"account_id": "ibkr", "external_id": f"demo-{ext}", "trade_date": d, "symbol": opt or sym,
                       "underlying": sym, "side": side, "quantity": n if side == "BUY" else -n, "price": price,
                       "currency": "USD", "fx_to_usd": 1.0, "commission": com, "realized_usd": realized,
                       "asset_class": "OPT" if opt else "STK",          # Flex files a fund as STK too
                       "source": "flex", "multiplier": mult, "notional_usd": n * price * mult})

    def flow(d, kind, amount, sym=None, text=""):
        nonlocal cash, ext
        ext += 1
        cash += amount
        flows.append({"account_id": "ibkr", "external_id": f"demo-cf-{ext}", "day": d, "kind": kind, "symbol": sym,
                      "amount": amount, "currency": "USD", "amount_usd": amount, "description": text,
                      "source": "flex"})

    for i, d in enumerate(days):
        month_start = i == 0 or d[:7] != days[i - 1][:7]
        dep = FIRST_DEPOSIT if i == 0 else MONTHLY if month_start else 0.0
        if month_start and accrued:
            flow(d, "interest", accrued, text="USD debit interest")
            accrued = 0.0
        if dep:
            flow(d, "transfer", dep, text="Deposit")
        value = lambda s: shares[s] * px[s].get(d, 0.0)          # noqa: E731
        equity = sum(value(s) for s in shares) + cash
        if dep:
            short = {s: TARGETS[s] * GROSS * equity - value(s) for s in TARGETS}
            picks = list(TARGETS) if i == 0 else sorted(short, key=short.get, reverse=True)[:2]
            for s in picks:
                n = int(short[s] // px[s][d])
                if n > 0:
                    trade(d, s, "BUY", n, px[s][d])
                    shares[s] += n
                    cost[s] += n * px[s][d]
                    opened.setdefault(s, d)
        if month_start and d[5:7] in ("03", "06", "09", "12") and i:
            for s in TARGETS:
                over = value(s) - 1.5 * TARGETS[s] * GROSS * equity
                n = int(over // px[s][d]) if over > 0 else 0
                if n > 0:
                    avg = cost[s] / shares[s]
                    trade(d, s, "SELL", n, px[s][d], realized=n * (px[s][d] - avg))
                    shares[s] -= n
                    cost[s] -= n * avg
        if open_call and i - open_call["i"] >= 15:
            p_now = px[open_call["sym"]][d]
            prem = max(0.05, open_call["prem"] * (1 + 5 * (p_now / open_call["px"] - 1)))
            prem = round(prem, 2)
            trade(d, open_call["sym"], "SELL", 1, prem, realized=(prem - open_call["prem"]) * 100, opt=open_call["code"])
            open_call = None
        elif not open_call and int(d[5:7]) % 2 == 1 and d[8:10] >= "15" and days[i - 1][8:10] < "15":
            sym = ("NVDA", "META", "AMZN")[int(rng.integers(3))]
            p0 = px[sym][d]
            strike = round(p0 * 1.1 / 5) * 5
            exp = date.fromisoformat(d) + timedelta(days=45)
            code = f"{sym:<6}{exp:%y%m%d}C{int(strike * 1000):08d}"
            prem = round(p0 * 0.03, 2)
            trade(d, sym, "BUY", 1, prem, opt=code)
            open_call = {"i": i, "sym": sym, "px": p0, "prem": prem, "code": code}
        if d[5:7] in ("02", "05", "08", "11") and d[8:10] >= "15" and (i == 0 or days[i - 1][8:10] < "15"):
            for s, n in list(shares.items()):
                if n and s in YIELD:
                    flow(d, "dividend", round(n * px[s][d] * YIELD[s] / 4, 2), sym=s, text=f"{s} cash dividend")
        loan = max(0.0, -cash)
        if loan:
            rate = LOAN_RATE.get(d[:4], 5.33)
            day_int = -loan * rate / 100 / 360
            accrued += day_int
            interest.append({"account_id": "ibkr", "day": d, "currency": "USD", "rate": rate, "principal": -loan,
                             "interest_usd": day_int, "source": "flex"})
        positions = sum(value(s) for s in shares)
        opt_val = 0.0
        if open_call:
            opt_val = 100 * max(0.05, open_call["prem"] * (1 + 5 * (px[open_call["sym"]][d] / open_call["px"] - 1)))
        nav = positions + opt_val + cash
        if prev_nav:
            index *= (nav - dep) / prev_nav
        prev_nav = nav
        navs.append({"day": d, "nav": nav, "index": index, "cash": cash, "positions": positions + opt_val})

    with store.tx(conn):
        store.bulk(conn, "system", "trades", trades, "demo trades")
        store.bulk(conn, "system", "cash_flows", flows, "demo cash flows")
        store.bulk(conn, "system", "interest_daily", interest, "demo interest")
        store.bulk(conn, "system", "nav_daily", [
            {"account_id": "ibkr", "day": n["day"], "nav_usd": round(n["nav"], 2),
             "twr_pct": round((n["index"] - 1) * 100, 4), "source": "demo"} for n in navs if n["day"] <= window], "demo NAV")
        last = days[-1]
        sync = store.insert(conn, "system", "syncs", {"account_id": "ibkr", "source": "flex", "started_at": store.now_iso(),
                                                      "statement_date": last, "status": "ok", "actor": "system"})
        store.bulk(conn, "system", "account_values", [
            {"account_id": "ibkr", "sync_id": sync, "as_of": n["day"], "equity_usd": round(n["nav"], 2),
             "cash_usd": round(n["cash"], 2), "loan_usd": round(max(0.0, -n["cash"]), 2), "currency": "USD",
             "actor": "system"} for n in navs if n["day"] > window], "demo daily equity")
        rows = []
        for s, n in shares.items():
            if n <= 0:
                continue
            mark = px[s][last]
            rows.append({"sync_id": sync, "account_id": "ibkr", "symbol": s, "underlying": s,
                         "asset_class": "STK", "quantity": n, "mark": mark,
                         "multiplier": 1, "currency": "USD", "fx_to_usd": 1.0, "value_usd": n * mark,
                         "cost_usd": cost[s], "avg_cost": cost[s] / n, "unrealized_usd": n * mark - cost[s],
                         "open_date": opened[s]})
        if open_call:
            p = navs[-1]["positions"] - sum(r["value_usd"] for r in rows)
            rows.append({"sync_id": sync, "account_id": "ibkr", "symbol": open_call["code"], "underlying": open_call["sym"],
                         "asset_class": "OPT", "quantity": 1, "mark": p / 100, "multiplier": 100, "currency": "USD",
                         "fx_to_usd": 1.0, "value_usd": p, "cost_usd": open_call["prem"] * 100,
                         "avg_cost": open_call["prem"], "unrealized_usd": p - open_call["prem"] * 100,
                         "put_call": "C", "strike": float(open_call["code"][-8:]) / 1000,
                         "expiry": "20" + open_call["code"][6:12], "open_date": days[open_call["i"]]})
        store.bulk(conn, "system", "positions", rows, "demo positions")
    return {"trades": len(trades), "equity": round(navs[-1]["nav"]), "put_in": round(
        sum(f["amount"] for f in flows if f["kind"] == "transfer"))}


def _manual_and_pension(conn, closes: dict, days: list[str]) -> None:
    read_day = days[-43]                                 # a hand read about two months old
    px = _price_on(closes, days)
    lines = [{"symbol": s, "quantity": n, "price": px[s][read_day], "currency": "EUR" if s.endswith(".DE") else "USD",
              "avg_cost": round(px[s][days[0]] * 0.95, 2)} for s, n in MANUAL]
    actions.manual_snapshot(conn, OWNER, "second", lines, read_day, cash=850.0, note="Read from the broker's site")
    store.bulk(conn, "system", "prices", [{"symbol": s, "day": days[-1], "close": px[s][days[-1]],
                                           "currency": "EUR" if s.endswith(".DE") else "USD", "source": "demo"}
                                          for s, _ in MANUAL], "demo closes", replace=True)
    from . import fx
    as_of = days[-80]
    actions.set_balance(conn, OWNER, "pension", 48_000, fx.usd_per(conn, "EUR", as_of), as_of=as_of,
                        note="Yearly statement")


def _journal(conn, closes: dict, last: str) -> None:
    today = date.today()
    ago = lambda n: (today - timedelta(days=n)).isoformat()      # noqa: E731
    px = {s: series[-1][1] for s, series in closes.items()}
    theses = [
        ("MSFT", "Cloud and office software with pricing power; Azure grows with AI workloads.",
         "Capex for AI may outrun revenue; antitrust in the EU.", 5, 0.30, 0.35, 420),
        ("NVDA", "Leads AI accelerators; software stack keeps customers.",
         "Customers design their own chips; export limits; a capex pause.", 4, 0.12, 0.18, 200),
        ("AMZN", "Retail margins rise with ads and logistics; AWS stays the largest cloud.",
         "Retail slows in a recession; AWS loses share.", 4, 0.12, 0.18, 150),
        ("COST", "Membership model with high renewal rates; steady growth.",
         "Price paid is high against earnings.", 3, 0.08, 0.12, 500),
        ("GOOGL", "Search cash flow pays for cloud and AI; low price against earnings.",
         "AI answers cut search ads; remedies from the US search case.", 4, 0.10, 0.15, 60),
    ]
    for sym, why, risks, conv, tw, mw, days_old in theses:
        actions.set_thesis(conn, OWNER, sym, why, risks, conv, tw, mw, "5 years", written_at=ago(days_old) + "T09:00:00")
    for sym, text in [("NVDA", "Two quarters in a row of data-centre revenue down from the quarter before"),
                      ("MSFT", "Azure growth under 20% for two quarters"),
                      ("COST", "Membership renewal rate under 88%")]:
        actions.add_trigger(conn, OWNER, sym, text)
    tid = store.one(conn, "SELECT id FROM sell_triggers WHERE symbol = 'MSFT'")["id"]
    actions.flag_trigger(conn, AGENT, tid, "Azure grew 19% in the last quarter (company report). One more quarter decides.")
    first = {r["underlying"]: r for r in store.rows(conn, "SELECT underlying, MIN(trade_date) trade_date, price, quantity "
                                                          "FROM trades WHERE asset_class != 'OPT' AND side = 'BUY' "
                                                          "GROUP BY underlying")}
    for sym, why in [("MSFT", "Core holding: software and cloud."), ("NVDA", "AI build-out, sized small for its swings."),
                     ("COST", "A steady name to balance the tech weight.")]:
        t = first.get(sym)
        if t:
            actions.add_decision(conn, OWNER, sym, "buy", why, decided_on=t["trade_date"], quantity=t["quantity"],
                                 price=t["price"], currency="USD", account_id="ibkr", source="manual")
    actions.add_decision(conn, OWNER, "TSLA", "pass", "Price paid too high against earnings for the growth left.",
                         decided_on=ago(200), review_after=ago(-160))
    for sym, fy in [("MSFT", today.year - 1), ("AAPL", today.year - 1), ("COST", today.year - 1)]:
        actions.mark_review(conn, OWNER, sym, fy, "10k", "Read the annual report; thesis holds.", done_on=ago(90))
    actions.add_note(conn, AGENT, "NVDA", "Data-centre revenue grew again last quarter; gross margin held near 75%.",
                     kind="assessment", source_url="https://investor.nvidia.com/")
    actions.add_note(conn, OWNER, None, "Keep leverage under 1.4x until the loan rate falls under 5%.")
    actions.add_note(conn, AGENT, "AMZN", "Earnings in two weeks; consensus expects AWS growth near 18%.", kind="alert")
    actions.propose_thesis(conn, AGENT, "AAPL", "Services now give most of the gross profit; the thesis should say so.",
                           why_own="Services and the installed base give steady cash flow.",
                           risks="Hardware cycles; App Store rules in the EU and US.", conviction=3)
    for sym, why, revisit, target in [("ASML", "Sole maker of EUV machines.", "Orders recover", None),
                                      ("TSLA", "Energy storage grows fast.", "Price paid falls under 60x earnings", None),
                                      ("UNH", "Fell hard; check whether the margin fall is temporary.", "Two quarters of stable margins", None)]:
        actions.watch(conn, OWNER, sym, why, revisit_if=revisit, target_price=target)
    if px.get("MSFT"):
        actions.save_valuation(conn, OWNER, "MSFT", 9.5, 0.12, 0.08, 0.09, 25, price=px["MSFT"],
                               note="Free cash flow after the AI capex step-up.")
    actions.import_groups(conn, OWNER, {"Big Tech": ["MSFT", "AAPL", "GOOGL", "AMZN", "META"], "Chips": ["NVDA"],
                                         "Payments and banks": ["V", "JPM"], "Shops and drinks": ["COST", "KO"],
                                         "Funds": ["QQQ", "VOO"], "Software": ["SAP.DE"]})
    actions.set_plan(conn, OWNER, {"core": "MSFT", "order": [
        {"symbols": ["NVDA"], "label": "NVDA", "why": "The largest swings; sold first."},
        {"symbols": ["META", "AMZN"], "label": "META and AMZN", "why": "Ad and retail cycles."},
        {"symbols": ["QQQ"], "label": "QQQ", "why": "Overlaps the core holding."}], "what_if_deposit": 1000})
