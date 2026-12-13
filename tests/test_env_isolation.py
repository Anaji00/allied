"""Tests never depend on the machine's .env: a production .env (APP_ENV=production, a real admin password, a real link key, an engineer list) must not leak into a test run."""
import subprocess
import sys
from pathlib import Path

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent


def test_the_test_run_is_never_in_production_mode_and_holds_no_real_secrets():
    assert settings.APP_ENV == "test" and settings.is_production is False
    assert settings.AUTH_DEV_BYPASS is True                                    # the suite's own switch; production refuses to start with it
    assert not (settings.QUICK_LINK_KEY or "").strip()
    assert not (settings.ENGINEER_APPROVERS or "").strip()
    assert settings.ADMIN_PASSWORD == type(settings).model_fields["ADMIN_PASSWORD"].default
    assert settings.SECRET_KEY == type(settings).model_fields["SECRET_KEY"].default


def test_a_production_environment_cannot_leak_into_a_new_test_process():
    """A fresh process that starts with APP_ENV=production and a link key in its environment still ends up in test mode once conftest has run."""
    code = ("import os; os.environ['APP_ENV']='production'; os.environ['QUICK_LINK_KEY']='leaked'; os.environ['ENGINEER_APPROVERS']='a@b.com'; os.environ['ADMIN_PASSWORD']='leaked-pass';"
            "import tests.conftest; from app.config import settings as s;"
            "print('RESULT', s.APP_ENV, s.is_production, bool(s.QUICK_LINK_KEY), bool(s.ENGINEER_APPROVERS), s.ADMIN_PASSWORD == 'leaked-pass')")
    out = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")]
    assert line, (out.stdout[-300:], out.stderr[-300:])
    assert line[0] == "RESULT test False False False False"
