"""Round 66 (adversary): real timings of the manager/operator/viewer screens at 100 jobs / 32 draft POs and at 250 jobs, cache OFF and ON. Prints and writes the numbers (R66_OUT file); asserts only
that every call answers 200 and none is slower than a generous bound. Temp DB and fakes only."""
import json
import os
import time
import uuid

import pytest

from app.config import settings
from tests.test_adversary_round55 import CUSTOMER, api, client, nowhere, po_limit  # noqa: F401
from tests.test_adversary_round59b import _vendor
from tests.test_po_one_click import _draft_po

OUT = os.environ.get("R66_OUT", "")


def _plain_job(api):
    rfq = api("post", "/rfqs", json={"customer": CUSTOMER, "subject": f"S66 {uuid.uuid4().hex[:6]}", "items": [{"description": "screen", "quantity": 2}]}).json()
    return api("post", f"/jobs/from-rfq/{rfq['id']}", role="MANAGER").json()["ref"]


def _t(api, path, role):
    t = time.perf_counter()
    r = api("get", path, role=role)
    return round(time.perf_counter() - t, 2), r.status_code


def _measure(api, label, monkeypatch):
    from app.core import memo
    from app.services import my_day, time_saved, today_cache

    res = {}
    for ttl in (0, 20):
        monkeypatch.setattr(settings, "TODAY_CACHE_SECONDS", ttl)
        monkeypatch.setattr(settings, "TIME_SAVED_KEEP_SECONDS", 0.0 if ttl == 0 else 120.0)
        for fn in (today_cache.clear, my_day._items_kept.clear, my_day._chase_kept.clear, memo._kept.clear, time_saved.reset_cache):
            fn()
        row = {}
        for p in ("/my-day?refresh=true", "/me/counts", "/chase"):
            row[f"MGR cold {p}"] = _t(api, p, "MANAGER")
        for p in ("/my-day", "/me/counts", "/chase"):
            row[f"MGR warm {p}"] = _t(api, p, "MANAGER")
        _draft_po(api, vendor=_vendor("w66"))                             # a write
        for p in ("/my-day", "/me/counts", "/chase"):
            row[f"MGR after-write {p}"] = _t(api, p, "MANAGER")
        for p in ("/my-day", "/me/counts", "/chase"):
            row[f"OP {p}"] = _t(api, p, "OPERATOR")
        for p in ("/my-day", "/me/counts"):
            row[f"VIEW {p}"] = _t(api, p, "VIEWER")
        res[f"cache={ttl}"] = row
    line = json.dumps({label: res})
    print("\nR66SPEED " + line)
    if OUT:
        with open(OUT, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    bad = {k: v for ttl in res.values() for k, v in ttl.items() if v[1] != 200 or v[0] > 20}
    assert not bad, bad


@pytest.mark.parametrize("jobs,drafts", [(100, 32), (250, 32)], ids=["100jobs-32drafts", "250jobs-32drafts"])
def test_speed(api, po_limit, monkeypatch, jobs, drafts):
    monkeypatch.setattr(settings, "REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO", False)
    for _ in range(drafts):
        _draft_po(api, vendor=_vendor("s66"))
    for _ in range(jobs - drafts):
        _plain_job(api)
    from app.services.coordination import jobs as J

    n = len(J.list_jobs("", "", "", 1000, 0)["items"])
    _measure(api, f"{jobs}jobs/{drafts}drafts (listed {n})", monkeypatch)
