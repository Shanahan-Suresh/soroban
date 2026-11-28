"""Write operations shared by the CLI and the page. Each checks who may do it.

Agents ('agent:<name>') may add notes, metrics, review marks, watchlist entries, ETF holdings, stock
groups and proposals, and may flag a sell trigger. Only the owner writes a thesis, a decision, a rule, a
balance, a setting, an account or the sell-off plan, and only the owner accepts or dismisses a proposal.
"""

from __future__ import annotations

import json
from datetime import date

from . import fx, store

OWNER_ONLY = "Only the owner can do this. An agent files a proposal instead: `invest propose thesis ...`."


class Forbidden(Exception):
    pass


def _owner(actor: str) -> None:
    store.check_actor(actor)
    if actor.startswith("agent:"):
        raise Forbidden(OWNER_ONLY)


def _sym(symbol: str) -> str:
    s = (symbol or "").strip().upper()
    if not s:
        raise ValueError("symbol is required")
    return s


def ensure_instrument(conn, actor: str, symbol: str, **fields) -> None:
    if not store.one(conn, "SELECT 1 FROM instruments WHERE symbol = ?", (symbol,)):
        store.insert(conn, actor, "instruments", {"symbol": symbol, **{k: v for k, v in fields.items() if v}})


# Theses and sell triggers -------------------------------------------------------------------------

def set_thesis(conn, actor: str, symbol: str, why_own: str, risks: str = "", conviction: int | None = None,
               target_weight: float | None = None, max_weight: float | None = None, horizon: str | None = None,
               written_at: str | None = None, author: str | None = None) -> int:
    """Write a new thesis version. Earlier versions stay as history."""
    _owner(actor)
    symbol = _sym(symbol)
    with store.tx(conn):
        prev = store.one(conn, "SELECT MAX(version) v FROM theses WHERE symbol = ?", (symbol,))
        version = (prev["v"] or 0) + 1
        conn.execute("UPDATE theses SET status = 'retired' WHERE symbol = ? AND status = 'active'", (symbol,))
        return store.insert(conn, actor, "theses", {
            "symbol": symbol, "version": version, "written_at": written_at or store.now_iso(),
            "author": author or actor, "why_own": why_own or "", "risks": risks or "",
            "conviction": conviction, "target_weight": target_weight, "max_weight": max_weight,
            "horizon": horizon, "status": "active",
        }, summary=f"{symbol} thesis v{version}")


def add_trigger(conn, actor: str, symbol: str, text: str) -> int:
    _owner(actor)
    return store.insert(conn, actor, "sell_triggers", {
        "symbol": _sym(symbol), "text": text.strip(), "created_at": store.now_iso(), "author": actor,
    }, summary=f"sell trigger for {symbol}")


def flag_trigger(conn, actor: str, trigger_id: int, note: str, state: str = "flagged") -> None:
    """Agents and the owner flag a trigger; only the owner marks it hit, back to watching, or retired."""
    if state != "flagged":
        _owner(actor)
    vals = {"state": state}
    if state == "flagged":
        vals.update({"flagged_at": store.now_iso(), "flagged_by": actor, "flag_note": note})
    if not store.update(conn, actor, "sell_triggers", {"id": trigger_id}, vals):
        raise ValueError(f"no sell trigger {trigger_id}")


# Decisions ----------------------------------------------------------------------------------------

def add_decision(conn, actor: str, symbol: str, action: str, reason: str, decided_on: str | None = None,
                 quantity: float | None = None, price: float | None = None, currency: str | None = None,
                 account_id: str | None = None, outcome: str | None = None, review_after: str | None = None,
                 source: str = "manual", author: str | None = None) -> int:
    _owner(actor)
    return store.insert(conn, actor, "decisions", {
        "symbol": _sym(symbol), "account_id": account_id, "action": action, "decided_on": decided_on,
        "quantity": quantity, "price": price, "currency": currency, "reason": reason or "",
        "outcome": outcome, "review_after": review_after, "author": author or actor, "source": source,
    }, summary=f"{action} {symbol}")


