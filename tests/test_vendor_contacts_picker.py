"""Vendor email picker: several contacts for one master vendor come back together. Temp DB."""
from app.core.database import SessionLocal
from app.models.db_models import VendorContactDB
from app.services import master_vendors
from tests.conftest import staff_token


def H(role="OPERATOR"):
    return {"Authorization": "Bearer " + staff_token(f"vc-{role.lower()}@alliedweldingsystems.com", role)}


def test_contacts_lists_main_then_saved_and_flags_choice(client, auth_enforced, monkeypatch):
    monkeypatch.setattr(master_vendors, "rows", lambda: {"PICK": {"vendor_id": "PICK", "vendor_name": "Picker Metals Ltd", "email": "main@pickermetals.test"}})
    with SessionLocal() as db:
        db.add(VendorContactDB(name="Sam Sales", company="Picker Metals Ltd", email="sam@pickermetals.test", notes="quotes"))
        db.add(VendorContactDB(name="Other", company="Someone Else", email="x@else.test"))
        db.commit()
    out = client.get("/api/v1/vendors/contacts", params={"name": "Picker Metals"}, headers=H()).json()
    assert out["vendor_id"] == "PICK" and out["choose"] and out["count"] == 2
    assert out["contacts"][0]["primary"] and out["contacts"][0]["email"] == "main@pickermetals.test"
    assert out["contacts"][1]["email"] == "sam@pickermetals.test"
    assert client.get("/api/v1/vendors/contacts", params={"name": "Picker Metals"}, headers=H("VIEWER")).status_code == 403
