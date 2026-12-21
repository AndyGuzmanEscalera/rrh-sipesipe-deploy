"""Bloqueos transaccionales por marcación lógica (CI + segundo), sin NUL en texto."""
from __future__ import annotations

import hashlib
from datetime import datetime

from app.biometric.dedup import normalize_biometric_user_id


def ingest_advisory_lock_keys(user_id: str, stamp: datetime) -> tuple[int, int]:
    """Par determinista para ``pg_advisory_xact_lock(int, int)`` (compatible con psycopg 3)."""
    user = normalize_biometric_user_id(user_id)
    payload = f'biometric-ingest-v1|{user}|{stamp.isoformat()}'
    digest = hashlib.sha256(payload.encode('utf-8')).digest()
    return (
        int.from_bytes(digest[0:4], 'big', signed=True),
        int.from_bytes(digest[4:8], 'big', signed=True),
    )