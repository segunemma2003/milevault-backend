"""The Celery worker imports only app.models + tasks (not the routers): every relationship must still resolve."""
import subprocess
import sys


def test_models_configure_without_routers():
    code = ("import app.models\nfrom sqlalchemy.orm import configure_mappers\nconfigure_mappers()\nprint('ok')")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"DATABASE_URL": "sqlite://", "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-800:]
