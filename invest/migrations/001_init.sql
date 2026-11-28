-- Investments tracker schema. Money columns ending in _usd are in USD; others are in the row's currency.

CREATE TABLE accounts (
    id          TEXT PRIMARY KEY,               -- 'ibkr' for the Flex account, else a slug of the name
    name        TEXT NOT NULL,
    broker      TEXT,
    kind        TEXT NOT NULL CHECK (kind IN ('tradeable', 'locked')),
    currency    TEXT NOT NULL,                  -- reporting currency of the account
    sync_mode   TEXT NOT NULL CHECK (sync_mode IN ('flex', 'manual', 'balance')),
    role        TEXT,                           -- one line: what the account is for
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE instruments (
    symbol      TEXT PRIMARY KEY,               -- broker symbol; some exchanges use a short name, with the Yahoo symbol in 'yahoo'
    name        TEXT,
    type        TEXT NOT NULL DEFAULT 'stock' CHECK (type IN ('stock', 'etf', 'option', 'fund', 'other')),
    exchange    TEXT,
    currency    TEXT,
    sector      TEXT,
    themes      TEXT,                           -- comma-separated tags, e.g. 'ai,semis'
    country     TEXT,
    conid       TEXT,
    isin        TEXT,
    cik         TEXT,                           -- SEC filer ID for EDGAR
    yahoo       TEXT,                           -- Yahoo Finance symbol when it differs (7203.T)
    description TEXT
);

CREATE TABLE syncs (
    id             INTEGER PRIMARY KEY,
    account_id     TEXT NOT NULL REFERENCES accounts(id),
    source         TEXT NOT NULL,               -- 'flex', 'manual', 'seed'
    started_at     TEXT NOT NULL,
    statement_date TEXT,                        -- the date the figures describe
    raw_path       TEXT,
    status         TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'running')),
    error          TEXT,
    actor          TEXT NOT NULL
);

CREATE TABLE positions (
    id                INTEGER PRIMARY KEY,
    sync_id           INTEGER NOT NULL REFERENCES syncs(id) ON DELETE CASCADE,
    account_id        TEXT NOT NULL REFERENCES accounts(id),
    symbol            TEXT NOT NULL,
    underlying        TEXT NOT NULL,
    asset_class       TEXT NOT NULL,            -- STK, OPT, ETF, FUND
    quantity          REAL NOT NULL,
    mark              REAL NOT NULL,            -- price in currency
    multiplier        REAL NOT NULL DEFAULT 1,
    currency          TEXT NOT NULL,
    fx_to_usd         REAL NOT NULL,
    value_usd         REAL NOT NULL,
    cost_usd          REAL,
    avg_cost          REAL,                     -- per unit in currency
    unrealized_usd    REAL,
    put_call          TEXT,
    strike            REAL,
    expiry            TEXT,
    open_date         TEXT
);
CREATE INDEX positions_sync ON positions(sync_id);
CREATE INDEX positions_symbol ON positions(underlying);

CREATE TABLE account_values (
    id               INTEGER PRIMARY KEY,
    account_id       TEXT NOT NULL REFERENCES accounts(id),
    sync_id          INTEGER REFERENCES syncs(id) ON DELETE CASCADE,
    as_of            TEXT NOT NULL,
    equity_usd       REAL,                      -- net liquidation, or the locked balance in USD
    cash_usd         REAL,
    loan_usd         REAL,                      -- margin loan as a positive number
    balance_native   REAL,                      -- locked accounts: the balance in its own currency
    currency         TEXT,
    note             TEXT,
    actor            TEXT NOT NULL,
    UNIQUE (account_id, as_of)
);

CREATE TABLE cash_flows (
    id           INTEGER PRIMARY KEY,
    account_id   TEXT NOT NULL REFERENCES accounts(id),
    external_id  TEXT UNIQUE,
    day          TEXT NOT NULL,
    kind         TEXT NOT NULL,                 -- 'dividend', 'withholding', 'interest', 'fee', 'transfer', 'other'
    symbol       TEXT,
    amount       REAL NOT NULL,                 -- in currency; negative is money out
    currency     TEXT NOT NULL,
    amount_usd   REAL NOT NULL,
    description  TEXT,
    source       TEXT NOT NULL
);
CREATE INDEX cash_flows_day ON cash_flows(account_id, day);

CREATE TABLE trades (
    id            INTEGER PRIMARY KEY,
    account_id    TEXT NOT NULL REFERENCES accounts(id),
    external_id   TEXT UNIQUE,
    trade_date    TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    underlying    TEXT NOT NULL,
    side          TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    quantity      REAL NOT NULL,
    price         REAL NOT NULL,
    currency      TEXT NOT NULL,
    fx_to_usd     REAL,
    commission    REAL,
    realized_usd  REAL,
    asset_class   TEXT,
    source        TEXT NOT NULL                 -- 'flex', 'import', 'manual'
);
CREATE INDEX trades_symbol ON trades(underlying, trade_date);

CREATE TABLE theses (
    id              INTEGER PRIMARY KEY,
    symbol          TEXT NOT NULL,
    version         INTEGER NOT NULL,
    written_at      TEXT NOT NULL,
    author          TEXT NOT NULL,
    why_own         TEXT NOT NULL DEFAULT '',
    risks           TEXT NOT NULL DEFAULT '',
    conviction      INTEGER CHECK (conviction BETWEEN 1 AND 5),
    target_weight   REAL,                       -- fraction of accessible positions
    max_weight      REAL,
    horizon         TEXT,
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    UNIQUE (symbol, version)
);

