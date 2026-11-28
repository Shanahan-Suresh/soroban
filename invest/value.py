"""Value-investing view of one name: yearly figures from SEC EDGAR, ratios against the last price,
and the owner-earnings DCF behind the intrinsic value tool.

Price ratios need the statements and the price in the same currency, so they are left out for a
filer that reports in another currency (TSM reports in TWD) or a name EDGAR does not cover.
"""

from __future__ import annotations

from . import store

KEYS = ("revenue", "net_income", "eps_diluted", "operating_income", "operating_cash_flow", "capex",
        "equity", "shares_diluted", "cash", "long_term_debt")
DEFAULTS = {"discount": 0.10, "terminal_multiple": 15.0, "growth1": 0.08, "growth2": 0.04}
STAGE_YEARS = 5  # years 1-5 grow at growth1, years 6-10 at growth2, then a terminal multiple


def _div(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def _cagr(first, last, years):
    if first is None or last is None or first <= 0 or last <= 0 or years < 1:
        return None
    return (last / first) ** (1 / years) - 1


def yearly(conn, symbol: str) -> tuple[list[dict], str | None]:
    """One row per fiscal year, oldest first, with the derived margins and returns."""
    rows = store.rows(conn, "SELECT key, period, value, unit FROM metrics WHERE symbol = ? AND source = 'SEC EDGAR' "
                            "ORDER BY period", (symbol.upper(),))
    by: dict[int, dict] = {}
    currency = None
    for r in rows:
        if r["key"] not in KEYS or not r["period"].startswith("FY"):
            continue
        fy = int(r["period"][2:])
        by.setdefault(fy, {"fy": fy})[r["key"]] = r["value"]
        if r["key"] == "revenue":
            currency = r["unit"]
    years = [by[k] for k in sorted(by)]
    for y in years:
        ocf, capex = y.get("operating_cash_flow"), y.get("capex")
        y["fcf"] = ocf - (capex or 0) if ocf is not None else None
        y["fcf_per_share"] = _div(y["fcf"], y.get("shares_diluted"))
        y["operating_margin"] = _div(y.get("operating_income"), y.get("revenue"))
        y["net_margin"] = _div(y.get("net_income"), y.get("revenue"))
        y["fcf_margin"] = _div(y["fcf"], y.get("revenue"))
        y["roe"] = _div(y.get("net_income"), y.get("equity"))
    return [y for y in years if y.get("revenue") or y.get("net_income")], currency


def figures(conn, symbol: str, price: dict | None) -> dict:
    """Ratios on the newest fiscal year and growth across the years held."""
    years, currency = yearly(conn, symbol)
    out = {"years": years, "currency": currency, "price": price}
    if not years:
        return out
    last, first = years[-1], years[0]
    span = last["fy"] - first["fy"]

    def first_with(key):
        return next((y for y in years if y.get(key) is not None), None)

    def growth(key):
        f = first_with(key)
        return _cagr(f.get(key), last.get(key), last["fy"] - f["fy"]) if f else None

    recent = [y["fcf_per_share"] for y in years[-3:] if y.get("fcf_per_share") is not None]
    shares_first = first_with("shares_diluted")
    out.update({
        "fy": last["fy"],
        "revenue_cagr": growth("revenue"),
        "eps_cagr": growth("eps_diluted"),
        "fcf_cagr": growth("fcf"),
        "share_change": (_cagr(shares_first["shares_diluted"], last.get("shares_diluted"),
                               last["fy"] - shares_first["fy"]) if shares_first else None),
        "avg_roe": _avg([y["roe"] for y in years if y.get("roe") is not None]),
        "fcf_per_share_avg3": _avg(recent),
        "net_cash": (last.get("cash") or 0) - (last.get("long_term_debt") or 0) if last.get("cash") is not None else None,
        "years_span": span,
    })
    p = price["price"] if price and (price.get("currency") or "USD") == "USD" and currency == "USD" else None
    out["price_comparable"] = bool(p)  # statements and price in one currency, so price ratios and a MoS mean something
    if p:
        shares = last.get("shares_diluted")
        cap = p * shares if shares else None
        out.update({
            "market_cap": cap,
            "pe": _div(p, last.get("eps_diluted")) if (last.get("eps_diluted") or 0) > 0 else None,
            "earnings_yield": _div(last.get("eps_diluted"), p),
            "p_fcf": _div(p, last.get("fcf_per_share")) if (last.get("fcf_per_share") or 0) > 0 else None,
            "fcf_yield": _div(last.get("fcf_per_share"), p),
            "pb": _div(cap, last.get("equity")) if (last.get("equity") or 0) > 0 else None,
            "net_cash_per_share": _div(out["net_cash"], shares),
        })
    return out


def _avg(xs):
    return sum(xs) / len(xs) if xs else None


def dcf(fcf_per_share: float, growth1: float, growth2: float, discount: float, terminal_multiple: float) -> float:
    """Present value of 10 years of owner earnings per share plus a terminal multiple on year 10."""
    value, f = 0.0, fcf_per_share
    for year in range(1, 2 * STAGE_YEARS + 1):
        f *= 1 + (growth1 if year <= STAGE_YEARS else growth2)
        value += f / (1 + discount) ** year
    return value + f * terminal_multiple / (1 + discount) ** (2 * STAGE_YEARS)


def implied_growth(price: float, fcf_per_share: float, discount: float, terminal_multiple: float) -> float | None:
    """The one 10-year growth rate at which the DCF equals today's price: what the market assumes."""
    if not price or fcf_per_share <= 0:
        return None
    lo, hi = -0.5, 1.0
    if dcf(fcf_per_share, hi, hi, discount, terminal_multiple) < price:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if dcf(fcf_per_share, mid, mid, discount, terminal_multiple) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def calc(fcf_per_share: float, growth1: float, growth2: float, discount: float, terminal_multiple: float,
         price: float | None) -> dict:
    intrinsic = dcf(fcf_per_share, growth1, growth2, discount, terminal_multiple)
    return {"intrinsic": intrinsic,
            "margin_of_safety": 1 - price / intrinsic if price and intrinsic > 0 else None,
            "implied_growth": implied_growth(price, fcf_per_share, discount, terminal_multiple) if price else None}


def suggested_inputs(fig: dict) -> dict:
    """Starting inputs: the 3-year average FCF per share (smooths a capex year), revenue growth capped at
    12% for years 1-5 and half of it for years 6-10, the rest from DEFAULTS. Revenue growth, not FCF growth:
    a heavy capex cycle can drag FCF growth to near zero while the business still compounds."""
    g = fig.get("revenue_cagr")
    if g is None:
        g = fig.get("fcf_cagr")
    g1 = min(max(g, 0.0), 0.12) if g is not None else DEFAULTS["growth1"]
    return {"fcf_per_share": fig.get("fcf_per_share_avg3"), "growth1": round(g1, 3), "growth2": round(g1 / 2, 3),
            "discount": DEFAULTS["discount"], "terminal_multiple": DEFAULTS["terminal_multiple"]}


def current_valuation(conn, symbol: str) -> dict | None:
    return store.one(conn, "SELECT * FROM valuations WHERE symbol = ? ORDER BY id DESC LIMIT 1", (symbol.upper(),))


def summary(conn, symbol: str, price: dict | None) -> dict:
    """The few numbers a table row shows: P/E, FCF yield, and the margin of safety to the saved value."""
    fig = figures(conn, symbol, price)
    val = current_valuation(conn, symbol)
    p = price["price"] if price else None
    mos = 1 - p / val["intrinsic"] if val and p and val["intrinsic"] > 0 and \
        (price.get("currency") or "USD") == (val.get("currency") or "USD") else None
    return {"pe": fig.get("pe"), "fcf_yield": fig.get("fcf_yield"), "intrinsic": val["intrinsic"] if val else None,
            "margin_of_safety": mos}
