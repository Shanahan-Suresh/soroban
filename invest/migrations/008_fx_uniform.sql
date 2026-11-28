-- Every FX pair becomes 'USDxxx' = units of xxx per US dollar (invest/fx.py).
INSERT OR REPLACE INTO fx_rates (day, pair, rate, source)
    SELECT day, 'USD' || substr(pair, 1, 3), 1.0 / rate, source FROM fx_rates WHERE pair LIKE '___USD';
DELETE FROM fx_rates WHERE pair LIKE '___USD';
