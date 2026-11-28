"""IBKR Flex Web Service: fetch and parse.

The fetch sends the query (SendRequest), then polls for the statement (GetStatement), and maps IBKR's
error codes to retry, wait or stop. Positions skip IBKR's summary rows. Trades parsing covers <Trade>
rows at EXECUTION level.

IBKR locks the token out ([1025] Too many failed attempts) after several fetches in a short time,
so callers fetch once and keep the XML.
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime

import requests

TIMEOUT = 20
BACKOFF = [3, 5, 8, 13, 21]
# Polls of GetStatement on one reference code: about 6 minutes in all. IBKR answers [1019] while it still
# builds the statement, which can take minutes on a busy or holiday day. A poll sends no new request, so it
# does not count toward the [1025] lockout.
POLL = [5, 5, 10, 10, 15, 15, 20, 20, 30, 30, 30, 30, 60, 60, 60]
SEND_URL = "https://www.interactivebrokers.com/Universal/servlet/FlexStatementService.SendRequest"
HEADERS = {"User-Agent": "Java"}
RETRYABLE = ("1001", "1005", "1006", "1007", "1008", "1009", "1018", "1019", "1020", "1021")
AUTH = ("1003", "1012", "1015")


class FlexError(Exception):
    pass


class FlexAuthError(FlexError):
    """The token is expired or invalid: make a new one in the IBKR portal (Flex Web Service settings)."""


class _Retryable(FlexError):
    pass


def _raise_for_error(root: ET.Element) -> None:
    code = root.findtext("ErrorCode", "")
    msg = root.findtext("ErrorMessage", "Unknown error")
    if code in AUTH:
        raise FlexAuthError(f"[{code}] {msg}")
    if code in RETRYABLE:
        raise _Retryable(f"[{code}] {msg}")
    raise FlexError(f"[{code}] {msg}")


def fetch_xml(token: str, query_id: str, sleep=time.sleep, get=requests.get) -> str:
    """SendRequest with BACKOFF retries, then poll GetStatement with its own POLL budget."""

    def waiter(delays: list[int], step: str):
        attempt = 0

        def wait_or_raise(exc: Exception) -> None:
            nonlocal attempt
            if attempt >= len(delays):
                raise FlexError(f"Gave up after {sum(delays)}s of {step} retries; last error: {exc}") from exc
            sleep(delays[attempt])
            attempt += 1
        return wait_or_raise

    wait_or_raise = waiter(BACKOFF, "SendRequest")
    while True:  # step 1: SendRequest
        try:
            resp = get(SEND_URL, params={"t": token, "q": query_id, "v": "3"}, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            if root.findtext("Status", "") == "Success":
                ref, url = root.findtext("ReferenceCode", ""), root.findtext("Url", "")
                break
            _raise_for_error(root)
        except (requests.ConnectionError, requests.Timeout, _Retryable) as exc:
            wait_or_raise(exc)
        except ET.ParseError as exc:
            raise FlexError(f"Malformed SendRequest response: {exc}") from exc

    wait_or_raise = waiter(POLL, "GetStatement")
    while True:  # step 2: poll GetStatement with the same reference code
        try:
            resp = get(url, params={"t": token, "q": ref, "v": "3"}, headers=HEADERS, timeout=TIMEOUT)
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
            if root.tag == "FlexQueryResponse":
                return resp.text
            _raise_for_error(root)
        except (requests.ConnectionError, requests.Timeout, _Retryable) as exc:
            wait_or_raise(exc)
        except ET.ParseError as exc:
            raise FlexError(f"Malformed GetStatement response: {exc}") from exc


def _f(value: str | None, default: float = 0.0) -> float:
    try:
        return float(value) if value not in (None, "") else default
    except ValueError:
        return default


def _day(value: str | None) -> str | None:
    """Flex dates come as YYYYMMDD or YYYYMMDD;HHMMSS."""
    if not value:
        return None
    raw = value.split(";")[0].replace("-", "")
    try:
        return datetime.strptime(raw[:8], "%Y%m%d").date().isoformat()
    except ValueError:
        return None


@dataclass
class Position:
    symbol: str
    underlying: str
    asset_class: str
    quantity: float
    mark: float
    multiplier: float
    currency: str
    fx_to_usd: float
    value_usd: float
    cost_usd: float | None
    avg_cost: float | None
    unrealized_usd: float | None
    put_call: str | None
    strike: float | None
    expiry: str | None
    open_date: str | None
    description: str = ""
    conid: str = ""
    isin: str = ""
    exchange: str = ""
    sub_category: str = ""


@dataclass
class Trade:
    external_id: str
    trade_date: str
    symbol: str
    underlying: str
    side: str
    quantity: float
    price: float
    currency: str
    fx_to_usd: float
    commission: float
    realized_usd: float
    asset_class: str
    multiplier: float = 1.0
    fees: dict | None = None   # UnbundledCommissionDetail split, trade currency

    @property
    def notional_usd(self) -> float:
        return abs(self.quantity * self.price * self.multiplier * self.fx_to_usd)


@dataclass
class InterestDay:
    day: str
    currency: str
    rate: float | None
    principal: float
    interest_usd: float


@dataclass
class DayValue:
    day: str
    total: float
    cash: float
    stock: float
    options: float


@dataclass
class CashFlow:
    external_id: str
    day: str
    kind: str
    symbol: str | None
    amount: float
    currency: str
    fx_to_usd: float
    description: str


CASH_KINDS = {
    "Dividends": "dividend", "Payment In Lieu Of Dividends": "dividend", "Withholding Tax": "withholding",
    "Broker Interest Paid": "interest", "Broker Interest Received": "interest", "Bond Interest Received": "interest",
    "Other Fees": "fee", "Deposits/Withdrawals": "transfer", "Deposits & Withdrawals": "transfer",
}


FEE_PARTS = {"broker": "brokerExecutionCharge", "clearing": "brokerClearingCharge",
             "exchange": "thirdPartyExecutionCharge", "third_party_clearing": "thirdPartyClearingCharge",
             "other": "other"}
REG_PARTS = ("thirdPartyRegulatoryCharge", "regFINRATradingActivityFee", "regSection31TransactionFee", "regOther")


@dataclass
class Statement:
    account_id: str
    statement_date: str | None
    base_currency: str
    positions: list[Position] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)
    net_liquidation: float | None = None
    nav_from: str | None = None
    nav_to: str | None = None
    sections: set[str] = field(default_factory=set)
    days: list[DayValue] = field(default_factory=list)
    cash_flows: list[CashFlow] = field(default_factory=list)
    interest: list[InterestDay] = field(default_factory=list)

    @property
    def positions_value_usd(self) -> float:
        return sum(p.value_usd for p in self.positions)


def parse(xml_text: str) -> Statement:
    root = ET.fromstring(xml_text)
    st = next(root.iter("FlexStatement"), None)
    if st is None:
        raise FlexError("No FlexStatement in the response")
    acct = next(root.iter("AccountInformation"), None)
    out = Statement(
        account_id=st.get("accountId", ""),
        statement_date=_day(st.get("toDate")),
        base_currency=(acct.get("currency") if acct is not None else None) or "USD",
        sections={el.tag for el in st},
    )
    for el in root.iter("OpenPosition"):
        if el.get("levelOfDetail", "SUMMARY") == "LOT":
            continue
        fx = _f(el.get("fxRateToBase"), 1.0)
        qty = _f(el.get("position"))
        mark = _f(el.get("markPrice"))
        mult = _f(el.get("multiplier"), 1.0) or 1.0
        cost_money = el.get("costBasisMoney")
        out.positions.append(Position(
            symbol=el.get("symbol", ""),
            underlying=(el.get("underlyingSymbol") or el.get("symbol", "")) if el.get("assetCategory") == "OPT"
            else el.get("symbol", ""),
            asset_class=el.get("assetCategory", ""),
            quantity=qty,
            mark=mark,
            multiplier=mult,
            currency=el.get("currency", "USD"),
            fx_to_usd=fx,
            value_usd=qty * mark * mult * fx,
            cost_usd=_f(cost_money) * fx if cost_money not in (None, "") else None,
            avg_cost=_f(el.get("costBasisPrice")) if el.get("costBasisPrice") else None,
            unrealized_usd=_f(el.get("fifoPnlUnrealized")) * fx if el.get("fifoPnlUnrealized") else None,
            put_call=el.get("putCall") or None,
            strike=_f(el.get("strike")) if el.get("strike") else None,
            expiry=_day(el.get("expiry")),
            open_date=_day(el.get("openDateTime")),
            description=el.get("description", ""),
            conid=el.get("conid", ""),
            isin=el.get("isin", ""),
            exchange=el.get("listingExchange", ""),
            sub_category=el.get("subCategory", ""),
        ))
    for el in root.iter("Trade"):
        if el.get("levelOfDetail", "EXECUTION") not in ("EXECUTION", ""):
            continue
        fx = _f(el.get("fxRateToBase"), 1.0)
        qty = _f(el.get("quantity"))
        out.trades.append(Trade(
            external_id=el.get("tradeID") or el.get("transactionID") or "",
            trade_date=_day(el.get("tradeDate") or el.get("dateTime")) or "",
            symbol=el.get("symbol", ""),
            underlying=(el.get("underlyingSymbol") or el.get("symbol", "")) if el.get("assetCategory") == "OPT"
            else el.get("symbol", ""),
            side=(el.get("buySell") or ("BUY" if qty > 0 else "SELL")).upper().replace("SELL (CA.)", "SELL"),
            quantity=abs(qty),
            price=_f(el.get("tradePrice")),
            currency=el.get("currency", "USD"),
            fx_to_usd=fx,
            commission=_f(el.get("ibCommission")),
            realized_usd=_f(el.get("fifoPnlRealized")) * fx,
            asset_class=el.get("assetCategory", ""),
            multiplier=_f(el.get("multiplier"), 1.0) or 1.0,
        ))
    split = {}
    for el in root.iter("UnbundledCommissionDetail"):
        tid = el.get("tradeID")
        if not tid:
            continue
        parts = {k: round(_f(el.get(a)), 6) for k, a in FEE_PARTS.items()}
        parts["regulatory"] = round(sum(_f(el.get(a)) for a in REG_PARTS), 6)
        parts["total"] = round(_f(el.get("totalCommission")), 6)
        split[tid] = parts
    for t in out.trades:
        t.fees = split.get(t.external_id)
    tiers: dict[tuple, list] = {}
    for el in root.iter("TierInterestDetail"):
        day = _day(el.get("valueDate") or el.get("reportDate"))
        if not day:
            continue
        key = (day, el.get("currency", "USD"))
        tiers.setdefault(key, []).append((_f(el.get("rate")), _f(el.get("totalPrincipal")),
                                          _f(el.get("totalInterest")) * _f(el.get("fxRateToBase"), 1.0)))
    for (day, ccy), rows in sorted(tiers.items()):
        principal = sum(p for _, p, _ in rows)
        weight = sum(abs(p) for _, p, _ in rows)
        rate = sum(r * abs(p) for r, p, _ in rows) / weight if weight else (rows[0][0] if rows else None)
        out.interest.append(InterestDay(day=day, currency=ccy, rate=rate, principal=principal,
                                        interest_usd=sum(i for _, _, i in rows)))
    for el in root.iter("EquitySummaryByReportDateInBase"):
        day = _day(el.get("reportDate"))
        if day:
            out.days.append(DayValue(day=day, total=_f(el.get("total")), cash=_f(el.get("cash")),
                                     stock=_f(el.get("stock")), options=_f(el.get("options"))))
    out.days.sort(key=lambda d: d.day)
    for el in root.iter("CashTransaction"):
        if el.get("accountId") == "-" or el.get("levelOfDetail") == "SUMMARY":
            continue  # summary rows (accountId "-") repeat the DETAIL rows
        day = _day(el.get("dateTime") or el.get("reportDate"))
        if not day:
            continue
        ext = el.get("transactionID") or "|".join(
            str(el.get(k, "")) for k in ("actionID", "type", "symbol", "dateTime", "amount", "currency"))
        out.cash_flows.append(CashFlow(
            external_id=ext, day=day, kind=CASH_KINDS.get(el.get("type", ""), "other"),
            symbol=el.get("symbol") or None, amount=_f(el.get("amount")), currency=el.get("currency", "USD"),
            fx_to_usd=_f(el.get("fxRateToBase"), 1.0), description=el.get("description", ""),
        ))
    nav = next((e for e in root.iter("ChangeInNAV") if e.get("endingValue") is not None), None)
    if nav is not None:
        out.net_liquidation = _f(nav.get("endingValue"))
        out.nav_from, out.nav_to = _day(nav.get("fromDate")), _day(nav.get("toDate"))
    if out.days and (nav is None or out.days[-1].day >= (out.nav_to or "")):
        out.net_liquidation = out.days[-1].total
        out.nav_to = out.days[-1].day
    return out


def as_of_today() -> str:
    return date.today().isoformat()
