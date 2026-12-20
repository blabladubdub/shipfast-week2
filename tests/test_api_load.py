"""Tests for T7 (ApiClient) and T9 (load_shipments).  Run:  pytest -q
T9 tests need PostgreSQL: set SHIPFAST_DSN, otherwise they are skipped."""
import datetime as dt
import os
import sys
import threading
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
import requests

from shipfast.api import ApiClient, ApiError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mock_api"))
from server import make_server  # noqa: E402


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers, self.text = status, body, headers or {}, ""

    def json(self):
        return self._body


def scripted(monkeypatch, answers):
    """Replace requests.get with a script of answers (a FakeResponse or an exception per call)."""
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, params, headers, timeout))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(requests, "get", fake_get)
    return calls


def client(sleeps, **kw):
    return ApiClient("http://x", "k", sleep=sleeps.append, **kw)


def test_success_sends_key_and_timeout(monkeypatch):
    calls = scripted(monkeypatch, [FakeResponse(200, {"ok": 1})])
    sleeps = []
    assert client(sleeps, timeout=3.0).get_json("/a", {"p": 1}) == {"ok": 1}
    assert calls == [("http://x/a", {"p": 1}, {"X-API-Key": "k"}, 3.0)] and sleeps == []


def test_backoff_then_success(monkeypatch):
    scripted(monkeypatch, [FakeResponse(503), FakeResponse(500), requests.Timeout(), FakeResponse(200, {})])
    sleeps = []
    client(sleeps).get_json("/a")
    assert sleeps == [0.5, 1.0, 2.0]


def test_retry_after_wins(monkeypatch):
    scripted(monkeypatch, [FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(200, {})])
    sleeps = []
    client(sleeps).get_json("/a")
    assert sleeps == [3.0]


def test_gives_up_after_max_retries(monkeypatch):
    calls = scripted(monkeypatch, [FakeResponse(502)] * 3)
    sleeps = []
    with pytest.raises(ApiError) as e:
        client(sleeps, max_retries=2).get_json("/a")
    assert e.value.status == 502 and len(calls) == 3 and sleeps == [0.5, 1.0]


def test_last_attempt_timeout_gives_none(monkeypatch):
    scripted(monkeypatch, [FakeResponse(503), requests.ConnectionError()])
    with pytest.raises(ApiError) as e:
        client([], max_retries=1).get_json("/a")
    assert e.value.status is None


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_other_status_fails_at_once(monkeypatch, status):
    calls = scripted(monkeypatch, [FakeResponse(status)])
    sleeps = []
    with pytest.raises(ApiError) as e:
        client(sleeps).get_json("/a")
    assert e.value.status == status and len(calls) == 1 and sleeps == []


def test_rates_fallback_and_cache(monkeypatch):
    calls = scripted(monkeypatch, [FakeResponse(404), FakeResponse(200, {"rates": {"UZS": 12000.0}})])
    c = client([])
    assert c.get_rates(dt.date(2026, 11, 22)) == {"UZS": 12000.0}          # Sunday -> Saturday
    assert [p["date"] for _, p, _, _ in calls] == ["2026-11-22", "2026-11-21"]
    assert c.get_rate(dt.date(2026, 11, 22), "UZS") == 12000.0             # cached: no new request
    assert c.get_rate(dt.date(2026, 11, 22), "USD") == 1.0
    assert len(calls) == 2


def test_rates_gives_up_after_7_days(monkeypatch):
    calls = scripted(monkeypatch, [FakeResponse(404)] * 8)
    with pytest.raises(ApiError):
        client([]).get_rates(dt.date(2026, 11, 22))
    assert len(calls) == 8


def test_usd_needs_no_request(monkeypatch):
    calls = scripted(monkeypatch, [])
    assert client([]).get_rate(dt.date(2026, 11, 3), "USD") == 1.0 and calls == []


@pytest.fixture()
def api():
    srv = make_server(port=0, slow_seconds=1.0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", srv
    srv.shutdown()


def test_against_flaky_mock(api):
    url, srv = api
    c = ApiClient(url, "dev-key", timeout=0.5, sleep=lambda s: None)
    assert len(c.get_all_customers()) == 2500
    assert c.get_rate(dt.date(2026, 11, 22), "UZS") > 0
    with pytest.raises(ApiError) as e:
        ApiClient(url, "wrong", sleep=lambda s: None).get_json("/rates", {"date": "2026-11-03"})
    assert e.value.status == 401


# ---------------- T9 ----------------
DSN = os.environ.get("SHIPFAST_DSN")


def frame(updated, cost="10.00"):
    return pd.DataFrame([{
        "shipment_id": "T-1", "customer_phone": None, "carrier_code": "SWF", "origin_city": "Tashkent",
        "dest_city": "Bukhara", "created_at": dt.datetime(2026, 11, 1, 9), "promised_date": None,
        "weight_kg": 1.5, "cost": Decimal(cost), "currency": "UZS", "status": "created",
        "updated_at": updated}])


@pytest.mark.skipif(not DSN, reason="set SHIPFAST_DSN to run the PostgreSQL tests")
def test_load_is_idempotent_and_older_never_wins():
    import psycopg
    from shipfast.load import load_shipments

    with psycopg.connect(DSN) as conn:
        conn.execute("DROP TABLE IF EXISTS shipfast.shipments")
    t1, t2 = dt.datetime(2026, 11, 2), dt.datetime(2026, 11, 3)
    load_shipments(frame(t1, "10.00"), DSN)
    load_shipments(frame(t1, "10.00"), DSN)                 # same data twice: no duplicate
    load_shipments(frame(t2, "20.00"), DSN)                 # newer: updates
    load_shipments(frame(t1, "99.00"), DSN)                 # older: ignored
    with psycopg.connect(DSN) as conn:
        rows = conn.execute("SELECT cost, updated_at FROM shipfast.shipments").fetchall()
    assert rows == [(Decimal("20.00"), t2)]
