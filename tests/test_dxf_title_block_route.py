"""The DXF title-block route: a synthetic DXF built in the test with a known title block returns exactly those fields. Nothing is saved."""
import io

import ezdxf
import pytest
from fastapi.testclient import TestClient

from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def _dxf(attrs):
    doc = ezdxf.new("R2010")
    blk = doc.blocks.new("TITLEBLOCK")
    for tag in attrs:
        blk.add_attdef(tag, (0, 0), text="")
    doc.modelspace().add_blockref("TITLEBLOCK", (0, 0)).add_auto_attribs(attrs)
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode()


def test_the_route_returns_exactly_the_fields_in_the_file(client):
    h = {"Authorization": "Bearer " + staff_token("dxf-op@alliedweldingsystems.com", "OPERATOR")}
    data = _dxf({"DWG_NO": "LNR-0042", "REV": "C", "MATERIAL": "AR400 12mm"})
    r = client.post("/api/v1/drawings/dxf-title-block", files={"file": ("part.dxf", data, "application/dxf")}, headers=h)
    assert r.status_code == 200
    assert r.json()["fields"] == {"drawing_number": "LNR-0042", "revision": "C", "material": "AR400 12mm"} and r.json()["customer_found"] is False


def test_a_login_is_needed_and_other_files_get_a_plain_refusal(client):
    assert client.post("/api/v1/drawings/dxf-title-block", files={"file": ("a.dxf", b"x")}).status_code in (401, 403)
    h = {"Authorization": "Bearer " + staff_token("dxf-op2@alliedweldingsystems.com", "OPERATOR")}
    r = client.post("/api/v1/drawings/dxf-title-block", files={"file": ("a.pdf", b"%PDF")}, headers=h)
    assert r.status_code == 400 and "DXF" in r.json()["detail"]
    r = client.post("/api/v1/drawings/dxf-title-block", files={"file": ("broken.dxf", b"not a dxf at all")}, headers=h)
    assert r.status_code == 400
