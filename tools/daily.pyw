r"""The daily job for a scheduler that runs a script without a console (Windows Task Scheduler).

Runs `invest daily` (FX, prices, calendar, weekly EDGAR, backup) and appends the JSON result to
%LOCALAPPDATA%\soroban\daily.log (or ~/.soroban/daily.log). It never syncs IBKR: that runs only by hand.
On macOS or Linux, cron can run `python -m invest daily` directly.
"""

import contextlib
import io
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOG = (Path(os.environ["LOCALAPPDATA"]) / "soroban" if os.environ.get("LOCALAPPDATA")
       else Path.home() / ".soroban") / "daily.log"
LOG.parent.mkdir(parents=True, exist_ok=True)

buf = io.StringIO()
code = 0
try:
    from invest.cli import main

    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = main(["--json", "daily"]) or 0
        except SystemExit as exc:
            code = exc.code or 0
except BaseException:
    buf.write(traceback.format_exc())
    code = 1
with LOG.open("a", encoding="utf-8") as log:
    log.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} exit {code}\n{buf.getvalue()}\n")
sys.exit(code)
