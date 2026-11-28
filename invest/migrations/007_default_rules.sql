-- Default rules for a new tracker. A rule already set is kept. Change one with `invest rule KEY VALUE`
-- or on the Accounts page.
INSERT OR IGNORE INTO rules (key, value, label, unit) VALUES
    ('single_name_cap', 0.25, 'Largest share one company may take of accessible positions', 'fraction'),
    ('sector_cap', 0.60, 'Largest share one sector may take of accessible positions', 'fraction'),
    ('leverage_cap', 1.6, 'Highest gross exposure ÷ accessible equity', 'ratio'),
    ('ibkr_min_hours', 6, 'Shortest gap between IBKR fetches', 'hours'),
    ('thesis_max_age_months', 12, 'A thesis older than this asks for a re-check', 'months'),
    ('tenk_grace_days', 120, 'Days after fiscal year end before a missing 10-K read counts as overdue', 'days'),
    ('earnings_window_days', 14, 'Earnings inside this many days show in Reviews', 'days'),
    ('locked_stale_months', 12, 'A locked balance older than this asks for an update', 'months'),
    ('manual_stale_months', 12, 'A manual account read older than this asks for a fresh read', 'months'),
    ('maintenance_margin', 0.25, 'Maintenance margin the broker needs, as a share of positions', 'fraction'),
    ('margin_cushion_min', 0.30, 'Smallest even market fall a margin account must survive before a call', 'fraction');
