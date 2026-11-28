"""Stock groups by what a company does rather than by its official GICS sector.

A space company can sit in Communication Services and a search engine in the same sector as a telecom, so
the Wins and losses tab groups by the `stock_groups` table instead. Set a group with
`invest groups set SYM "Space"` or load many with `invest groups import groups.json`. A stock without a
group falls back to its GICS sector, so a new name always lands somewhere.
"""

from __future__ import annotations

from . import store


def load(conn) -> dict[str, str]:
    """Every saved group, by symbol."""
    return {r["symbol"]: r["grp"] for r in store.rows(conn, "SELECT symbol, grp FROM stock_groups")}


def group_of(symbol: str, sector: str | None, groups: dict[str, str] | None = None) -> str:
    if groups and symbol in groups:
        return groups[symbol]
    return sector if sector and sector != "Not tagged" else "Other"
