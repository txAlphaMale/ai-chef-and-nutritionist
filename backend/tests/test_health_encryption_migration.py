"""The encryption migration against a real old-schema database, in a
subprocess so it gets its own DATABASE_URL (the shared test engine is
already bound to a throwaway file)."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile

BACKEND = os.path.join(os.path.dirname(__file__), "..")


def _alembic(env, *args):
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True, check=True
    )


def test_old_plaintext_rows_are_encrypted_and_still_read_back():
    tmp = tempfile.mkdtemp(prefix="chef-mig-")
    db = os.path.join(tmp, "m.db")
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{db}",
        "SECRETS_KEY_FILE": os.path.join(tmp, "k"),
        "SECRETS_KEYRING_FILE": os.path.join(tmp, "r"),
    }
    _alembic(env, "upgrade", "b8f2d4c916a5")
    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO health_metric_entries (entry_date, weight_kg, ldl_mg_dl, blood_pressure_systolic, notes, source,"
        " created_at, updated_at) VALUES ('2026-01-05', 82.5, 131.0, 128, 'felt fine', 'manual',"
        " '2026-01-05 00:00:00', '2026-01-05 00:00:00')"
    )
    con.commit()
    con.close()

    _alembic(env, "upgrade", "head")

    con = sqlite3.connect(db)
    raw = con.execute("SELECT weight_kg, ldl_mg_dl, blood_pressure_systolic, notes, entry_date FROM health_metric_entries").fetchone()
    con.close()
    assert raw[4] == "2026-01-05", "entry_date stays plaintext"
    for value in raw[:4]:
        assert value not in ("82.5", "131.0", "128", "felt fine") and len(value) > 40, "stored as ciphertext"

    # Read back through the ORM, exactly as the app does.
    code = (
        "from app.database import SessionLocal; from app.models import HealthMetricEntry;"
        "s=SessionLocal(); e=s.query(HealthMetricEntry).first();"
        "print(e.weight_kg, e.ldl_mg_dl, e.blood_pressure_systolic, e.notes, e.uric_acid_mg_dl)"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "82.5 131.0 128 felt fine None"

    # Re-running is harmless.
    _alembic(env, "upgrade", "head")
