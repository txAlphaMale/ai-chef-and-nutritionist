"""encrypt health metric columns; add extra lab metrics and fasting flag

Revision ID: c3a9e7b5d1f2
Revises: b8f2d4c916a5
Create Date: 2026-11-30 00:00:00.000000

Two changes in one table rebuild (SQLite recreates the table for a type
change, so doing them together avoids a second pass):

1. Every result column becomes TEXT holding a Fernet token
   (app/models/encrypted_types.py), and existing rows are encrypted in
   place. entry_date, household_member_id, lpa_unit and source stay
   plaintext.
2. Seventeen new nullable columns (extra lab metrics + fasting flag).

Safe to re-run: a value that already decrypts is left alone. BACK UP FIRST
(Settings > Backup & Data) -- this rewrites the health table.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3a9e7b5d1f2"
down_revision: Union[str, None] = "b8f2d4c916a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "health_metric_entries"
EXISTING_VALUE_COLUMNS = [
    "weight_kg", "bmi", "steps", "ldl_mg_dl", "hdl_mg_dl", "total_cholesterol_mg_dl", "triglycerides_mg_dl",
    "blood_pressure_systolic", "blood_pressure_diastolic", "blood_glucose_mg_dl", "apob_mg_dl", "lpa_value",
    "hba1c_percent", "waist_cm", "notes",
]
NEW_COLUMNS = [
    "non_hdl_mg_dl", "fasting_insulin_uiu_ml", "uric_acid_mg_dl", "alt_u_l", "ast_u_l", "hscrp_mg_l",
    "creatinine_mg_dl", "egfr_ml_min", "ferritin_ng_ml", "vitamin_d_ng_ml", "b12_pg_ml", "folate_ng_ml",
    "tsh_miu_l", "ttg_iga_u_ml", "sodium_mmol_l", "potassium_mmol_l", "fasting",
]


def _already_encrypted(secrets_crypto, value: str) -> bool:
    try:
        secrets_crypto.decrypt(value)
        return True
    except Exception:
        return False


def upgrade() -> None:
    from app.services import secrets_crypto

    with op.batch_alter_table(TABLE) as batch:
        for col in EXISTING_VALUE_COLUMNS:
            batch.alter_column(col, existing_nullable=True, type_=sa.Text())
        for col in NEW_COLUMNS:
            batch.add_column(sa.Column(col, sa.Text(), nullable=True))

    bind = op.get_bind()
    cols = ", ".join(EXISTING_VALUE_COLUMNS)
    rows = bind.execute(sa.text(f"SELECT id, {cols} FROM {TABLE}")).fetchall()
    for row in rows:
        updates = {}
        for name, value in zip(EXISTING_VALUE_COLUMNS, row[1:], strict=True):
            if value is None or value == "":
                continue
            text = str(value)
            if _already_encrypted(secrets_crypto, text):
                continue
            updates[name] = secrets_crypto.encrypt(text)
        if updates:
            sets = ", ".join(f"{k} = :{k}" for k in updates)
            bind.execute(sa.text(f"UPDATE {TABLE} SET {sets} WHERE id = :_id"), {**updates, "_id": row[0]})


def downgrade() -> None:
    from app.services import secrets_crypto

    bind = op.get_bind()
    cols = ", ".join(EXISTING_VALUE_COLUMNS)
    for row in bind.execute(sa.text(f"SELECT id, {cols} FROM {TABLE}")).fetchall():
        updates = {}
        for name, value in zip(EXISTING_VALUE_COLUMNS, row[1:], strict=True):
            if value is None or value == "":
                continue
            updates[name] = secrets_crypto.decrypt_or_legacy(str(value))
        if updates:
            sets = ", ".join(f"{k} = :{k}" for k in updates)
            bind.execute(sa.text(f"UPDATE {TABLE} SET {sets} WHERE id = :_id"), {**updates, "_id": row[0]})
    with op.batch_alter_table(TABLE) as batch:
        for col in NEW_COLUMNS:
            batch.drop_column(col)
        for col in EXISTING_VALUE_COLUMNS:
            if col == "notes":
                continue
            kind = sa.Integer() if col in ("steps", "blood_pressure_systolic", "blood_pressure_diastolic") else sa.Float()
            batch.alter_column(col, existing_nullable=True, type_=kind)
