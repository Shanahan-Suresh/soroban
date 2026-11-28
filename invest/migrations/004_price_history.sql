-- Long daily history of held names, split-adjusted (Yahoo "Close"), for drawdowns, betas and projections.
-- Kept apart from `prices`, whose recent closes mark manual accounts.
CREATE TABLE price_history (
    symbol  TEXT NOT NULL,
    day     TEXT NOT NULL,
    close   REAL NOT NULL,
    source  TEXT NOT NULL,
    PRIMARY KEY (symbol, day)
);
