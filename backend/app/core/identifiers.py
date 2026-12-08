"""Identificadores institucionales (C.I. / user_id biométrico) como texto.

Solo se recortan espacios, tabulaciones y saltos de línea en los extremos.
No se alteran ceros iniciales, guiones, letras ni espacios internos.
"""
from __future__ import annotations


def normalize_institutional_identifier(value: str | None) -> str:
    if value is None:
        return ''
    return value.strip()


def is_valid_institutional_identifier(value: str | None) -> bool:
    return bool(normalize_institutional_identifier(value))