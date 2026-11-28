"""A sell-off plan for a margin account, shown on the Plan page while one is saved.

The rule: the core holding must always be able to repeat its worst day since listing without a margin call.
The worst day is read from the daily closes, so a worse day moves every price below. When the room before a
call drops under that fall, the next holdings in the order are sold until the room is back. Once only the
core holding is left, it is trimmed by the same rule. Each sale pays the loan down by its value.

The plan is the owner's `plan` setting (`actions.set_plan`, `invest plan set --file plan.json`, or the Plan
page): `core`, `order` (steps of {symbols, label, why}, weakest first), `trim_rows`, `trim_step` and
`what_if_deposit` (the deposit the page tests against the next sale).
"""

from __future__ import annotations

import json

from . import fx, portfolio, risk, store


def config(conn) -> dict | None:
    raw = store.setting(conn, "plan")
    return json.loads(raw) if raw else None


def worst_day(conn, symbol: str) -> dict | None:
    """The largest one-day fall in the stock's daily closes since listing."""
    series = risk.closes(conn, symbol)
    if len(series) < 2:
        return None
    fall, day = max(((1 - b / a, d) for (_, a), (d, b) in zip(series, series[1:]) if a), key=lambda x: x[0])
    return {"fall": fall, "day": day, "since": series[0][0]}


def _at(names: list[dict], x: float) -> list[dict]:
    """Holdings after the core stock falls by x from today; each other holding moves by its beta."""
    return [{**n, "value": n["value"] * max(0.0, 1 - n["beta"] * x)} for n in names]


def room(cash: float, names: list[dict], x: float) -> float:
    """How far the core stock can fall from where it is (after a fall of x from today) before a call."""
    f = risk.call_fall(cash, _at(names, x))
    return 1.0 if f is None else f


def trigger(cash: float, names: list[dict], need: float, x0: float = 0.0) -> float:
    """The fall from today at which the room shrinks to `need`; x0 when it is already that small."""
    if room(cash, names, x0) <= need:
        return x0
    lo, hi = x0, 0.99
    if room(cash, names, hi) > need:
        return hi
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if room(cash, names, mid) > need else (lo, mid)
    return hi


def ladder(cash: float, names: list[dict], price: float, need: float, order: list[dict], core: str,
           trim_rows: int = 5, trim_step: float = 0.05) -> dict:
    """Walk the plan down from today: where each sale comes and what the account looks like after it.

    Sales happen at the trigger price, at the values the holdings have there. A step whose sale leaves the
    room short is joined by the next step at the same price."""
    held = {n["symbol"] for n in names}
    steps, x = [], 0.0
    for s in order:
        syms = [y for y in s["symbols"] if y in held]
        if not syms:
            steps.append({**s, "held": False})
            continue
        x = trigger(cash, names, need, x)
        excess = risk.state(cash, names_at := _at(names, x), 0)["cushion"]
        sold = sum(n["value"] for n in names_at if n["symbol"] in syms)
        cash += sold
        names = [n for n in names if n["symbol"] not in syms]
        r = room(cash, names, x)
        steps.append({**s, "held": True, "fall": x, "price": price * (1 - x), "excess_before": excess, "sold": sold, "loan_after": -cash,
                      "room_after": r, "call_after": price * (1 - x) * (1 - r)})
    trims = []
    g = next((n for n in names if n["symbol"] == core), None)
    if g and len(names) == 1:
        shares = g["value"] / price
        x = trigger(cash, names, need, x)
        for i in range(trim_rows):
            xi = min(0.95, x + i * trim_step) if i else x
            p = price * (1 - xi)
            sell = 0
            while sell < shares and room(cash + sell * p, [{**g, "value": (shares - sell) * price}], xi) < need:
                sell += 1
            cash += sell * p
            shares -= sell
            trims.append({"fall": xi, "price": p, "sell": sell, "hold": shares, "loan_after": -cash})
    return {"steps": steps, "trims": trims}


def report(conn) -> dict:
    """Everything the Plan page draws, worked out from today's holdings, prices and loan."""
    cfg = config(conn)
    held = sorted({p["underlying"] for p in portfolio.current_positions(conn)
                   if p["account_id"] == "ibkr" and p["asset_class"] == "STK"})
    if not cfg:
        return {"unset": True, "holdings": held}
    core = cfg["core"]
    m = risk.crash_map(conn, core)
    b = risk.book(conn)
    w = worst_day(conn, core)
    if not w:
        return {"error": f"No price history for {core}", "plan": cfg, "holdings": held}
    need = w["fall"]
    names = [{"symbol": n["symbol"], "value": n["value"], "rate": n["rate"], "beta": n["beta"]} for n in m["names"]]
    price, cash = m["price"], b["cash"]
    trims = {"trim_rows": cfg.get("trim_rows", 5), "trim_step": cfg.get("trim_step", 0.05)}
    extra = cfg.get("what_if_deposit", 1000) / fx.Converter(conn).spot()   # saved in the base currency
    st = risk.state(cash, names, 0)
    now_room = room(cash, names, 0)
    plan = ladder(cash, names, price, need, cfg["order"], core, **trims)
    nxt = next((s for s in plan["steps"] if s["held"]), None)
    first = nxt or (plan["trims"][0] if plan["trims"] else None)
    plus = ladder(cash + extra, names, price, need, cfg["order"], core, **trims)
    nxt_plus = next((s for s in plus["steps"] if s["held"]), None) or (plus["trims"][0] if plus["trims"] else None)
    return {
        "symbol": core, "price": price, "as_of": b["as_of"], "worst": w, "need": need, "plan": cfg, "holdings": held,
        "room": now_room, "call_price": price * (1 - now_room), "excess": st["cushion"], "equity": st["equity"],
        "loan": -cash, "leverage": st["positions"] / st["equity"] if st["equity"] else None,
        "sell_now": now_room < need, "next_price": first["price"] if first else None,
        "what_if_deposit": extra, "next_price_with_deposit": nxt_plus["price"] if nxt_plus else None,
        "excess_at_next": (risk.state(cash, names, nxt["fall"])["cushion"] if nxt else None),
        "steps": plan["steps"], "trims": plan["trims"],
        "betas": {n["symbol"]: n["beta"] for n in names},
    }


def summary(conn) -> dict | None:
    """The plan's one line for the open items and the brief."""
    try:
        r = report(conn)
    except Exception:  # noqa: BLE001 - no IBKR holdings or no history yet
        return None
    if r.get("error") or r.get("unset"):
        return None
    nxt = next((s for s in r["steps"] if s["held"]), None)
    what = nxt["label"] if nxt else f"{r['symbol']} shares"
    return {"sell_now": r["sell_now"], "what": what, "price": r["next_price"], "room": r["room"],
            "need": r["need"], "symbol": r["symbol"], "now": r["price"]}