def update_decision(conn, actor: str, decision_id: int, **fields) -> None:
    _owner(actor)
    allowed = {"reason", "outcome", "review_after", "decided_on", "quantity", "price"}
    vals = {k: v for k, v in fields.items() if k in allowed}
    if not store.update(conn, actor, "decisions", {"id": decision_id}, vals):
        raise ValueError(f"no decision {decision_id}")


# Reviews, notes, metrics -----------------------------------------------------------------------------

REVIEW_ITEMS = ("10k", "thesis", "holdings")


def save_valuation(conn, actor: str, symbol: str, fcf_per_share: float, growth1: float, growth2: float,
                   discount: float, terminal_multiple: float, price: float | None = None, currency: str = "USD",
                   note: str | None = None) -> dict:
    """The owner's intrinsic value for a name. Agents may run the numbers (`invest value`) but not save them."""
    from . import value

    _owner(actor)
    if fcf_per_share <= 0:
        raise ValueError("the DCF needs a positive free cash flow per share")
    if not 0 < discount < 1 or terminal_multiple <= 0:
        raise ValueError("the discount rate must be between 0% and 100%, and the terminal multiple above 0")
    result = value.calc(fcf_per_share, growth1, growth2, discount, terminal_multiple, price)
    sym = _sym(symbol)
    store.insert(conn, actor, "valuations", {
        "symbol": sym, "saved_at": store.now_iso(), "author": actor, "fcf_per_share": fcf_per_share,
        "growth1": growth1, "growth2": growth2, "discount": discount, "terminal_multiple": terminal_multiple,
        "intrinsic": result["intrinsic"], "currency": currency, "price_at_save": price, "note": note},
        summary=f"{sym} intrinsic value {result['intrinsic']:.2f} {currency}")
    return result


def mark_review(conn, actor: str, symbol: str, fiscal_year: int, item: str, notes: str = "",
                done_on: str | None = None) -> None:
    if item not in REVIEW_ITEMS:
        raise ValueError(f"item must be one of {', '.join(REVIEW_ITEMS)}")
    store.upsert(conn, actor, "reviews", {"symbol": _sym(symbol), "fiscal_year": int(fiscal_year), "item": item},
                 {"done_on": done_on or date.today().isoformat(), "notes": notes, "author": actor},
                 summary=f"{symbol} FY{fiscal_year} {item} done")


def unmark_review(conn, actor: str, symbol: str, fiscal_year: int, item: str) -> None:
    store.delete(conn, actor, "reviews", {"symbol": _sym(symbol), "fiscal_year": int(fiscal_year), "item": item})


def add_note(conn, actor: str, symbol: str | None, body: str, kind: str = "note", source_url: str | None = None,
             payload: dict | None = None) -> int:
    if kind not in ("note", "assessment", "proposal", "alert"):
        raise ValueError("kind must be note, assessment, proposal or alert")
    if not body.strip():
        raise ValueError("body is required")
    return store.insert(conn, actor, "notes", {
        "symbol": _sym(symbol) if symbol else None, "kind": kind, "body": body.strip(), "source_url": source_url,
        "created_at": store.now_iso(), "author": actor, "payload": json.dumps(payload) if payload else None,
        "state": "open" if kind in ("proposal", "alert") else "done",
    }, summary=f"{kind} on {symbol or 'portfolio'}")


def propose_thesis(conn, actor: str, symbol: str, body: str, **fields) -> int:
    payload = {k: v for k, v in fields.items() if v not in (None, "", [])}
    return add_note(conn, actor, symbol, body, kind="proposal", payload=payload)


