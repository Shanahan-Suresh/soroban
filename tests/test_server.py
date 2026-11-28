"""The page API over a throwaway DB: reads, owner writes, and the cross-origin guard."""

import json
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from conftest import make_accounts

from invest import store, sync_ibkr

FIXTURE = Path(__file__).parent / "fixtures" / "flex_small.xml"


@pytest.fixture()
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("INVEST_DB", str(tmp_path / "t.db"))
    monkeypatch.setattr(store, "DATA", tmp_path)
    c = store.connect()
    make_accounts(c)
    sync_ibkr.run(c, "system", xml_file=FIXTURE)
    import server
    monkeypatch.setattr(server, "_local", threading.local())
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = server.ThreadingHTTPServer(("127.0.0.1", port), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    srv.shutdown()
    srv.server_close()


def call(url, body=None, origin=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if origin:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_reads(base):
    code, ping = call(base + "/api/ping")
    assert code == 200 and ping["app"] == "soroban"
    code, ov = call(base + "/api/overview")
    assert code == 200 and ov["holdings"][0]["symbol"] == "AMZN"
    assert {"health", "history", "income", "rules"} <= ov.keys()
    assert ov["scope"] == "ibkr" and [a["id"] for a in ov["accounts"]] == ["ibkr"]  # the page opens on IBKR
    code, ov_all = call(base + "/api/overview?scope=all")
    assert code == 200 and ov_all["scope"] == "all" and len(ov_all["accounts"]) == 3
    assert call(base + "/api/overview?scope=bogus")[0] == 400
    code, tk = call(base + "/api/ticker?symbol=amzn")
    assert code == 200 and tk["holding"]["value_usd"] > 0
    code, acc = call(base + "/api/accounts")
    assert code == 200 and acc["accounts"][0]["id"] == "ibkr"
    with urllib.request.urlopen(base + "/t/AMZN", timeout=10) as r:  # client routes fall back to the page
        assert b"<title>Soroban</title>" in r.read()


def test_owner_writes_are_audited(base):
    code, out = call(base + "/api/thesis", {"symbol": "AMZN", "why_own": "Retail plus cloud", "conviction": "4",
                                           "target_weight": "0.3"})
    assert code == 200 and out["thesis_id"]
    assert call(base + "/api/review", {"symbol": "AMZN", "fiscal_year": 2025, "item": "10k"})[0] == 200
    tk = call(base + "/api/ticker?symbol=AMZN")[1]
    assert tk["thesis"]["conviction"] == 4 and tk["reviews"][0]["item"] == "10k"
    acts = call(base + "/api/activity")[1]
    assert any(a["tbl"] == "theses" and a["actor"] == "owner" for a in acts)


def test_bad_writes_are_refused(base):
    assert call(base + "/api/review", {"symbol": "AMZN", "fiscal_year": 2025, "item": "10k"},
                origin="https://evil.example")[0] == 403
    assert call(base + "/api/review", {"symbol": "AMZN", "fiscal_year": 2025, "item": "nope"})[0] == 400
    assert call(base + "/api/nothing", {})[0] == 404
