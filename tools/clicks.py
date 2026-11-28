"""Click suite: press one example of every kind of control on every page and report what breaks.

    python tools/clicks.py [page ...]       pages like reviews or t/MSFT; overview is the home page (default: all)

It works on a copy of data/invest.db (or the DB in CLICKS_DB, the demo for example) in
%TEMP%/invest-clicks (replaced each run), so its writes never reach the real record. The ticker pages
it visits are the largest holding, a fund, a name priced outside US dollars and the smallest holding.
The IBKR sync, the price refresh and the base-currency switch are stubbed, so no click reaches IBKR,
Yahoo or the ECB.
Each click starts from a full page load, then any drawer form it opens is filled and submitted.

A control kind is its tag plus its data attributes, link target or label, so 284 Journal rows count as
one kind. Exit code 1 when a click raised a script error, logged a console error, failed to click, or
showed an error toast that reads like a script error (TypeError and the like). Other error toasts are
listed as notes: the filler values can be refused on purpose (an unknown symbol, for example).

This is a slow gate: run it before a build you will use, or after a change to a page's click handlers.
"""

import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# One fixed folder that each run overwrites: the server threads hold the DB open until exit, so a
# per-run temporary folder could not be removed and copies of the account data would pile up.
TMP = Path(tempfile.gettempdir()) / "invest-clicks"
TMP.mkdir(exist_ok=True)
src = sqlite3.connect(os.environ.get("CLICKS_DB") or ROOT / "data" / "invest.db")
dst = sqlite3.connect(TMP / "invest.db")
src.backup(dst)
src.close()
dst.close()
os.environ["INVEST_DATA"] = str(TMP)
os.environ["INVEST_DB"] = str(TMP / "invest.db")
sys.path.insert(0, str(ROOT))
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

server.POSTS["/api/sync"] = lambda b: {"started": False, "reason": "Stubbed by the click suite."}
server.POSTS["/api/prices"] = lambda b: {"fx": 0, "prices": 0, "events": 0, "etfs": 0}
server.POSTS["/api/base_currency"] = lambda b: {"base": "USD", "history": {"rows": 0}}

def _ticker_pages() -> list[str]:
    from invest import portfolio
    hs = portfolio.holdings(server.conn())
    picks = [hs[0] if hs else None,
             next((h for h in hs if h.get("type") in ("etf", "fund")), None),
             next((h for h in hs if any(ln["currency"] != "USD" for ln in h["lines"])), None),
             hs[-1] if hs else None]
    return list(dict.fromkeys(f"t/{h['symbol']}" for h in picks if h))


PAGES = ["overview", "plan", "holdings", *_ticker_pages(), "reviews", "journal", "watchlist",
         "stress", "performance", "costs", "accounts", "activity"]

# Every visible control in the page body, with its kind. Links that leave the app are skipped.
FIND = r"""() => {
  const els = [...new Set(document.querySelectorAll(
    '#main button, #main a[href^="#"], #main tr.click, #main th[data-sort], #main table.t:not(.nosort) > thead th, #main [data-act], #main [data-sym], #main .chip, #main summary'))]
    .filter((e) => e.offsetParent !== null);
  const kind = (e) => {
    const data = Object.keys(e.dataset).sort().join(",");
    if (e.tagName === "A") return "A " + e.getAttribute("href").split("/").slice(0, 2).join("/");
    if (e.tagName === "TH" && !e.dataset.sort) return "TH column sort";
    const act = e.dataset.act || e.dataset.k || e.dataset.sort || e.dataset.review || e.dataset.state || e.dataset.accept || "";
    const text = data && !act ? "" : e.textContent.trim().replace(/[0-9.,%$−+-]+/g, "#").slice(0, 30);
    return `${e.tagName} ${data} ${act} ${text}`;
  };
  const seen = new Set(), out = [];
  els.forEach((e, i) => { const k = kind(e); if (!seen.has(k)) { seen.add(k); out.push([i, k, (e.textContent.trim().replace(/\s+/g, " ") || e.title).slice(0, 40)]); } });
  return out;
}"""
ALL = r"""() => [...new Set(document.querySelectorAll(
    '#main button, #main a[href^="#"], #main tr.click, #main th[data-sort], #main table.t:not(.nosort) > thead th, #main [data-act], #main [data-sym], #main .chip, #main summary'))]
    .filter((e) => e.offsetParent !== null)"""