def resolve_note(conn, actor: str, note_id: int, accept: bool) -> None:
    """Accept or dismiss a proposal or alert. Accepting a thesis proposal writes it as a new version."""
    _owner(actor)
    note = store.one(conn, "SELECT * FROM notes WHERE id = ?", (note_id,))
    if not note:
        raise ValueError(f"no note {note_id}")
    with store.tx(conn):
        if accept and note["kind"] == "proposal" and note["payload"]:
            p = json.loads(note["payload"])
            cur = store.one(conn, "SELECT * FROM theses WHERE symbol = ? AND status = 'active' "
                                  "ORDER BY version DESC LIMIT 1", (note["symbol"],)) or {}
            set_thesis(conn, actor, note["symbol"],
                       why_own=p.get("why_own", cur.get("why_own", "")), risks=p.get("risks", cur.get("risks", "")),
                       conviction=p.get("conviction", cur.get("conviction")),
                       target_weight=p.get("target_weight", cur.get("target_weight")),
                       max_weight=p.get("max_weight", cur.get("max_weight")),
                       horizon=p.get("horizon", cur.get("horizon")), author=f"{note['author']} (accepted)")
            for t in p.get("sell_triggers", []):
                add_trigger(conn, actor, note["symbol"], t)
        store.update(conn, actor, "notes", {"id": note_id}, {
            "state": "accepted" if accept else "dismissed", "resolved_at": store.now_iso(), "resolved_by": actor})


def set_metric(conn, actor: str, symbol: str, key: str, period: str, value: float, source: str,
               unit: str | None = None) -> None:
    if not source:
        raise ValueError("every metric needs a source")
    store.upsert(conn, actor, "metrics", {"symbol": _sym(symbol), "key": key, "period": period, "source": source},
                 {"value": float(value), "unit": unit, "recorded_at": store.now_iso(), "author": actor})


# Watchlist, ETFs, rules, balances ------------------------------------------------------------------------

def watch(conn, actor: str, symbol: str, reason: str, revisit_if: str | None = None,
          target_price: float | None = None, status: str = "watching") -> None:
    symbol = _sym(symbol)
    ensure_instrument(conn, actor, symbol)
    store.upsert(conn, actor, "watchlist", {"symbol": symbol}, {
        "added_on": date.today().isoformat(), "reason": reason, "revisit_if": revisit_if,
        "target_price": target_price, "status": status, "author": actor})


def unwatch(conn, actor: str, symbol: str) -> None:
    store.delete(conn, actor, "watchlist", {"symbol": _sym(symbol)})


def load_etf(conn, actor: str, etf: str, weights: dict[str, float], as_of: str, source: str) -> int:
    rows = [{"etf": _sym(etf), "constituent": _sym(k), "weight": float(v), "as_of": as_of, "source": source}
            for k, v in weights.items() if float(v) > 0]
    return store.bulk(conn, actor, "etf_holdings", rows, summary=f"{etf} holdings as of {as_of}", replace=True)


def set_rule(conn, actor: str, key: str, value: float) -> None:
    _owner(actor)
    if not store.update(conn, actor, "rules", {"key": key}, {"value": float(value)}):
        raise ValueError(f"no rule {key}")


def set_balance(conn, actor: str, account_id: str, balance: float, usd_per_unit: float,
                as_of: str | None = None, note: str | None = None) -> None:
    _owner(actor)
    acct = store.one(conn, "SELECT * FROM accounts WHERE id = ?", (account_id,))
    if not acct or acct["kind"] != "locked":
        raise ValueError(f"{account_id} is not a locked account")
    store.upsert(conn, actor, "account_values", {"account_id": account_id, "as_of": as_of or date.today().isoformat()},
                 {"equity_usd": balance * usd_per_unit, "balance_native": balance, "currency": acct["currency"],
                  "note": note, "actor": actor}, summary=f"{acct['name']} balance")


def update_instrument(conn, actor: str, symbol: str, **fields) -> None:
    allowed = {"name", "type", "sector", "themes", "country", "cik", "yahoo", "description", "exchange"}
    vals = {k: v for k, v in fields.items() if k in allowed}
    symbol = _sym(symbol)
    ensure_instrument(conn, actor, symbol)
    store.update(conn, actor, "instruments", {"symbol": symbol}, vals)


