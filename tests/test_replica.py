"""The optional live copy (Litestream replica): how old it is, the setup line, the route. Temporary folders only; the real database is never opened and Litestream itself is never run here."""
import os
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import replica, setup_check
from tests.conftest import staff_token


@pytest.fixture()
def client(auth_enforced):
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def _touch(path, minutes_ago):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    t = time.time() - minutes_ago * 60
    os.utime(path, (t, t))


def test_no_folder_set_means_off_and_the_setup_line_is_optional(monkeypatch):
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", "")
    r = replica.status()
    assert r["configured"] is False and r["state"] == "off"
    item = next(i for i in setup_check.checklist()["items"] if i["key"] == "replica")
    assert item["level"] == "optional" and item["ok"] is False


def test_empty_missing_fresh_and_old_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LITESTREAM_MAX_AGE_MINUTES", 15)
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", str(tmp_path / "nope"))
    assert replica.status()["state"] == "unreadable"
    rep = tmp_path / "replica"
    rep.mkdir()
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", str(rep))
    assert replica.status()["state"] == "never" and replica.status()["ok"] is False
    _touch(rep / "generations" / "g1" / "snapshots" / "0.snapshot.lz4", 600)
    old = replica.status()
    assert old["state"] == "behind" and old["ok"] is False and old["age_minutes"] > 500
    _touch(rep / "generations" / "g1" / "wal" / "0.wal.lz4", 2)
    fresh = replica.status()
    assert fresh["state"] == "fresh" and fresh["ok"] is True and fresh["age_minutes"] < 15


def test_a_replica_folder_inside_the_data_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_DIR", tmp_path / "data")
    inside = tmp_path / "data" / "replica"
    _touch(inside / "wal.lz4", 1)
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", str(inside))
    r = replica.status()
    assert r["state"] == "unsafe" and r["ok"] is False


def test_the_setup_list_shows_a_red_line_when_the_copy_is_behind(tmp_path, monkeypatch):
    rep = tmp_path / "replica"
    _touch(rep / "wal.lz4", 90)
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", str(rep))
    monkeypatch.setattr(settings, "LITESTREAM_MAX_AGE_MINUTES", 15)
    item = next(i for i in setup_check.checklist()["items"] if i["key"] == "replica")
    assert item["level"] == "recommended" and item["ok"] is False and "minutes old" in item["if_blank"]
    _touch(rep / "wal2.lz4", 1)
    item = next(i for i in setup_check.checklist()["items"] if i["key"] == "replica")
    assert item["ok"] is True


def test_the_route_is_for_managers(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LITESTREAM_REPLICA_DIR", "")
    assert client.get("/api/v1/health/replica").status_code in (401, 403)
    op = {"Authorization": "Bearer " + staff_token("rep-op@alliedweldingsystems.com", "OPERATOR")}
    mg = {"Authorization": "Bearer " + staff_token("rep-mg@alliedweldingsystems.com", "MANAGER")}
    assert client.get("/api/v1/health/replica", headers=op).status_code == 403
    ok = client.get("/api/v1/health/replica", headers=mg)
    assert ok.status_code == 200 and ok.json()["state"] == "off"


@pytest.mark.skipif(shutil.which("litestream") is None, reason="the litestream program is not installed here")
def test_a_scratch_database_replicates_and_restores_with_matching_rows(tmp_path):
    """Only runs where Litestream is installed. A scratch database in a temp folder; never the real file."""
    db, rep, out = tmp_path / "scratch.db", tmp_path / "replica", tmp_path / "restored.db"
    con = sqlite3.connect(db)
    con.execute("pragma journal_mode=wal")
    con.execute("create table t (id integer primary key, v text)")
    con.executemany("insert into t(v) values (?)", [(str(i),) for i in range(50)])
    con.commit()
    proc = subprocess.Popen(["litestream", "replicate", str(db), f"file://{rep.as_posix()}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(3)
        con.executemany("insert into t(v) values (?)", [(str(i),) for i in range(50, 80)])
        con.commit()
        time.sleep(3)
    finally:
        proc.terminate()
        proc.wait(timeout=20)
        con.close()
    subprocess.run(["litestream", "restore", "-o", str(out), f"file://{rep.as_posix()}"], check=True, capture_output=True)
    assert sqlite3.connect(out).execute("select count(*) from t").fetchone()[0] == 80
    assert replica.status()["state"] in ("off", "fresh", "behind", "never", "unreadable")      # the status reader never raises
