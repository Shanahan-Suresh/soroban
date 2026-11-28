-- IBKR's own time-weighted return since inception (PortfolioAnalyst), cumulative %, beside each day's NAV.
ALTER TABLE nav_daily ADD COLUMN twr_pct REAL;