def import_deposits(conn, actor: str, account_id: str, rows: list[dict], source: str) -> int:
    """Deposits (positive) and withdrawals (negative) read from a broker statement older than the Flex
    window. Each row: day, amount, currency, amount_usd. Safe to rerun: a row already stored is skipped."""
    store.check_actor(actor)
    if not store.one(conn, "SELECT 1 FROM accounts WHERE id = ?", (account_id,)):
        raise ValueError(f"no account {account_id}")
    if not source.strip():
        raise ValueError("source is required: name the statement the rows come from")
    seen: dict[tuple, int] = {}
    new = 0
    with store.tx(conn):
        for r in rows:
            key = (r["day"], float(r["amount"]), r["currency"].upper())
            seen[key] = seen.get(key, 0) + 1
            ext = f"stmt:{account_id}:{key[0]}:{key[1]:g}:{key[2]}:{seen[key]}"
            cur = conn.execute(
                "INSERT OR IGNORE INTO cash_flows (account_id, external_id, day, kind, amount, currency, amount_usd, "
                "description, source) VALUES (?,?,?,'transfer',?,?,?,?, 'statement')",
                (account_id, ext, key[0], key[1], key[2], float(r["amount_usd"]),
                 "Deposit" if key[1] > 0 else "Withdrawal"))
            new += cur.rowcount
        if new:
            store._log(conn, actor, "cash_flows", None, "insert", None, {"rows": new, "source": source},
                       f"{new} {account_id} deposits and withdrawals from {source}")
    return new


def manual_snapshot(conn, actor: str, account_id: str, lines: list[dict], statement_date: str,
                    cash_usd: float = 0.0, note: str | None = None, cash: float | None = None) -> int:
    """Record a hand read of a manual account: every line it holds now. Each line: symbol, quantity, price,
    currency (default USD), optional avg_cost and name, and optional fx_to_usd (else the stored ECB rate for
    that day). `cash` is in the account's currency; `cash_usd` is the same in US dollars."""
    _owner(actor)
    acct = _account(conn, account_id)
    if acct["sync_mode"] != "manual":
        raise ValueError(f"{account_id} is not a manual account")
    if cash is not None:
        cash_usd = fx.to_usd(conn, float(cash), acct["currency"], statement_date)
    lines = [_holding_line(conn, ln, statement_date) for ln in lines]
    with store.tx(conn):
        sync_id = store.insert(conn, actor, "syncs", {
            "account_id": account_id, "source": "manual", "started_at": store.now_iso(),
            "statement_date": statement_date, "status": "ok", "actor": actor, "raw_path": note,
        }, summary=f"{account_id} hand read")
        rows = []
        for ln in lines:
            sym = _sym(ln["symbol"])
            ensure_instrument(conn, actor, sym, name=ln.get("name"), currency=ln["currency"])
            if not (store.one(conn, "SELECT currency FROM instruments WHERE symbol = ?", (sym,)) or {}).get("currency"):
                store.update(conn, actor, "instruments", {"symbol": sym}, {"currency": ln["currency"]})
            rate = ln["fx_to_usd"]
            value = float(ln["quantity"]) * float(ln["price"]) * rate
            cost = float(ln["quantity"]) * float(ln["avg_cost"]) * rate if ln.get("avg_cost") else None
            rows.append({"sync_id": sync_id, "account_id": account_id, "symbol": sym, "underlying": sym,
                         "asset_class": "STK", "quantity": float(ln["quantity"]), "mark": float(ln["price"]),
                         "multiplier": 1, "currency": ln["currency"], "fx_to_usd": rate,
                         "value_usd": value, "cost_usd": cost, "avg_cost": ln.get("avg_cost"),
                         "unrealized_usd": value - cost if cost is not None else None})
        store.bulk(conn, actor, "positions", rows, summary=f"{account_id} positions")
        total = sum(r["value_usd"] for r in rows) + cash_usd
        store.upsert(conn, actor, "account_values", {"account_id": account_id, "as_of": statement_date},
                     {"sync_id": sync_id, "equity_usd": total, "cash_usd": cash_usd, "loan_usd": 0,
                      "currency": acct["currency"], "note": note, "actor": actor})
    return sync_id


