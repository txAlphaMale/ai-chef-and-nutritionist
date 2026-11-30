"""Column types that keep a value Fernet-encrypted in the database.

Used for health data (lab results, weight, notes): a copy of the SQLite
file, or a backup archive opened WITHOUT its secrets.key, shows only
ciphertext. Honest limits, so nobody over-trusts this:

- The key lives on the same volume as the database (secrets.key), and the
  backup archive includes it (see backup_service) so a restore works. This
  protects the data from anything that obtains the .db file alone -- a
  stray copy, a file-level leak, a database viewer -- not from someone with
  the whole data volume or a full backup.
- Encrypted columns cannot be filtered, sorted or aggregated in SQL. That is
  by design here: health values are only ever read into Python (trends,
  overview, planner context). `entry_date`, the member id and `source`
  stay plaintext so ordering and per-member lookups still work.

Reading is tolerant of values written before encryption (a plain "130.0" or
a REAL), so a partially migrated database keeps working; the migration
(c3a9e7b5d1f2) encrypts what it finds. A value that is neither a valid
token nor a number raises instead of silently becoming None -- a key that
is out of sync with the database should be loud, not a blank chart.
"""

from __future__ import annotations

from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.services import secrets_crypto


class _EncryptedBase(TypeDecorator):
    impl = Text
    cache_ok = True

    def _plain(self, value):
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return value
        text = secrets_crypto.decrypt_or_legacy(value)
        return text

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return secrets_crypto.encrypt(self._to_text(value))

    def _to_text(self, value) -> str:
        return str(value)


class EncryptedFloat(_EncryptedBase):
    cache_ok = True

    def process_result_value(self, value, dialect):
        plain = self._plain(value)
        if plain is None or plain == "":
            return None
        try:
            return float(plain)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "A stored health value could not be decrypted. secrets.key may not match this database "
                "(restored from a different backup?)."
            ) from exc


class EncryptedInt(_EncryptedBase):
    cache_ok = True

    def process_result_value(self, value, dialect):
        plain = self._plain(value)
        if plain is None or plain == "":
            return None
        try:
            return int(float(plain))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "A stored health value could not be decrypted. secrets.key may not match this database "
                "(restored from a different backup?)."
            ) from exc


class EncryptedText(_EncryptedBase):
    cache_ok = True

    def process_result_value(self, value, dialect):
        plain = self._plain(value)
        return None if plain is None else str(plain)
