"""Private-source API test: extraction endpoint on a real patient bill PDF.

Requires the original PDFs (workspace only) — not distributed.
"""
from __future__ import annotations

import base64
import json
import pathlib
import threading
import urllib.request

import pytest

from app.server import create_server
from tests.auth_helper import auth_headers, make_test_auth, make_test_context, make_test_server

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent


@pytest.fixture(scope="module")
def server():
    srv = make_test_server(port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(timeout=5)


def _post(url, payload, timeout=120):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **auth_headers(url.rsplit("/api/",1)[0])},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_extract_endpoint_returns_full_result(server):
    source = ROOT / "43252.pdf"
    if not source.exists():
        pytest.skip("private source PDF unavailable")
    base = f"http://127.0.0.1:{server.server_address[1]}"
    raw = source.read_bytes()
    status, data = _post(base + "/api/extract", {
        "filename": "43252.pdf", "scheme": "cghs",
        "data": base64.b64encode(raw).decode("ascii"),
    })
    assert status == 200, data
    assert data["source"]["filename"] == "43252.pdf"
    assert data["source"]["pages"] == 68
    assert len(data["source"]["sha256"]) == 64
    assert data["patient"]["patient_name"]["value"]
    assert data["patient"]["uhid"]["page"] == 1
    assert len(data["departments"]) == 15
    assert data["stats"]["item_count"] == 984
    item = data["departments"][0]["items"][0]
    assert item["raw_text"] and item["source_page"] >= 1