def _holding_line(conn, ln: dict, day: str) -> dict:
    """One typed-in line, checked, with its currency upper-cased and its US-dollar rate filled in."""
    out = dict(ln)
    if not str(out.get("symbol") or "").strip():
        raise ValueError("every line needs a symbol")
    for key in ("quantity", "price"):
        try:
            out[key] = float(out[key])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{out['symbol']}: {key} must be a number") from None
    out["avg_cost"] = float(out["avg_cost"]) if out.get("avg_cost") not in (None, "") else None
    out["currency"] = str(out.get("currency") or "USD").strip().upper()
    if out.get("fx_to_usd") in (None, ""):
        out["fx_to_usd"] = fx.usd_per(conn, out["currency"], day)
        if out["fx_to_usd"] is None:
            raise ValueError(f"no exchange rate for {out['currency']}: run `invest fx` first")
    out["fx_to_usd"] = float(out["fx_to_usd"])
    return out


def read_lines(path: str) -> list[dict]:
    """Holding lines from a CSV (header row: symbol, quantity, price, currency, avg_cost, name) or a JSON list."""
    import csv
    from pathlib import Path

    p = Path(path)
    if p.suffix.lower() == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    with p.open(encoding="utf-8-sig", newline="") as fh:
        rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]
    return [{k: v for k, v in r.items() if v != ""} for r in rows if r.get("symbol")]


# Accounts -----------------------------------------------------------------------------------------

KINDS = ("tradeable", "locked")
SYNC_MODES = ("flex", "manual", "balance")
FLEX_ID = "ibkr"  # the one account the IBKR Flex sync writes to


def _slug(text: str) -> str:
    out = "".join(ch if ch.isalnum() else "_" for ch in text.strip().lower()).strip("_")
    while "__" in out:
        out = out.replace("__", "_")
    return out[:40] or "account"


def add_account(conn, actor: str, name: str, kind: str, currency: str, sync_mode: str,
                broker: str | None = None, role: str | None = None, account_id: str | None = None) -> str:
    """A new account. `flex` syncs from IBKR (one such account, id 'ibkr'); `manual` holds share counts you
    type in; `balance` is a locked balance such as a pension. A locked account takes balances only."""
    _owner(actor)
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if sync_mode not in SYNC_MODES:
        raise ValueError(f"sync mode must be one of {', '.join(SYNC_MODES)}")
    if kind == "locked" and sync_mode != "balance":
        raise ValueError("a locked account takes a balance: use sync mode 'balance'")
    if sync_mode == "flex":
        if store.one(conn, "SELECT 1 FROM accounts WHERE sync_mode = 'flex'"):
            raise ValueError("there is already an IBKR Flex account")
        account_id = FLEX_ID
    currency = (currency or "").strip().upper()
    if len(currency) != 3 or not currency.isalpha():
        raise ValueError("currency must be a three-letter code such as USD, GBP or EUR")
    if not (name or "").strip():
        raise ValueError("name is required")
    account_id = _slug(account_id or name)
    if store.one(conn, "SELECT 1 FROM accounts WHERE id = ?", (account_id,)):
        raise ValueError(f"there is already an account {account_id}")
    last = store.one(conn, "SELECT MAX(sort_order) n FROM accounts")
    store.insert(conn, actor, "accounts", {
        "id": account_id, "name": name.strip(), "broker": (broker or "").strip() or None, "kind": kind,
        "currency": currency, "sync_mode": sync_mode, "role": (role or "").strip() or None,
        "sort_order": ((last or {}).get("n") or 0) + 1}, summary=f"Account {name.strip()}")
    return account_id


def edit_account(conn, actor: str, account_id: str, **fields) -> None:
    """Rename an account or change its broker, role or order. Kind, currency and sync mode stay: they
    decide how every stored figure was read."""
    _owner(actor)
    _account(conn, account_id)
    vals = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items()
            if k in ("name", "broker", "role", "sort_order")}
    if "name" in vals and not vals["name"]:
        raise ValueError("name is required")
    store.update(conn, actor, "accounts", {"id": account_id}, vals, summary=f"Account {account_id} edited")


def remove_account(conn, actor: str, account_id: str) -> None:
    """Delete an account that holds nothing yet. One with syncs, values, trades or cash flows stays."""
    _owner(actor)
    _account(conn, account_id)
    for tbl in ("syncs", "account_values", "trades", "cash_flows"):
        if store.one(conn, f"SELECT 1 FROM {tbl} WHERE account_id = ? LIMIT 1", (account_id,)):
            raise ValueError(f"{account_id} has {tbl.replace('_', ' ')}; an account with history is kept")
    store.delete(conn, actor, "accounts", {"id": account_id}, summary=f"Account {account_id} removed")


