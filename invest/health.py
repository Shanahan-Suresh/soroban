"""Health checks and the review queue: every open item the owner or an agent should look at.

Each item is a dict: severity ('high', 'medium', 'low'), kind, symbol (or None), title, detail.
The rules come from the `rules` table, so the owner tunes them on the page.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from . import fx, portfolio, store

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _months_between(a: date, b: date) -> float:
    return (b - a).days / 30.44


def _d(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:10]).date()
    except ValueError:
        return None


def current_thesis(conn, symbol: str) -> dict | None:
    return store.one(conn, "SELECT * FROM theses WHERE symbol = ? AND status = 'active' ORDER BY version DESC LIMIT 1",
                     (symbol,))


def review_year(conn, symbol: str, today: date) -> dict:
    """The fiscal year whose annual report should be read now, and whether it is overdue."""
    grace = store.get_rule(conn, "tenk_grace_days", 120)
    filing = store.one(conn, "SELECT * FROM filings WHERE symbol = ? AND form IN ('10-K','20-F','40-F') "
                             "ORDER BY period_end DESC LIMIT 1", (symbol,))
    if filing and filing["fiscal_year"]:
        fy = filing["fiscal_year"]
        due = (_d(filing["period_end"]) or date(fy, 12, 31)) + timedelta(days=grace)
        return {"fiscal_year": fy, "due": due.isoformat(), "overdue": today > due, "filing": filing}
    fy = today.year - 1
    due = date(fy, 12, 31) + timedelta(days=grace)
    if today <= due:
        fy -= 1
        due = date(fy, 12, 31) + timedelta(days=grace)
    return {"fiscal_year": fy, "due": due.isoformat(), "overdue": today > due, "filing": None}


def review_status(conn, holding: dict, today: date) -> dict:
    item = "holdings" if holding["type"] == "etf" else "10k"
    ry = review_year(conn, holding["symbol"], today)
    done = store.one(conn, "SELECT * FROM reviews WHERE symbol = ? AND fiscal_year = ? AND item = ?",
                     (holding["symbol"], ry["fiscal_year"], item))
    return {**ry, "item": item, "done": done}


def items(conn, snap: dict | None = None, today: date | None = None) -> list[dict]:
    today = today or date.today()
    snap = snap or portfolio.snapshot(conn)
    out: list[dict] = []

    def add(severity, kind, title, detail="", symbol=None, ref=None):
        out.append({"severity": severity, "kind": kind, "symbol": symbol, "title": title, "detail": detail,
                    "ref": ref})

    # A thesis max weight above the rule is the owner's own limit for that name: the name is checked
    # against it, and it is left out of the sector check, so a chosen core holding never reads as a breach.
    cap = store.get_rule(conn, "single_name_cap", 0.25)
    names = {a["id"]: a["name"] for a in store.rows(conn, "SELECT id, name FROM accounts")}
    m = fx.Money(conn)   # money in the titles and details, in the base currency
    chosen: dict[str, float] = {}
    for h in snap["holdings"]:
        if h["type"] == "etf":
            continue
        th = current_thesis(conn, h["symbol"])
        own = th["max_weight"] if th and th["max_weight"] and th["max_weight"] > cap else None
        if own is not None:
            chosen[h["symbol"]] = own
        limit = own or cap
        w = h["exposure_weight"]
        if w > limit:
            extra = f" ({m(h['indirect_usd'])} through ETFs)" if h["indirect_usd"] >= 1 else ""
            label = "own max" if own else "cap"
            add("high" if w > limit * 1.5 else "medium", "concentration",
                f"{h['symbol']} is {w:.1%} of positions, {label} {limit:.0%}",
                f"{m(h['exposure_usd'])} across {', '.join(names.get(a, a) for a in h['accounts'])}{extra}", h["symbol"])

    sector_cap = store.get_rule(conn, "sector_cap", 0.6)
    for s in snap["by_sector"]:
        if s["key"] in ("Fund", "Untagged"):
            continue
        left_out = [h for h in snap["holdings"] if h["symbol"] in chosen and h["sector"] == s["key"]]
        w = s["weight"] - sum(h["weight"] for h in left_out)
        if w > sector_cap:
            note = f"Not counting {', '.join(h['symbol'] for h in left_out)}, held over the cap by choice." if left_out else ""
            add("medium", "sector", f"{s['key']} is {w:.1%} of positions, cap {sector_cap:.0%}", note)

    lev_cap = store.get_rule(conn, "leverage_cap", 1.6)
    for a in snap["accounts"]:
        if a["kind"] == "tradeable" and a.get("leverage") and a["leverage"] > lev_cap:
            add("high" if a["leverage"] > lev_cap * 1.25 else "medium", "leverage",
                f"{a['name']} leverage {a['leverage']:.2f}x, cap {lev_cap:.2f}x",
                f"Positions {m(a['positions_usd'])} on equity {m(a['equity_usd'])}; "
                f"margin loan {m(a['loan_usd'])}")

    from .risk import call_summary, maintenance_rate
    maint, maint_src = maintenance_rate(conn)
    cushion_min = store.get_rule(conn, "margin_cushion_min", 0.30)
    for a in snap["accounts"]:
        cushion = portfolio.margin_cushion(a, maint)
        if cushion is not None and cushion < cushion_min:
            add("high" if cushion < cushion_min / 2 or cushion < 0.2 else "medium", "margin",
                f"{a['name']} margin call after a {cushion:.0%} even fall, want at least {cushion_min:.0%}",
                f"At {maint_src} on {m(a['positions_usd'])} of positions and a "
                f"{m(a['loan_usd'])} loan. See the Stress test page.")

    c = call_summary(conn) if any(a.get("loan_usd") for a in snap["accounts"]) else None
    if c and c["called"]:
        worst = f"; its worst fall since listing was {-c['worst']:.0%}" if c.get("worst") else ""
        add("high" if c["call_fall"] < cushion_min / 2 or c["call_fall"] < 0.2 else "medium", "margin",
            f"IBKR margin call if {c['symbol']} falls {c['call_fall']:.0%} to {c['call_price']:,.2f}",
            f"That is {-c['call_from_high']:.0%} below its high of {c['high']:,.2f}{worst}. Getting through that "
            f"fall plus 5 points takes {m(c['deposit'])} put in or {m(c['sell_stock'])} of "
            f"{c['symbol']} sold now. See the Stress test page.")

    from .plan import summary as plan_summary
    pl = plan_summary(conn) if any(a.get("loan_usd") for a in snap["accounts"]) else None
    if pl and pl["sell_now"]:
        add("high", "margin", f"Plan: sell {pl['what']} now",
            f"{pl['symbol']} can fall only {pl['room']:.1%} before a margin call, less than its worst day "
            f"({pl['need']:.1%}). See the Plan page.")
    elif pl and pl["price"] and pl["now"] <= pl["price"] * 1.03:
        add("medium", "margin", f"Plan: sell {pl['what']} if {pl['symbol']} reaches {pl['price']:,.2f}",
            f"{pl['symbol']} is at {pl['now']:,.2f}, within 3% of the plan's next sale. See the Plan page.")

    for a in snap["accounts"]:
        as_of = _d(a.get("as_of"))
        if a["kind"] == "locked":
            limit = store.get_rule(conn, "locked_stale_months", 12)
            if as_of and _months_between(as_of, today) > limit:
                add("low", "stale", f"{a['name']} balance is from {as_of:%d %b %Y}", "Enter the current balance.")
        elif a["sync_mode"] == "manual":
            limit = store.get_rule(conn, "manual_stale_months", 12)
            if as_of and _months_between(as_of, today) > limit:
                add("low", "stale", f"{a['name']} shares were last read {as_of:%d %b %Y}", "Read the account again.")
        elif a["sync_mode"] == "flex":
            failed = store.one(conn, "SELECT * FROM syncs WHERE account_id = ? AND source != 'live' "
                                     "ORDER BY id DESC LIMIT 1", (a["id"],))
            if failed and failed["status"] == "failed":
                add("high", "sync", f"The last {a['name']} sync failed", failed["error"] or "")
            if as_of and (today - as_of).days > 4:
                add("medium", "sync", f"{a['name']} data is from {as_of:%d %b %Y}", "Run a sync.")

    max_age = store.get_rule(conn, "thesis_max_age_months", 12)
    for h in snap["holdings"]:
        if h["weight"] < 0.005:
            continue
        th = current_thesis(conn, h["symbol"])
        if th is None:
            add("medium" if h["weight"] >= 0.03 else "low", "thesis", f"{h['symbol']} has no written thesis",
                f"{h['weight']:.1%} of positions", h["symbol"])
        else:
            written = _d(th["written_at"])
            if written and _months_between(written, today) > max_age:
                add("low", "thesis", f"{h['symbol']} thesis is {_months_between(written, today):.0f} months old",
                    "Re-read it against the latest year.", h["symbol"])
        rs = review_status(conn, h, today)
        if rs["done"] is None and rs["overdue"] and h["weight"] >= 0.005:
            what = "annual report" if rs["item"] == "10k" else "holdings check"
            add("medium" if h["weight"] >= 0.05 else "low", "review",
                f"{h['symbol']} FY{rs['fiscal_year']} {what} not read", f"Due {rs['due']}", h["symbol"])

    from . import value
    from .views import _last_price

    positions = None
    for h in snap["holdings"]:
        if h["type"] == "etf" or not value.current_valuation(conn, h["symbol"]):
            continue
        positions = positions if positions is not None else portfolio.current_positions(conn)
        s = value.summary(conn, h["symbol"], _last_price(conn, h["symbol"], positions))
        if s["margin_of_safety"] is not None and s["margin_of_safety"] < 0:
            add("low", "valuation", f"{h['symbol']} trades {-s['margin_of_safety']:.0%} above your intrinsic value",
                f"Your saved value is {s['intrinsic']:,.2f} a share. Re-check the inputs on the ticker page.", h["symbol"])

    for t in store.rows(conn, "SELECT * FROM sell_triggers WHERE state IN ('flagged', 'hit')"):
        add("high", "trigger", f"{t['symbol']} sell trigger {t['state']}: {t['text']}",
            t["flag_note"] or "", t["symbol"], {"trigger_id": t["id"]})

    for n in store.rows(conn, "SELECT * FROM notes WHERE state = 'open' AND kind IN ('proposal', 'alert')"):
        add("medium" if n["kind"] == "alert" else "low", n["kind"],
            f"{n['symbol'] or 'Portfolio'}: {n['kind']} from {n['author']}", n["body"][:200], n["symbol"],
            {"note_id": n["id"]})

    window = store.get_rule(conn, "earnings_window_days", 14)
    held = {h["symbol"] for h in snap["holdings"]}
    for e in store.rows(conn, "SELECT * FROM events WHERE kind = 'earnings' AND day BETWEEN ? AND ? ORDER BY day",
                        (today.isoformat(), (today + timedelta(days=window)).isoformat())):
        if e["symbol"] in held:
            add("low", "earnings", f"{e['symbol']} reports earnings {_d(e['day']):%a %d %b}", e["detail"] or "",
                e["symbol"])

    for h in snap["holdings"]:
        for line in h["lines"]:
            if line["asset_class"] == "OPT" and line["expiry"]:
                days = (_d(line["expiry"]) - today).days
                if 0 <= days <= 7:
                    side = "short" if line["quantity"] < 0 else "long"
                    add("medium" if side == "short" else "low", "option",
                        f"{line['symbol']} ({side}) expires in {days} days", "", h["symbol"])

    out.sort(key=lambda i: (SEVERITY_ORDER[i["severity"]], i["kind"], i["symbol"] or ""))
    return out
