r"""Launcher for the Soroban page. On Windows it runs without a console window (a .pyw file).

1. It re-runs itself under the project's .venv Python, so price refreshes have yfinance.
2. If an Investments server already answers on its port with the same code, it opens the page.
3. If it answers with older code, it asks it to quit and starts a fresh one.
4. If another program holds the port, it serves on a free port instead.
The page opens as an app window of Chrome or Edge when one is installed, else in the default browser.
Errors go to %LOCALAPPDATA%\soroban\serve.log (or ~/.soroban/serve.log).
`--no-open` starts the server without a window (for checks).
"""

import json
import os
import socket
import subprocess
import sys
import time
import traceback
import shutil
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PY = (os.path.join(HERE, ".venv", "Scripts", "pythonw.exe") if os.name == "nt"
           else os.path.join(HERE, ".venv", "bin", "python"))
LOG_DIR = (os.path.join(os.environ["LOCALAPPDATA"], "soroban") if os.environ.get("LOCALAPPDATA")
           else os.path.join(os.path.expanduser("~"), ".soroban"))


def app_browser():
    """Chrome or Edge, which can open the page as its own window (--app)."""
    candidates = []
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                           os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")]
    candidates += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                   "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    found = next((c for c in candidates if os.path.exists(c)), None)
    return found or next((shutil.which(n) for n in ("google-chrome", "chromium", "microsoft-edge") if shutil.which(n)), None)


def ping(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def open_page(url):
    if "--no-open" in sys.argv:
        return
    browser = app_browser()
    if browser:
        subprocess.Popen([browser, f"--app={url}", "--window-size=1500,980"], close_fds=True)
    else:
        webbrowser.open(url)


def main():
    if os.path.exists(VENV_PY) and os.path.normcase(sys.executable) != os.path.normcase(VENV_PY):
        subprocess.Popen([VENV_PY, os.path.abspath(__file__), *sys.argv[1:]], close_fds=True)
        return
    sys.path.insert(0, HERE)
    import server

    port = server.PORT
    info = ping(port)
    if info and info.get("app") == server.APP:
        if info.get("version") == server.VERSION:
            open_page(f"http://127.0.0.1:{port}/")
            return
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"", method="POST")
        try:
            urllib.request.urlopen(req, timeout=2).read()
        except Exception:
            pass
        for _ in range(40):
            if port_free(port):
                break
            time.sleep(0.1)
    if not port_free(port):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
    server.serve(port, on_ready=open_page)


try:
    main()
except BaseException:
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, "serve.log"), "a", encoding="utf-8") as log:
        log.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
        traceback.print_exc(file=log)
