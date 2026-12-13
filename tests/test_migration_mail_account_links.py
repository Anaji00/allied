"""Migration v5f6b8d0e2a3 (mail to company): rehearsed ONLY on a temporary database built from scratch with synthetic rows. One head; upgrade from the previous head, twice, downgrade, upgrade again; the integrity check
is ok and existing rows are unchanged. The real database is never opened."""
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PREV, NEW = "u4e5a7c9d1f5", "v5f6b8d0e2a3"


def _alembic(db: Path, *args):
    env = dict(os.environ, DATABASE_URL="sqlite:///" + str(db).replace("\\", "/"))
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, (args, r.stderr[-400:] or r.stdout[-400:])
    return r.stdout


def _counts(db: Path):
    c = sqlite3.connect(db)
    try:
        names = [r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' order by 1")]
        return {n: c.execute(f'select count(*) from "{n}"').fetchone()[0] for n in names}, [r[1] for r in c.execute("pragma table_info(mail_log)")], c.execute("pragma integrity_check").fetchone()[0]
    finally:
        c.close()


def test_there_is_a_single_head_and_it_is_the_new_revision():
    tmp = Path(tempfile.mkdtemp(prefix="mig_heads_")) / "t.db"
    out = _alembic(tmp, "heads")
    assert out.count("(head)") == 1 and NEW in _alembic(tmp, "history")                                        # one head, and the mail-link step is in its history (later steps may follow it)


def test_upgrade_twice_downgrade_and_upgrade_again_on_a_temporary_database():
    tmp = Path(tempfile.mkdtemp(prefix="mig_rehearse_")) / "scratch.db"
    _alembic(tmp, "upgrade", PREV)
    c = sqlite3.connect(tmp)
    for i in range(3):                                                                                                  # synthetic mail rows at the previous revision
        c.execute("insert into mail_log (message_id, folder, sender, subject, direction, category, outcome, needs_action, created_at) values (?, 'INBOX', ?, 'hello', 'in', 'rfq', 'LOGGED_ONLY', 0, '2026-12-01 00:00:00')",
                  (f"<m{i}@x>", f"person{i}@example.test"))
    c.commit()
    c.close()
    before, cols_before, ic0 = _counts(tmp)
    assert "account_id" not in cols_before and ic0 == "ok" and before["mail_log"] == 3
    _alembic(tmp, "upgrade", "head")
    up1, cols1, ic1 = _counts(tmp)
    assert {"account_id", "account_match", "matched_by", "matched_at", "linked_by"} <= set(cols1) and "mail_account_rejections" in up1 and ic1 == "ok"
    assert all(up1[k] == before[k] for k in before)                                                                     # every existing table has the same number of rows
    _alembic(tmp, "upgrade", "head")                                                                                    # twice: a no-op
    up2, _, _ = _counts(tmp)
    assert up2 == up1
    _alembic(tmp, "downgrade", PREV)                                                                                    # back to the revision before the mail-link step, whatever steps came after it
    down, cols_down, ic3 = _counts(tmp)
    assert "account_id" not in cols_down and "mail_account_rejections" not in down and ic3 == "ok" and all(down[k] == before[k] for k in before)
    _alembic(tmp, "upgrade", "head")
    again, cols_again, ic4 = _counts(tmp)
    assert "account_id" in cols_again and ic4 == "ok" and again == up1
    c = sqlite3.connect(tmp)
    assert c.execute("select count(*) from mail_log where account_id is not null").fetchone()[0] == 0                   # nothing was filled in
    c.close()
