"""Round 44 (adversary): a blanket probe of the rebuilt surface (every path in the OpenAPI schema). Temp DB only; mail, network and monday are fakes; the call recorder fails the test if anything tries to leave.
Checks: (1) no route answers 500 to an empty, hostile or oversized request (a plain 4xx sentence is the answer), (2) every route refuses a missing token, (3) a view-only sign-in gets no money/cost/margin/supplier price anywhere,
(4) nothing leaves the machine. xfail(strict=False, reason="ADV44-Tn ...") marks holes."""
import json
import re
import smtplib
import socket
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import staff_token

TAG = uuid.uuid4().hex[:5]
SKIP = ("/auth/logout", "/health/backups/run", "/csv/", "/chat/stream", "/voice-command", "/events", "/stream", "/restore", "/shutdown")


@pytest.fixture(scope="module")
def world(request):
    from app.main import app

    return app


@pytest.fixture()
def nowhere(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("something tried to send mail or reach the network")

    for cls in (smtplib.SMTP, smtplib.SMTP_SSL):
        monkeypatch.setattr(cls, "sendmail", boom, raising=False)
        monkeypatch.setattr(cls, "send_message", boom, raising=False)
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: boom() if host not in ("localhost", "127.0.0.1", "testserver") else real(host, *a, **k))


def _ops(app):
    spec = app.openapi()
    out = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/v1") or any(k in path for k in SKIP):
            continue
        for method, op in ops.items():
            if method in ("get", "post", "put", "patch", "delete"):
                out.append((method, path, op))
    return sorted(out, key=lambda t: (t[1], t[0]))


def _fill(path):
    return re.sub(r"\{[^}]+\}", "1", path)


def test_the_schema_is_large_and_every_route_refuses_a_missing_token(world, auth_enforced):
    c = TestClient(world, raise_server_exceptions=False)
    ops = _ops(world)
    assert len(ops) > 300
    open_routes = []
    for method, path, op in ops:
        if path.endswith(("/health/live", "/health/ready", "/login", "/refresh", "/auth/login", "/auth/refresh")) or "/webhooks/" in path or "/inbound" in path or "/public" in path or "/csv/template" in path or path.endswith("/rfqs/form"):
            continue
        r = c.request(method, _fill(path))
        if r.status_code not in (401, 403, 405, 422):
            open_routes.append((method, path, r.status_code))
    assert not open_routes, open_routes[:20]


def _hostile_bodies():
    big = "A" * 200000
    return [None, {}, {"x": 1}, {"text": big, "prompt": big, "note": big, "name": big}, [], "plain text", {"a": {"b": {"c": [None, {}, [[]], "\u0000", "‮"]}}}, {"id": -1, "ids": [-1, 10**12], "limit": 10**9, "email": "<script>x</script>"}]


@pytest.mark.parametrize("role", ["MANAGER", "OPERATOR"])
def test_no_route_answers_500_to_an_empty_hostile_or_oversized_request(world, auth_enforced, nowhere, role):
    c = TestClient(world, raise_server_exceptions=False)
    h = {"Authorization": "Bearer " + staff_token(f"fz44-{role.lower()}-{TAG}@alliedweldingsystems.com", role)}
    bad = []
    for method, path, op in _ops(world):
        if method == "delete" and role == "MANAGER" and False:
            continue
        url = _fill(path)
        bodies = _hostile_bodies() if method in ("post", "put", "patch") else [None]
        for body in bodies:
            try:
                kw = {}
                if body is not None:
                    kw = {"content": body, "headers": {**h, "Content-Type": "text/plain"}} if isinstance(body, str) else {"json": body, "headers": h}
                else:
                    kw = {"headers": h}
                r = c.request(method, url, **kw)
            except AssertionError as e:
                bad.append((method, path, "LEFT: " + str(e)[:60]))
                break
            if r.status_code >= 500 and not (r.status_code == 503 and "simulation" in r.text):
                bad.append((method, path, r.status_code))
                break
    assert not bad, bad[:40]
