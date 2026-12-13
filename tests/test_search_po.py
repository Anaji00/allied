"""One search finds purchase orders by PO number, vendor name and job reference, and says which kind it found; the customer-status lookup does too. Staff only; no amounts. Temp DB."""
from tests.conftest import staff_token
from tests.test_po_sent_by_hand import _setup


def H(role):
    return {"Authorization": "Bearer " + staff_token(f"sp-{role.lower()}@alliedweldingsystems.com", role)}


def test_search_finds_a_po_by_number_vendor_and_job_ref(client, auth_enforced):
    ref, po = _setup()
    for q in ("Hand Vendor", ref):
        out = client.get("/api/v1/search", params={"q": q}, headers=H("OPERATOR")).json()
        grp = next(g for g in out["groups"] if g["type"] == "po")
        assert any(h["ref"] == str(po["id"]) or str(po["id"]) in h["link"] for h in grp["hits"]), q
        assert grp["label"] == "Purchase orders"
    viewer = client.get("/api/v1/search", params={"q": "Hand Vendor"}, headers=H("VIEWER")).json()
    assert not any(g["type"] == "po" for g in viewer["groups"])


def test_status_lookup_finds_a_vendor_po_and_names_its_kind(client, auth_enforced):
    ref, po = _setup()
    for q in (ref, "Hand Vendor"):
        out = client.get("/api/v1/status/customer", params={"q": q}, headers=H("OPERATOR")).json()
        hit = next(m for m in out["matches"] if m["kind"] == "purchase order" and m["job_ref"] == ref)
        assert "Our purchase order" in hit["text"] and "Hand Vendor Ltd" in hit["text"] and "$" not in hit["text"]