CREATE TABLE sell_triggers (
    id            INTEGER PRIMARY KEY,
    symbol        TEXT NOT NULL,
    text          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    author        TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'watching' CHECK (state IN ('watching', 'flagged', 'hit', 'retired')),
    flagged_at    TEXT,
    flagged_by    TEXT,
    flag_note     TEXT
);

CREATE TABLE decisions (
    id            INTEGER PRIMARY KEY,
    symbol        TEXT NOT NULL,
    account_id    TEXT REFERENCES accounts(id),
    action        TEXT NOT NULL CHECK (action IN ('buy', 'add', 'trim', 'sell', 'pass', 'watch')),
    decided_on    TEXT,                         -- NULL when the date is unknown
    quantity      REAL,
    price         REAL,
    currency      TEXT,
    reason        TEXT NOT NULL DEFAULT '',
    outcome       TEXT,
    review_after  TEXT,
    author        TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'manual'
);
CREATE INDEX decisions_symbol ON decisions(symbol, decided_on);

CREATE TABLE reviews (
    id           INTEGER PRIMARY KEY,
    symbol       TEXT NOT NULL,
    fiscal_year  INTEGER NOT NULL,
    item         TEXT NOT NULL,                 -- '10k', 'thesis', 'holdings'
    done_on      TEXT NOT NULL,
    notes        TEXT,
    author       TEXT NOT NULL,
    UNIQUE (symbol, fiscal_year, item)
);

CREATE TABLE filings (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT NOT NULL,
    form        TEXT NOT NULL,                  -- 10-K, 20-F, 40-F
    fiscal_year INTEGER,
    period_end  TEXT,
    filed_on    TEXT,
    url         TEXT NOT NULL,
    UNIQUE (symbol, url)
);

CREATE TABLE metrics (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT NOT NULL,
    key         TEXT NOT NULL,                  -- 'revenue', 'net_income', 'eps_diluted', 'pe', ...
    period      TEXT NOT NULL,                  -- 'FY2025', 'TTM', '2026-11-20'
    value       REAL NOT NULL,
    unit        TEXT,
    source      TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    author      TEXT NOT NULL,
    UNIQUE (symbol, key, period, source)
);

CREATE TABLE notes (
    id          INTEGER PRIMARY KEY,
    symbol      TEXT,                           -- NULL for portfolio-wide notes
    kind        TEXT NOT NULL CHECK (kind IN ('note', 'assessment', 'proposal', 'alert')),
    body        TEXT NOT NULL,
    source_url  TEXT,
    created_at  TEXT NOT NULL,
    author      TEXT NOT NULL,
    payload     TEXT,                           -- proposals: JSON of the proposed thesis fields
    state       TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'dismissed', 'done')),
    resolved_at TEXT,
    resolved_by TEXT
);
CREATE INDEX notes_symbol ON notes(symbol, created_at);

CREATE TABLE watchlist (
    symbol        TEXT PRIMARY KEY,
    added_on      TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    revisit_if    TEXT,
    target_price  REAL,
    status        TEXT NOT NULL DEFAULT 'watching' CHECK (status IN ('watching', 'bought', 'dropped')),
    author        TEXT NOT NULL
);

CREATE TABLE etf_holdings (
    etf         TEXT NOT NULL,
    constituent TEXT NOT NULL,
    weight      REAL NOT NULL,                  -- fraction of the fund
    as_of       TEXT NOT NULL,
    source      TEXT NOT NULL,
    PRIMARY KEY (etf, constituent, as_of)
);

CREATE TABLE prices (
    symbol   TEXT NOT NULL,
    day      TEXT NOT NULL,
    close    REAL NOT NULL,
    currency TEXT,
    source   TEXT NOT NULL,
    PRIMARY KEY (symbol, day)
);

CREATE TABLE fx_rates (
    day     TEXT NOT NULL,
    pair    TEXT NOT NULL,                      -- 'USDJPY' = JPY per USD; every pair has this shape (008)
    rate    REAL NOT NULL,
    source  TEXT NOT NULL,
    PRIMARY KEY (day, pair)
);

CREATE TABLE events (
    symbol   TEXT NOT NULL,
    day      TEXT NOT NULL,
    kind     TEXT NOT NULL,                     -- 'earnings', 'ex_dividend'
    detail   TEXT,
    source   TEXT NOT NULL,
    PRIMARY KEY (symbol, day, kind)
);

CREATE TABLE rules (
    key         TEXT PRIMARY KEY,
    value       REAL NOT NULL,
    label       TEXT NOT NULL,
    unit        TEXT NOT NULL                   -- 'fraction', 'ratio', 'days', 'months'
);

CREATE TABLE settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

CREATE TABLE changes (
    id         INTEGER PRIMARY KEY,
    at         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    tbl        TEXT NOT NULL,
    row_key    TEXT,
    action     TEXT NOT NULL CHECK (action IN ('insert', 'update', 'delete')),
    before     TEXT,
    after      TEXT,
    summary    TEXT
);
CREATE INDEX changes_at ON changes(at);
