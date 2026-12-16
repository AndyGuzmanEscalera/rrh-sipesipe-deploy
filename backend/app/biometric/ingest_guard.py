"""Bloqueo operativo de ingesta biométrica (saneamiento / mantenimiento)."""
from app.core.config import get_settings
from app.core.errors import problem

FREEZE_CODE = 'biometric_ingest_frozen'
FREEZE_MESSAGE = (
    'La ingesta de marcaciones está suspendida temporalmente. '
    'Reintente cuando finalice el mantenimiento.'
)


def ingest_frozen() -> bool:
    return bool(get_settings().biometric_ingest_frozen)


def assert_ingest_allowed() -> None:
    if ingest_frozen():
        raise problem(FREEZE_CODE, FREEZE_MESSAGE, 503)