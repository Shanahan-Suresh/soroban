"""Backups and the Excel export.

`backup()` copies the live DB with SQLite's online backup API (safe while the page or an agent writes),
keeps the newest 14 daily copies in data/backups, and copies the newest one once a week to the folder in
the `backup_offsite_dir` setting (a second drive or a synced folder), when that folder's drive is present.
Old copies are deleted, or passed to the command in the `trash_command` setting (it gets the file path as
its last argument), so a recycle-bin helper can keep every delete undoable.

`export_xlsx()` writes a read-only workbook like a hand-kept list: holdings with their
reasons, every decision, and the accounts. The tracker DB stays the source of truth.
"""

from __future__ import annotations

import shlex
import shutil
import sqlite3
import subprocess
from datetime import date, datetime
from pathlib import Path

from . import health, portfolio, store, views

KEEP_DAILY = 14
EXPORT = Path.home() / "Documents" / "Soroban export.xlsx"


def _trash(conn, path: Path) -> None:
    """Remove an old backup: through the `trash_command` setting when there is one, else a plain delete."""
    cmd = store.setting(conn, "trash_command")
    if cmd:
        subprocess.run([*shlex.split(cmd), str(path)], check=True, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        path.unlink(missing_ok=True)


def _offsite(conn) -> Path | None:
    value = store.setting(conn, "backup_offsite_dir")
    if not value:
        return None
    folder = Path(value)
    root = Path(folder.anchor) if folder.anchor else None
    return folder if root is None or root.exists() else None


def backup(conn) -> dict:
    folder = store.DATA / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"invest-{date.today():%Y%m%d}.db"
    tmp = target.with_suffix(".tmp")
    dest = sqlite3.connect(tmp)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    tmp.replace(target)
    old = sorted(folder.glob("invest-*.db"))[:-KEEP_DAILY]
    for f in old:
        _trash(conn, f)
    offsite, folder = None, _offsite(conn)
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        newest = max(folder.glob("invest-*.db"), default=None, key=lambda p: p.stat().st_mtime)
        if newest is None or (datetime.now().timestamp() - newest.stat().st_mtime) > 6.5 * 86400:
            offsite = folder / target.name
            shutil.copy2(target, offsite)
    return {"backup": str(target), "trashed": [f.name for f in old], "offsite": str(offsite) if offsite else None}


def export_xlsx(conn, path: Path | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = Path(path or store.setting(conn, "export_path") or EXPORT)
    snap = portfolio.snapshot(conn)
    today = date.today()
    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    wrap = Alignment(wrap_text=True, vertical="top")

    def sheet(ws, title, headers, rows, widths, formats=None):
        ws.title = title
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = head_font, head_fill
        for r in rows:
            ws.append(r)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = wrap
                fmt = (formats or {}).get(c.column)
                if fmt:
                    c.number_format = fmt
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions

    rows = []
    for h in snap["holdings"]:
        th = health.current_thesis(conn, h["symbol"])
        rs = health.review_status(conn, h, today)
        rows.append([h["symbol"], h.get("name"), h.get("type"), h.get("sector"), ", ".join(h["accounts"]),
                     h["value_usd"], h["weight"], h.get("unrealized_usd"), h.get("unrealized_pct"),
                     th["why_own"] if th else "", th["risks"] if th else "", th["conviction"] if th else None,
                     th["written_at"] if th else None,
                     f"FY{rs['fiscal_year']} {rs['item']}: " + ("read " + rs["done"] if rs["done"] else "not read")])
    sheet(wb.active, "Holdings",
          ["Symbol", "Name", "Type", "Sector", "Accounts", "Value USD", "Weight", "Unrealised USD", "Unrealised %",
           "Why I own it", "Risks", "Conviction", "Thesis written", "This year's review"],
          rows, [10, 26, 8, 20, 14, 12, 9, 13, 11, 60, 40, 10, 13, 26],
          {6: "#,##0", 7: "0.0%", 8: "#,##0;[Red]-#,##0", 9: "0.0%;[Red]-0.0%"})

    rows = [[d["decided_on"], d["symbol"], d["action"], d["quantity"], d["price"], d["currency"], d["reason"],
             d["outcome"], d["price_now"], d["move_since"], d["source"]] for d in views.journal(conn)]
    sheet(wb.create_sheet(), "Journal",
          ["Date", "Symbol", "Action", "Quantity", "Price", "Currency", "Reason", "Outcome", "Price now",
           "Move since", "Source"],
          rows, [12, 10, 8, 10, 10, 9, 60, 40, 11, 11, 10], {10: "0.0%;[Red]-0.0%"})

    rows = [[a["name"], a["kind"], a["sync_mode"], a.get("positions_usd"), a["equity_usd"], a.get("loan_usd"),
             a.get("leverage"), a.get("as_of")] for a in snap["accounts"]]
    rows.append(["Net worth", "", "", snap["positions_usd"], snap["net_worth_usd"], snap["loan_usd"],
                 snap["leverage"], snap["as_of"]])
    sheet(wb.create_sheet(), "Accounts",
          ["Account", "Kind", "Updated by", "Positions USD", "Equity USD", "Loan USD", "Leverage", "As of"],
          rows, [24, 11, 11, 14, 14, 12, 10, 12], {4: "#,##0", 5: "#,##0", 6: "#,##0", 7: "0.00"})

    note = wb.create_sheet("About")
    note["A1"] = (f"Exported {datetime.now():%Y-%m-%d %H:%M} from Soroban. Edits here are not read back: "
                  f"change the record in the tracker page and export again.")
    note.column_dimensions["A"].width = 120
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
