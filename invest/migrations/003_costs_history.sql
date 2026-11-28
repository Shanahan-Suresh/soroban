-- Order size and the fee split per trade, so commission can be read as a share of each order.
ALTER TABLE trades ADD COLUMN multiplier REAL;
ALTER TABLE trades ADD COLUMN notional_usd REAL;        -- |quantity x price x multiplier| in USD
ALTER TABLE trades ADD COLUMN fees_detail TEXT;         -- JSON: broker, exchange, clearing, regulatory, other (trade currency)

-- Margin interest IBKR accrued each day (Flex TierInterestDetail), summed over tiers per currency.
CREATE TABLE interest_daily (
    account_id    TEXT NOT NULL REFERENCES accounts(id),
    day           TEXT NOT NULL,
    currency      TEXT NOT NULL,
    rate          REAL,                     -- annual %, principal-weighted over the day's tiers
    principal     REAL,                     -- borrowed balance in that currency (negative)
    interest_usd  REAL NOT NULL,            -- negative: a cost
    source        TEXT NOT NULL,
    PRIMARY KEY (account_id, day, currency)
);

-- Daily net asset value before the Flex window (PortfolioAnalyst); Flex days stay in account_values.
CREATE TABLE nav_daily (
    account_id  TEXT NOT NULL REFERENCES accounts(id),
    day         TEXT NOT NULL,
    nav_usd     REAL NOT NULL,
    source      TEXT NOT NULL,
    PRIMARY KEY (account_id, day)
);

-- A maintenance margin rate for one name when the broker asks more than the default rule.
CREATE TABLE margin_overrides (
    symbol   TEXT PRIMARY KEY,
    rate     REAL NOT NULL,                 -- fraction of the position's value
    note     TEXT,
    author   TEXT NOT NULL,
    set_at   TEXT NOT NULL
);
