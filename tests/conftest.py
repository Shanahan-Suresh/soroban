"""Shared test setup: a throwaway DB with three neutral accounts."""

from invest import actions


def make_accounts(conn) -> None:
    actions.add_account(conn, "owner", "Interactive Brokers", "tradeable", "USD", "flex", broker="IBKR")
    actions.add_account(conn, "owner", "Second broker", "tradeable", "USD", "manual", account_id="backup")
    actions.add_account(conn, "owner", "Pension", "locked", "GBP", "balance", account_id="pension")
