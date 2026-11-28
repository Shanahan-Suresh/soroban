-- Each stock's group by what the company does (Space, Big Tech), for the Wins and losses tab.
-- A stock without a row falls back to its GICS sector.
CREATE TABLE stock_groups (
    symbol  TEXT PRIMARY KEY,
    grp     TEXT NOT NULL
);