FILL = r"""() => {
  const f = document.querySelector('.drawer form'); if (!f) return null;
  for (const el of f.querySelectorAll('input, textarea, select')) {
    if (['hidden', 'checkbox', 'radio'].includes(el.type) || el.value) continue;
    if (el.tagName === 'SELECT') { if (el.options.length > 1) el.selectedIndex = 1; continue; }
    el.value = el.type === 'number' ? '1' : el.type === 'date' ? '2026-01-02' :
      (el.type === 'url' || /url/.test(el.name)) ? 'https://example.com' : /symbol/.test(el.name) ? 'ZZTEST' : 'Click suite';
    el.dispatchEvent(new Event('input', { bubbles: true }));
  }
  (f.querySelector('button.primary') || f.querySelector('button:not([type=button])'))?.click();
  return (f.closest('.drawer')?.querySelector('h2, h3')?.textContent || 'a drawer').trim();
}"""
SCRIPT_ERROR = re.compile(r"Cannot read|is not a function|is not defined|undefined|null|TypeError|ReferenceError|SyntaxError")


def main(pages):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    threading.Thread(target=server.serve, args=(port,), daemon=True).start()
    base = f"http://127.0.0.1:{port}/"
    fails, notes, clicks = [], [], 0
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # no downloaded Chromium: use the installed Edge
            browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1500, "height": 980})
        errs = []
        page.on("pageerror", lambda e: errs.append(f"script error: {e}"))
        page.on("console", lambda m: m.type == "error" and errs.append(f"console error: {m.text}"))
        page.on("dialog", lambda d: (errs.append(f"browser dialog: {d.message}"), d.dismiss()))

        def load(route):
            page.goto("about:blank")
            page.goto(base + "#/" + ("" if route == "overview" else route))
            page.wait_for_function("!document.querySelector('#main .loading')", timeout=20000)
            page.wait_for_timeout(150)

        for route in pages:
            errs.clear()
            load(route)
            fails += [f"{route} on load: {e}" for e in errs]
            kinds = page.evaluate(FIND)
            for index, kind, label in kinds:
                load(route)
                errs.clear()
                els = list(page.evaluate_handle(ALL).get_properties().values())
                where = f"{route} '{label or kind}'"
                if index >= len(els):
                    fails.append(f"{where}: the control is gone after a reload")
                    continue
                try:
                    els[index].as_element().click(timeout=3000)
                except Exception as e:  # noqa: BLE001
                    fails.append(f"{where}: click failed: {str(e).splitlines()[0][:100]}")
                    continue
                clicks += 1
                page.wait_for_timeout(500)
                drawer = page.evaluate(FILL)
                if drawer:
                    where += f" then Save in '{drawer}'"
                    page.wait_for_timeout(700)
                toast = (page.evaluate("document.querySelector('.toast.err')?.textContent") or "").strip()
                banner = (page.evaluate("document.querySelector('#main .banner')?.textContent") or "").strip()
                fails += [f"{where}: {e}" for e in errs]
                if toast:
                    (fails if SCRIPT_ERROR.search(toast) else notes).append(f"{where}: error toast: {toast}")
                if "failed to load" in banner:
                    fails.append(f"{where}: {banner}")
            print(f"{route}: {len(kinds)} kinds of control", flush=True)
        browser.close()
    print(f"\n{clicks} clicks, {len(fails)} failures, {len(notes)} notes")
    for f in fails:
        print("FAIL", f)
    for n in notes:
        print("note", n)
    return 1 if fails else 0


if __name__ == "__main__":
    # Plain names, because Git Bash rewrites an argument that starts with "#/" or "/" into a file path.
    sys.exit(main([a.lstrip("#/") or "overview" for a in sys.argv[1:]] or PAGES))
