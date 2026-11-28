-- The owner's saved intrinsic value per name; the newest row per symbol is the current one.
CREATE TABLE valuations (
    id                 INTEGER PRIMARY KEY,
    symbol             TEXT NOT NULL,
    saved_at           TEXT NOT NULL,
    author             TEXT NOT NULL,
    fcf_per_share      REAL NOT NULL,
    growth1            REAL NOT NULL,           -- years 1-5
    growth2            REAL NOT NULL,           -- years 6-10
    discount           REAL NOT NULL,
    terminal_multiple  REAL NOT NULL,
    intrinsic          REAL NOT NULL,           -- per share
    currency           TEXT NOT NULL DEFAULT 'USD',
    price_at_save      REAL,
    note               TEXT
);
CREATE INDEX valuations_symbol ON valuations (symbol, id);
