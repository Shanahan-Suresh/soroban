"""Exchange rates and the base (reporting) currency.

Every money column ending in `_usd` holds US dollars: the dollar is the internal pivot, whatever base
currency the owner reports in. `fx_rates` stores one shape of pair, 'USDxxx' = units of xxx per US dollar,
from ECB reference rates. A day without a rate takes the latest earlier rate (forward-fill); a day before
the first rate takes the first one.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import date

from . import store

DEFAULT_BASE = "USD"


def base(conn) -> str:
    """The currency the page, the CLI and the brief report in (setting `base_currency`)."""
    return (store.setting(conn, "base_currency") or DEFAULT_BASE).upper()


def _pair(ccy: str) -> str:
    return "USD" + ccy.upper()


def rate(conn, ccy: str, day: str | None = None) -> float | None:
    """Units of `ccy` per US dollar on `day` (today when None). None when no rate is stored."""
    ccy = (ccy or "USD").upper()
    if ccy == "USD":
        return 1.0
    day = day or date.today().isoformat()
    row = store.one(conn, "SELECT rate FROM fx_rates WHERE pair = ? AND day <= ? ORDER BY day DESC LIMIT 1",
                    (_pair(ccy), day))
    row = row or store.one(conn, "SELECT rate FROM fx_rates WHERE pair = ? ORDER BY day LIMIT 1", (_pair(ccy),))
    return row["rate"] if row else None


def usd_per(conn, ccy: str, day: str | None = None) -> float | None:
    """US dollars per one unit of `ccy`."""
    r = rate(conn, ccy, day)
    return 1 / r if r else None


def to_usd(conn, amount: float, ccy: str, day: str | None = None) -> float:
    """`amount` of `ccy` in US dollars. Raises ValueError when no rate for `ccy` is stored."""
    per = usd_per(conn, ccy, day)
    if per is None:
        raise ValueError(f"no exchange rate for {ccy}: run `invest fx` first")
    return amount * per


class Converter:
    """Rates for one request, loaded once: `factor(day)` turns US dollars into the base currency."""

    def __init__(self, conn, ccy: str | None = None):
        self.ccy = (ccy or base(conn)).upper()
        rows = [] if self.ccy == "USD" else store.rows(
            conn, "SELECT day, rate FROM fx_rates WHERE pair = ? ORDER BY day", (_pair(self.ccy),))
        self.days = [r["day"] for r in rows]
        self.rates = [r["rate"] for r in rows]
        if self.ccy != "USD" and not rows:
            raise ValueError(f"no exchange rate for {self.ccy}: run `invest fx` first")

    def factor(self, day: str | None = None) -> float:
        if self.ccy == "USD":
            return 1.0
        if day is None:
            return self.rates[-1]
        i = bisect_right(self.days, day[:10])
        return self.rates[max(i - 1, 0)]

    def spot(self) -> float:
        return self.factor(None)


class Money:
    """US-dollar amounts as text in the base currency, for messages: `m(1234.5)` gives '976 GBP'."""

    def __init__(self, conn):
        self.cv = Converter(conn)
        self.code = self.cv.ccy

    def value(self, usd: float, day: str | None = None) -> float:
        return usd * self.cv.factor(day)

    def __call__(self, usd: float, sign: bool = False, day: str | None = None) -> str:
        v = self.value(usd, day)
        return f"{v:+,.0f} {self.code}" if sign else f"{v:,.0f} {self.code}"

    def fig(self, usd: float, convert: bool = True) -> str:
        """A headline figure: '$1,909', '£1,456', or '1,456 SEK' for a currency without a short sign."""
        v = self.value(usd) if convert else usd
        sym = SIGNS.get(self.code)
        return f"{sym}{v:,.0f}" if sym else f"{v:,.0f} {self.code}"


SIGNS = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥", "INR": "₹", "KRW": "₩"}


def history_start(conn) -> str | None:
    """The first day any stored money figure needs a rate for."""
    days = [store.one(conn, f"SELECT MIN({col}) d FROM {table}")["d"]
            for table, col in (("nav_daily", "day"), ("cash_flows", "day"), ("account_values", "as_of"),
                               ("trades", "trade_date"))]
    days = [d for d in days if d]
    return min(days)[:10] if days else None


def currencies_in_use(conn) -> list[str]:
    """Every non-USD currency an account, holding, trade or cash flow uses, plus the base currency."""
    found = {base(conn)}
    for table in ("accounts", "positions", "instruments", "trades", "cash_flows"):
        found |= {r["c"] for r in store.rows(conn, f"SELECT DISTINCT currency c FROM {table} WHERE currency IS NOT NULL")}
    return sorted(c.upper() for c in found if c and c.upper() != "USD")
