"""Every route that reads pasted text answers a hostile paste quickly and never with a 500: a megabyte of one character, of digits, of dollar amounts, of lines, of email-like fragments. Temporary database, AI off."""
import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import staff_token

MB = 1024 * 1024

PAYLOADS = {
    "letters": "x " * (MB // 2),
    "digits": "9" * MB,
    "money": "$" + "1,234.56 " * 120000,
    "lines": "item  2  $10.00  $20.00\n" * 40000,
    "ats": "a@" * (MB // 2),
    "dashes": "-" * MB,
    "po_like": "PO " + "AB-12345-" * 100000,
    "dates": "11/12/13 " * 120000,
}

ROUTES = [
    ("/api/v1/extract/rfq-from-email", lambda t: {"text": t, "subject": "s", "sender": "a@b.test"}),
    ("/api/v1/extract/order-from-email", lambda t: {"text": t, "subject": "s", "sender": "a@b.test"}),
    ("/api/v1/extract/vendor-quote", lambda t: {"text": t}),
    ("/api/v1/extract/call-to-job-note", lambda t: {"text": t}),
    ("/api/v1/create/from-text", lambda t: {"text": t}),
    ("/api/v1/quote-sheets/read-vendor-quote", lambda t: {"text": t}),
    ("/api/v1/quote-sheets/read-freight", lambda t: {"text": t}),
    ("/api/v1/landed-cost/cargo", lambda t: {"text": t}),
    ("/api/v1/landed-cost/freight-rfq", lambda t: {"text": t, "forwarder_email": "j@f.test"}),
    ("/api/v1/shipments/forwarder-email", lambda t: {"text": t, "body_text": t, "subject": "s", "sender": "a@b.test"}),
    ("/api/v1/ai/secretary", lambda t: {"text": t, "request": t}),
]


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def H():
    return {"Authorization": "Bearer " + staff_token("caps.admin@alliedweldingsystems.com", "ADMIN")}


@pytest.mark.parametrize("kind", list(PAYLOADS))
def test_every_text_route_answers_a_hostile_paste_fast_and_never_with_a_server_error(client, kind):
    slow, broken = [], []
    for path, make in ROUTES:
        start = time.time()
        r = client.post(path, json=make(PAYLOADS[kind]), headers=H())
        took = time.time() - start
        if r.status_code >= 500:
            broken.append((path, r.status_code))
        if took > 6:
            slow.append((path, round(took, 1)))
    assert not broken, broken
    assert not slow, slow