def _account(conn, account_id: str) -> dict:
    acct = store.one(conn, "SELECT * FROM accounts WHERE id = ?", (account_id,))
    if not acct:
        raise ValueError(f"no account {account_id}")
    return acct


# Settings, stock groups and the sell-off plan -------------------------------------------------------

SETTINGS = {
    "ibkr_query_id": "the Flex query ID the IBKR sync fetches",
    "ibkr_token_command": "a command that prints the Flex token (used when IBKR_FLEX_TOKEN is not set)",
    "backup_offsite_dir": "a folder that gets one backup copy a week (a second drive or a synced folder)",
    "trash_command": "a command that takes a file path and moves it to the recycle bin (old backups)",
    "export_path": "where `invest export` writes the Excel copy",
    "ui_theme": "the page theme: washi or banknote",
    "base_currency": "the currency the page, the brief and the CLI report in (default USD)",
    "risk_free_rate": "a year's risk-free return in the base currency, for Sharpe and Sortino (default 0.04)",
}


def set_setting(conn, actor: str, key: str, value: str) -> None:
    _owner(actor)
    if key not in SETTINGS:
        raise ValueError(f"unknown setting {key}; known: {', '.join(sorted(SETTINGS))}")
    value = str(value).strip() if value not in (None, "") else ""
    if key == "base_currency" and value:
        value = value.upper()
        if fx.rate(conn, value) is None:
            raise ValueError(f"no exchange rate for {value}: run `invest fx` with it in use, or pick a currency "
                             "the ECB publishes")
    if key == "risk_free_rate" and value:
        try:
            if not -0.05 <= float(value) <= 0.5:
                raise ValueError
        except ValueError:
            raise ValueError("risk_free_rate is a fraction a year, such as 0.04") from None
    if not value:
        store.delete(conn, actor, "settings", {"key": key}, summary=f"Setting {key} cleared")
    else:
        store.set_setting(conn, actor, key, value)


def set_group(conn, actor: str, symbol: str, group: str | None) -> None:
    """A stock's group by what the company does (Space, Big Tech), for the Wins and losses tab."""
    store.check_actor(actor)
    symbol = _sym(symbol)
    if group:
        store.upsert(conn, actor, "stock_groups", {"symbol": symbol}, {"grp": group.strip()}, f"{symbol} group")
    else:
        store.delete(conn, actor, "stock_groups", {"symbol": symbol}, f"{symbol} group cleared")


def import_groups(conn, actor: str, groups: dict[str, list[str]]) -> int:
    """{"Group name": ["SYM", ...]}: set every listed stock's group."""
    n = 0
    with store.tx(conn):
        for grp, symbols in groups.items():
            for sym in symbols:
                set_group(conn, actor, sym, grp)
                n += 1
    return n


def set_plan(conn, actor: str, plan: dict | None) -> dict | None:
    """Save or clear the sell-off plan: a core holding, and the holdings to sell first, weakest first."""
    _owner(actor)
    if not plan:
        store.delete(conn, actor, "settings", {"key": "plan"}, summary="Sell-off plan cleared")
        return None
    core = _sym(plan.get("core", ""))
    order = []
    for step in plan.get("order") or []:
        syms = [_sym(x) for x in (step.get("symbols") or []) if str(x).strip()]
        if not syms:
            continue
        if core in syms:
            raise ValueError(f"{core} is the core holding; it is trimmed last, so it cannot be a step")
        order.append({"symbols": syms, "label": (step.get("label") or " and ".join(syms)).strip(),
                      "why": (step.get("why") or "").strip()})
    clean = {"core": core, "order": order, "trim_rows": int(plan.get("trim_rows") or 5),
             "trim_step": float(plan.get("trim_step") or 0.05),
             "what_if_deposit": float(plan.get("what_if_deposit") or 1000)}
    store.set_setting(conn, actor, "plan", json.dumps(clean), f"Sell-off plan: {core} core, {len(order)} steps")
    return clean
