"""Headless screenshots of the Soroban page.

    python tools/shot.py [--theme NAME] [page ...]   pages: overview overview-all holdings ticker accounts
                                                     reviews journal watchlist stress activity palette
                                                     (default: all)

Every page shoots in the default IBKR-only scope; overview-all clicks "Show all accounts" first.

--theme shoots under washi or banknote (default: the saved theme) and adds "-NAME" to each file name.

Serves the page in-process on a free port (never the reserved 8846), so it checks the code on disk,
not a running server. It only reads: no shot clicks a button that writes. Output goes to the folder in
INVEST_SHOTS, else a soroban-shots folder in the temp folder. `ticker` shoots the largest holding, or
SHOT_TICKER. INVEST_DB points it at another DB (the demo, for example). Exit code 1 when the page logged
an error.
"""

import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from invest import portfolio  # noqa: E402

OUT = Path(os.environ.get("INVEST_SHOTS") or Path(tempfile.gettempdir()) / "soroban-shots")
_held = [h["symbol"] for h in portfolio.holdings(server.conn())]
TICKER = os.environ.get("SHOT_TICKER") or (_held[0] if _held else "AAPL")
ROUTES = {
    "overview": "#/", "holdings": "#/holdings", "ticker": f"#/t/{TICKER}", "accounts": "#/accounts",
    "reviews": "#/reviews", "journal": "#/journal", "watchlist": "#/watchlist", "stress": "#/stress",
    "activity": "#/activity", "performance": "#/performance", "costs": "#/costs", "plan": "#/plan",
}

args = sys.argv[1:]
theme = ""
if "--theme" in args:
    i = args.index("--theme")
    theme = args[i + 1]
    del args[i:i + 2]
wanted = args or [*ROUTES, "overview-all", "palette"]
tag = f"-{theme}" if theme else ""
OUT.mkdir(parents=True, exist_ok=True)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
threading.Thread(target=server.serve, args=(port,), daemon=True).start()
base = f"http://127.0.0.1:{port}/" + (f"?theme={theme}" if theme else "")

errors = []
with sync_playwright() as p:
    try:
        browser = p.chromium.launch()
    except Exception:  # no downloaded Chromium: use the installed Edge
        browser = p.chromium.launch(channel="msedge")
    page = browser.new_page(viewport={"width": 1500, "height": 980}, device_scale_factor=1)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    for name in wanted:
        if name == "palette":
            page.goto(base + "#/")
            page.wait_for_selector(".card")
            page.keyboard.press("Control+k")
            page.wait_for_selector(".palette .opt")
            page.keyboard.type("nv")
            page.wait_for_timeout(300)
            page.screenshot(path=str(OUT / f"palette{tag}.png"))
            page.keyboard.press("Escape")
            continue
        if name == "overview-all":  # the scope switch only changes what the page asks for; it writes nothing
            page.goto(base + "#/")
            page.wait_for_selector(".card")
            page.click("#scope-switch")
            page.wait_for_selector("#scope-switch:has-text('IBKR only')")
            page.wait_for_function("!document.querySelector('#main .loading')", timeout=20000)
            page.wait_for_timeout(500)
            page.screenshot(path=str(OUT / f"{name}{tag}.png"))
            page.click("#scope-switch")
            continue
        route, _, tab = name.partition("@")   # performance@results opens that page's "results" tab
        page.goto(base + ROUTES[route])
        page.wait_for_function("!document.querySelector('#main .loading')", timeout=20000)
        if tab:
            page.click(f"#main .tabs button[data-tab='{tab}']")
            page.wait_for_function("!document.querySelector('#main .tab-panel .empty')?.textContent.includes('Loading')",
                                   timeout=20000)
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / f"{name}{tag}.png"))
        page.screenshot(path=str(OUT / f"{name}{tag}-full.png"), full_page=True)
        if name == "ticker":
            page.hover("#main .check")
    browser.close()

print("shots in", OUT)
print("page errors:", errors or "none")
sys.exit(1 if errors else 0)
