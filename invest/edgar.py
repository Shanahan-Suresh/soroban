"""SEC EDGAR: annual and quarterly filing links, and the yearly figures the value view needs (revenue,
net income, diluted EPS, operating income, operating cash flow, capital spending, equity, diluted
shares, cash and long-term debt).

The SEC asks every client to name itself with a contact in the User-Agent. The value lives in the
`sec_user_agent` setting (set once with `invest edgar --user-agent "..."`), never in code. The SEC
allows 10 requests a second; this module sends at most about 7.
"""

from __future__ import annotations

import time
from datetime import date

import requests

from . import store

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ANNUAL = ("10-K", "20-F", "40-F")
FORMS = ANNUAL  # annual reports only: the owner does not read quarterlies
YEARS = 5
SOURCE = "SEC EDGAR"

# Each metric: our key -> the XBRL concepts to try, first match wins (US GAAP, then IFRS for 20-F filers).
CONCEPTS = {
    "revenue": [("us-gaap", "Revenues"), ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
                ("us-gaap", "SalesRevenueNet"), ("ifrs-full", "Revenue")],
    "net_income": [("us-gaap", "NetIncomeLoss"), ("ifrs-full", "ProfitLossAttributableToOwnersOfParent"),
                   ("ifrs-full", "ProfitLoss")],
    "eps_diluted": [("us-gaap", "EarningsPerShareDiluted"), ("ifrs-full", "DilutedEarningsLossPerShare")],
    "operating_income": [("us-gaap", "OperatingIncomeLoss"), ("ifrs-full", "ProfitLossFromOperatingActivities")],
    "operating_cash_flow": [("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
                            ("ifrs-full", "CashFlowsFromUsedInOperatingActivities")],
    "capex": [("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),
              ("ifrs-full", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities")],
    "equity": [("us-gaap", "StockholdersEquity"), ("ifrs-full", "EquityAttributableToOwnersOfParent")],
    "shares_diluted": [("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
                       ("ifrs-full", "AdjustedWeightedAverageShares")],
    "cash": [("us-gaap", "CashCashEquivalentsAndShortTermInvestments"),
             ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"), ("ifrs-full", "CashAndCashEquivalents")],
    "long_term_debt": [("us-gaap", "LongTermDebtNoncurrent"), ("us-gaap", "LongTermDebt")],
}


class EdgarError(RuntimeError):
    pass


def user_agent(conn) -> str:
    row = store.one(conn, "SELECT value FROM settings WHERE key = 'sec_user_agent'")
    if not row or "@" not in row["value"]:
        raise EdgarError("No SEC contact set. Run `invest edgar --user-agent \"<name> <email>\"` once.")
    return " ".join(row["value"].split())  # a header cannot hold a line break


def set_user_agent(conn, actor: str, value: str) -> None:
    if "@" not in value:
        raise EdgarError("The SEC wants a name and an email, for example \"Investments tracker you@example.com\".")
    store.upsert(conn, actor, "settings", {"key": "sec_user_agent"}, {"value": " ".join(value.split())},
                 summary="SEC contact set")


class _Client:
    def __init__(self, agent: str):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": agent, "Accept-Encoding": "gzip, deflate"})
        self.last = 0.0

    def get(self, url: str):
        wait = 0.15 - (time.monotonic() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.monotonic()
        resp = self.s.get(url, timeout=30)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()


def symbols(conn) -> list[str]:
    """Held stocks and watched names. ETFs and most non-US listings file nothing with the SEC."""
    from . import portfolio

    names = {h["symbol"] for h in portfolio.holdings(conn) if h.get("type") == "stock"}
    names |= {r["symbol"] for r in store.rows(conn, "SELECT symbol FROM watchlist WHERE status = 'watching'")}
    return sorted(n for n in names if " " not in n)


def filings_from(symbol: str, cik: int, sub: dict) -> list[dict]:
    recent = sub.get("filings", {}).get("recent", {})
    out, oldest = [], date.today().year - YEARS
    for form, filed, period, accn, doc in zip(recent.get("form", []), recent.get("filingDate", []),
                                              recent.get("reportDate", []), recent.get("accessionNumber", []),
                                              recent.get("primaryDocument", [])):
        if form not in FORMS or not period or int(period[:4]) < oldest:
            continue
        out.append({"symbol": symbol, "form": form, "fiscal_year": int(period[:4]), "period_end": period,
                    "filed_on": filed,
                    "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{doc}"})
    return out


def _full_year(fact: dict) -> bool:
    if fact.get("fp") != "FY" or fact.get("form") not in ANNUAL:
        return False
    start, end = fact.get("start"), fact.get("end")
    if not start:  # per-share facts in some filings carry no start
        return True
    return 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 380


def metrics_from(symbol: str, facts: dict, author: str) -> list[dict]:
    out, now, oldest = [], store.now_iso(), date.today().year - YEARS
    for key, concepts in CONCEPTS.items():
        chosen: dict[str, tuple[dict, str]] = {}  # period end -> (fact, unit); an earlier concept wins a year
        for taxonomy, name in concepts:
            units = facts.get("facts", {}).get(taxonomy, {}).get(name, {}).get("units", {})
            if not units:
                continue
            unit, rows = next(iter(units.items()))
            by_end: dict[str, dict] = {}
            for f in rows:
                if _full_year(f) and int(f["end"][:4]) >= oldest:
                    if f["end"] not in by_end or f.get("filed", "") > by_end[f["end"]].get("filed", ""):
                        by_end[f["end"]] = f  # the latest filing wins, so restatements replace
            split_hit = "/shares" in unit or unit == "shares"
            if split_hit and by_end:
                # A stock split restates per-share figures and share counts, so only the newest annual
                # filing's years agree.
                newest = max(by_end.values(), key=lambda f: f.get("filed", ""))["accn"]
                by_end = {e: f for e, f in by_end.items() if f.get("accn") == newest}
            for end, f in by_end.items():
                chosen.setdefault(end, (f, unit))
            if split_hit and chosen:
                break  # never mix per-share figures or share counts from two concepts
        for end, (f, unit) in sorted(chosen.items()):
            out.append({"symbol": symbol, "key": key, "period": f"FY{end[:4]}", "value": float(f["val"]),
                        "unit": unit.replace("/shares", " per share"), "source": SOURCE,
                        "recorded_at": now, "author": author})
    return out


def refresh(conn, actor: str = "system", only: list[str] | None = None) -> dict:
    client = _Client(user_agent(conn))
    tickers = client.get(TICKERS_URL) or {}
    ciks = {v["ticker"].upper().replace("-", "."): int(v["cik_str"]) for v in tickers.values()}
    known = {r["symbol"]: r["cik"] for r in store.rows(conn, "SELECT symbol, cik FROM instruments")}
    done, skipped, failed, filings, metrics = [], [], {}, [], []
    for sym in only or symbols(conn):
        cik = int(known.get(sym) or 0) or ciks.get(sym.upper())
        if not cik:
            skipped.append(sym)
            continue
        try:
            if sym in known and not known[sym]:
                store.update(conn, actor, "instruments", {"symbol": sym}, {"cik": str(cik)}, summary=f"{sym} CIK")
            sub = client.get(SUBMISSIONS_URL.format(cik=cik)) or {}
            facts = client.get(FACTS_URL.format(cik=cik)) or {}
            filings += filings_from(sym, cik, sub)
            metrics += metrics_from(sym, facts, actor)
            done.append(sym)
        except requests.RequestException as exc:
            failed[sym] = str(exc)[:200]
    for sym in done:  # replace each name's EDGAR figures whole, so a dropped or restated year leaves no stale row
        store.delete(conn, actor, "metrics", {"symbol": sym, "source": SOURCE}, summary=f"{sym} EDGAR figures replaced")
    store.bulk(conn, actor, "filings", filings, summary=f"EDGAR filings for {len(done)} names", replace=True)
    store.bulk(conn, actor, "metrics", metrics, summary=f"EDGAR figures for {len(done)} names", replace=True)
    store.upsert(conn, actor, "settings", {"key": "edgar_last_run"}, {"value": store.now_iso()},
                 summary="EDGAR refreshed")
    return {"names": len(done), "filings": len(filings), "figures": len(metrics), "not_sec_filers": skipped,
            "failed": failed}


def due(conn, days: int = 7) -> bool:
    """The daily job refreshes EDGAR once a week: filings change a few times a year."""
    row = store.one(conn, "SELECT value FROM settings WHERE key = 'edgar_last_run'")
    if not row:
        return True
    from datetime import datetime
    return (datetime.now().astimezone() - datetime.fromisoformat(row["value"])).days >= days
