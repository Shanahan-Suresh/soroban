"""Market data that IBKR does not give: closes for manual-account and watchlist names, and FX."""

from __future__ import annotations

from datetime import date, timedelta

import requests

from . import fx, store

FX_BASE = "https://api.frankfurter.dev/v1/"
FX_URL = FX_BASE + "latest"
FX_WINDOW_DAYS = 90   # one time-series request covers this many days


def refresh_fx(conn, actor: str = "system", extra: list[str] | None = None) -> dict:
    """The latest ECB rate of every currency in use (`fx.currencies_in_use`, plus `extra`), as units per US
    dollar. A currency the ECB does not publish is listed under `missing`; its lines keep the broker's rate."""
    want = sorted(set(fx.currencies_in_use(conn)) | {c.upper() for c in extra or [] if c and c.upper() != "USD"})
    if not want:
        return {"day": None, "rates": {}, "missing": []}
    resp = requests.get(FX_URL, params={"base": "USD"}, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    day, rates = data["date"], data["rates"]
    rows = [{"day": day, "pair": "USD" + c, "rate": rates[c], "source": "ECB via frankfurter.dev"}
            for c in want if c in rates]
    store.bulk(conn, actor, "fx_rates", rows, summary=f"FX {day}", replace=True)
    out = {"day": day, "rates": {r["pair"][3:]: round(r["rate"], 4) for r in rows},
           "missing": [c for c in want if c not in rates]}
    if fx.base(conn) in rates:
        out["history"] = refresh_fx_history(conn, actor, fx.base(conn))
    return out


def set_base(conn, actor: str, ccy: str) -> dict:
    """Make `ccy` the base currency: fetch its rate when none is stored, save the setting, then fetch its
    daily history. An empty `ccy` goes back to USD."""
    from . import actions
    ccy = (ccy or "").strip().upper()
    if ccy and ccy != "USD" and fx.rate(conn, ccy) is None:
        refresh_fx(conn, actor, extra=[ccy])
    actions.set_setting(conn, actor, "base_currency", "" if ccy == "USD" else ccy)
    hist = refresh_fx_history(conn, actor, ccy) if ccy and ccy != "USD" else {"rows": 0}
    return {"base": fx.base(conn), "history": hist}


def refresh_fx_history(conn, actor: str, ccy: str, first: str | None = None) -> dict:
    """Daily ECB rates of `ccy` from `first` (default: the first day a stored figure needs,
    `fx.history_start`) to today, so a series converts at each day's own rate. Only the days not stored yet
    are fetched."""
    ccy = ccy.upper()
    first = min(d for d in (first, fx.history_start(conn)) if d) if (first or fx.history_start(conn)) else None
    if ccy == "USD" or not first:
        return {"rows": 0}
    have = store.one(conn, "SELECT MIN(day) lo, MAX(day) hi FROM fx_rates WHERE pair = ?", ("USD" + ccy,))
    today = date.today()
    spans = []
    if not have["lo"] or have["lo"] > first:
        hi = date.fromisoformat(have["lo"]) - timedelta(days=1) if have["lo"] else today
        spans.append((date.fromisoformat(first), hi))
    if have["hi"] and have["hi"] < today.isoformat():
        spans.append((date.fromisoformat(have["hi"]) + timedelta(days=1), today))
    rows = []
    for lo, hi in spans:
        while lo <= hi:
            end = min(hi, lo + timedelta(days=FX_WINDOW_DAYS - 1))
            resp = requests.get(f"{FX_BASE}{lo.isoformat()}..{end.isoformat()}",
                                params={"base": "USD", "symbols": ccy}, timeout=20)
            resp.raise_for_status()
            rows += [{"day": d, "pair": "USD" + ccy, "rate": r[ccy], "source": "ECB via frankfurter.dev"}
                     for d, r in resp.json().get("rates", {}).items() if ccy in r]
            lo = end + timedelta(days=1)
    if rows:
        store.bulk(conn, actor, "fx_rates", rows, summary=f"FX history {ccy}", replace=True)
    return {"rows": len(rows)}


def price_symbols(conn) -> dict[str, str]:
    """Our symbol -> Yahoo symbol, for every name not priced by an IBKR sync."""
    names = {r["symbol"] for r in store.rows(conn, """
        SELECT p.symbol FROM positions p JOIN syncs s ON s.id = p.sync_id JOIN accounts a ON a.id = p.account_id
        WHERE a.sync_mode = 'manual' AND s.id IN (SELECT MAX(id) FROM syncs WHERE status='ok' GROUP BY account_id)""")}
    names |= {r["symbol"] for r in store.rows(conn, "SELECT symbol FROM watchlist WHERE status = 'watching'")}
    names |= {r["symbol"] for r in store.rows(conn, "SELECT DISTINCT symbol FROM decisions")}
    yahoo = {r["symbol"]: r["yahoo"] for r in store.rows(conn, "SELECT symbol, yahoo FROM instruments")}
    out = {}
    for s in sorted(names):
        y = yahoo.get(s) or s
        if " " in y or not y:
            continue
        out[s] = y.replace("BRK.B", "BRK-B")
    return out


def refresh_prices(conn, actor: str = "system", symbols: dict[str, str] | None = None) -> dict:
    import yfinance as yf  # imported here: slow, and only this command needs it

    symbols = symbols or price_symbols(conn)
    if not symbols:
        return {"updated": 0, "missing": []}
    start = (date.today() - timedelta(days=10)).isoformat()
    data = yf.download(list(symbols.values()), start=start, progress=False, auto_adjust=False,
                       group_by="ticker", threads=True)
    ccys = {r["symbol"]: r["currency"] for r in store.rows(conn, "SELECT symbol, currency FROM instruments")}
    rows, missing = [], []
    for ours, theirs in symbols.items():
        try:
            series = data[theirs]["Close"].dropna() if len(symbols) > 1 else data["Close"].dropna()
            if hasattr(series, "columns"):
                series = series.iloc[:, 0]
        except KeyError:
            missing.append(ours)
            continue
        if series.empty:
            missing.append(ours)
            continue
        ccy = ccys.get(ours) or "USD"  # the instrument's own currency, set when its line was typed in
        for ts, close in series.items():
            rows.append({"symbol": ours, "day": ts.date().isoformat(), "close": float(close), "currency": ccy,
                         "source": "Yahoo Finance"})
    store.bulk(conn, actor, "prices", rows, summary=f"closes for {len(symbols) - len(missing)} names", replace=True)
    return {"updated": len(symbols) - len(missing), "missing": missing}


BENCHMARKS = ("QQQ", "SPY")   # the Performance page compares the account with these


def history_symbols(conn) -> dict[str, str]:
    """Our symbol -> Yahoo symbol for every held stock and fund in a tradeable account, plus the benchmarks."""
    from . import portfolio

    yahoo = {r["symbol"]: r["yahoo"] for r in store.rows(conn, "SELECT symbol, yahoo FROM instruments")}
    out = {}
    for p in portfolio.current_positions(conn):
        if p["asset_class"] == "OPT":
            continue
        s = p["underlying"]
        y = (yahoo.get(s) or s).replace("BRK.B", "BRK-B")
        if y and " " not in y:
            out[s] = y
    out.update({b: b for b in BENCHMARKS})
    return dict(sorted(out.items()))


def refresh_history(conn, actor: str = "system", symbols: dict[str, str] | None = None, full: bool = False) -> dict:
    """Daily split-adjusted closes since listing for held names. A name with history already stored gets
    its last 30 days only, unless `full` (a weekly refetch, which also picks up a new split)."""
    import yfinance as yf

    symbols = symbols or history_symbols(conn)
    have = {r["symbol"]: r["last"] for r in store.rows(conn, "SELECT symbol, MAX(day) last FROM price_history GROUP BY symbol")}
    groups: dict[str, dict[str, str]] = {}
    for ours, theirs in symbols.items():
        start = "1990-01-01" if full or ours not in have else (date.fromisoformat(have[ours]) - timedelta(days=30)).isoformat()
        groups.setdefault(start, {})[ours] = theirs
    written, missing = 0, []
    for start, group in groups.items():
        data = yf.download(list(group.values()), start=start, progress=False, auto_adjust=False,
                           group_by="ticker", threads=True)
        rows, got = [], []
        for ours, theirs in group.items():
            try:
                cols = data.columns
                nested = getattr(cols, "nlevels", 1) > 1 and theirs in cols.get_level_values(0)
                series = (data[theirs]["Close"] if nested else data["Close"]).dropna()
                if hasattr(series, "columns"):
                    series = series.iloc[:, 0]
            except KeyError:
                missing.append(ours)
                continue
            if series.empty:
                missing.append(ours)
                continue
            got.append(ours)
            rows += [{"symbol": ours, "day": ts.date().isoformat(), "close": float(c), "source": "Yahoo Finance"}
                     for ts, c in series.items()]
        with store.tx(conn):
            if full:  # a split restates every past close, so the old series goes
                conn.executemany("DELETE FROM price_history WHERE symbol = ?", [(s,) for s in got])
            written += store.bulk(conn, actor, "price_history", rows, summary=f"price history from {start}",
                                  replace=True)
    return {"rows": written, "names": len(symbols) - len(missing), "missing": missing}


def event_symbols(conn) -> dict[str, str]:
    """Our symbol -> Yahoo symbol, for held stocks and watched names (ETFs have no earnings)."""
    from . import portfolio

    names = {h["symbol"] for h in portfolio.holdings(conn) if h.get("type") == "stock"}
    names |= {r["symbol"] for r in store.rows(conn, "SELECT symbol FROM watchlist WHERE status = 'watching'")}
    yahoo = {r["symbol"]: r["yahoo"] for r in store.rows(conn, "SELECT symbol, yahoo FROM instruments")}
    return {s: (yahoo.get(s) or s).replace("BRK.B", "BRK-B") for s in sorted(names) if " " not in s}


def refresh_events(conn, actor: str = "system", symbols: dict[str, str] | None = None) -> dict:
    """Next earnings and ex-dividend dates from Yahoo's calendar. Future rows for a name are replaced."""
    import yfinance as yf

    symbols = symbols or event_symbols(conn)
    today = date.today()
    rows, missing = [], []
    for ours, theirs in symbols.items():
        try:
            cal = yf.Ticker(theirs).calendar or {}
        except Exception:
            missing.append(ours)
            continue
        found = False
        for d in (cal.get("Earnings Date") or [])[:1]:
            if isinstance(d, date) and d >= today:
                lo, hi = cal.get("Earnings Low"), cal.get("Earnings High")
                detail = f"EPS estimate {cal['Earnings Average']:.2f}" if cal.get("Earnings Average") else None
                if detail and lo is not None and hi is not None:
                    detail += f" ({lo:.2f} to {hi:.2f})"
                rows.append({"symbol": ours, "day": d.isoformat(), "kind": "earnings", "detail": detail,
                             "source": "Yahoo Finance"})
                found = True
        ex = cal.get("Ex-Dividend Date")
        if isinstance(ex, date) and ex >= today:
            rows.append({"symbol": ours, "day": ex.isoformat(), "kind": "ex_dividend", "detail": None,
                         "source": "Yahoo Finance"})
            found = True
        if not found:
            missing.append(ours)
    with store.tx(conn):
        conn.executemany("DELETE FROM events WHERE symbol = ? AND day >= ?", [(s, today.isoformat()) for s in symbols])
        store.bulk(conn, actor, "events", rows, summary=f"calendar for {len(symbols)} names", replace=True)
    return {"events": len(rows), "names": len(symbols), "without_dates": missing}


def refresh_etf_holdings(conn, actor: str = "system") -> dict:
    """Top-10 constituents of each held ETF from Yahoo, for look-through exposure. Only the top ten:
    the long tail of a broad fund is too thin to change a concentration check."""
    import yfinance as yf

    from . import actions, portfolio

    etfs = [h["symbol"] for h in portfolio.holdings(conn) if h.get("type") == "etf"]
    yahoo = {r["symbol"]: r["yahoo"] for r in store.rows(conn, "SELECT symbol, yahoo FROM instruments")}
    loaded, missing = {}, []
    for etf in etfs:
        try:
            top = yf.Ticker(yahoo.get(etf) or etf).funds_data.top_holdings
        except Exception:
            top = None
        if top is None or top.empty:
            missing.append(etf)
            continue
        weights = {str(sym).split(".")[0] if str(sym).endswith(".US") else str(sym): float(w)
                   for sym, w in top["Holding Percent"].items() if w and w > 0}
        loaded[etf] = actions.load_etf(conn, actor, etf, weights, date.today().isoformat(), "Yahoo Finance top 10")
    return {"loaded": loaded, "missing": missing}


LISTING_SUFFIX = {"CAD": [".TO", ".V"], "GBP": [".L"], "HKD": [".HK"], "AUD": [".AX"], "EUR": [".DE", ".PA", ".AS"]}
YAHOO_SECTOR = {"Technology": "Information Technology", "Consumer Cyclical": "Consumer Discretionary",
                "Consumer Defensive": "Consumer Staples", "Healthcare": "Health Care",
                "Financial Services": "Financials", "Basic Materials": "Materials"}


def fill_sectors(conn, actor: str = "system") -> dict:
    """Sector and name from Yahoo for every traded stock without a sector (one request per name). Funds get
    'Fund'. Sectors use GICS names, as the seed tags do; an existing sector is never replaced."""
    import yfinance as yf

    known = {r["symbol"]: r for r in store.rows(conn, "SELECT symbol, sector, yahoo FROM instruments")}
    traded = [r["u"] for r in store.rows(conn, "SELECT DISTINCT underlying u FROM trades "
                                               "WHERE asset_class IN ('STK', 'OPT') ORDER BY 1")]
    todo = [s for s in traded if not (known.get(s) or {}).get("sector")]
    filled, missing = [], []
    for sym in todo:
        base = ((known.get(sym) or {}).get("yahoo") or sym).replace("BRK.B", "BRK-B")
        ccy = (store.one(conn, "SELECT currency FROM trades WHERE underlying = ? LIMIT 1", (sym,)) or {}).get("currency")
        info = {}
        for theirs in [base] + [base + s for s in LISTING_SUFFIX.get(ccy, [])]:
            try:
                info = yf.Ticker(theirs).get_info() or {}
            except Exception:  # noqa: BLE001 - delisted names and network errors leave the name untagged
                info = {}
            if info.get("quoteType"):
                break
        kind = info.get("quoteType")
        sector = "Fund" if kind == "ETF" else YAHOO_SECTOR.get(info.get("sector"), info.get("sector"))
        if not sector:
            missing.append(sym)
            continue
        vals = {"sector": sector, "name": info.get("shortName") or info.get("longName")}
        if sym in known:
            store.update(conn, actor, "instruments", {"symbol": sym}, {k: v for k, v in vals.items() if v},
                         summary="sector from Yahoo")
        else:
            store.insert(conn, actor, "instruments", {"symbol": sym, "type": "etf" if kind == "ETF" else "stock",
                                                      **{k: v for k, v in vals.items() if v}})
        filled.append(sym)
    return {"traded": len(traded), "filled": len(filled), "without_sector": missing}
