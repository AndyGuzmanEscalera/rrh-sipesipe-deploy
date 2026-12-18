"""Normalización de fecha/hora de dispositivos biométricos (sin zona horaria)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# yyyy-MM-dd HH:mm:ss (formato canónico interno)
_CANONICAL_PATTERN = re.compile(
    r'^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.0+)?$'
)
_SLASH_YMD_PATTERN = re.compile(
    r'^(\d{4})/(\d{2})/(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?(?:\.0+)?$'
)


@dataclass(frozen=True)
class ParsedDeviceTimestamp:
    value: datetime
    canonical: str  # YYYY-MM-DD HH:mm:ss


class TimestampParseError(ValueError):
    """Marca temporal ilegible o fuera de rango; no se inventan valores."""


def _clean_text(value: str) -> str:
    text = value.strip().replace('\ufeff', '')
    if not text:
        raise TimestampParseError('Fecha y hora vacías.')
    if re.search(r'[Zz]$|[+-]\d{2}:?\d{2}$', text):
        raise TimestampParseError('La hora del dispositivo no debe incluir zona horaria.')
    text = text.replace('T', ' ')
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'\.0+(?=\s|$)', '', text)
    return text


def _components_from_match(match: re.Match[str]) -> tuple[int, int, int, int, int, int]:
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3))
    hour = int(match.group(4))
    minute = int(match.group(5))
    second = int(match.group(6) or 0)
    if hour < 0 or minute < 0 or second < 0:
        raise TimestampParseError('Hora negativa no válida.')
    if hour > 23:
        raise TimestampParseError('Hora fuera de rango (0-23).')
    if minute > 59 or second > 59:
        raise TimestampParseError('Minutos o segundos fuera de rango (0-59).')
    if month < 1 or month > 12:
        raise TimestampParseError('Mes fuera de rango (1-12).')
    if day < 1 or day > 31:
        raise TimestampParseError('Día fuera de rango (1-31).')
    try:
        parsed = datetime(year, month, day, hour, minute, second)
    except ValueError as exc:
        raise TimestampParseError('Fecha imposible en el calendario.') from exc
    if (parsed.year, parsed.month, parsed.day, parsed.hour, parsed.minute, parsed.second) != (
        year, month, day, hour, minute, second,
    ):
        raise TimestampParseError('Fecha imposible en el calendario.')
    if parsed.microsecond:
        parsed = parsed.replace(microsecond=0)
    return year, month, day, hour, minute, second


def parse_device_timestamp(value: Any) -> ParsedDeviceTimestamp:
    """Interpreta y normaliza marcas de reloj biométrico a hora local con segundos."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            raise TimestampParseError('La hora del dispositivo no debe incluir zona horaria.')
        parsed = value.replace(microsecond=0)
        canonical = parsed.strftime('%Y-%m-%d %H:%M:%S')
        return ParsedDeviceTimestamp(parsed, canonical)
    if not isinstance(value, str):
        raise TimestampParseError('Se esperaba texto o fecha/hora sin zona.')
    text = _clean_text(value)
    match = _CANONICAL_PATTERN.match(text) or _SLASH_YMD_PATTERN.match(text)
    if match is None:
        if re.match(r'^\d{1,2}/\d{1,2}/\d{4}', text):
            raise TimestampParseError(
                'Formato dd/mm/aaaa no admitido; use yyyy-MM-dd HH:mm:ss o yyyy-MM-dd HH:mm.'
            )
        raise TimestampParseError(
            'Formato no reconocido; use yyyy-MM-dd HH:mm:ss, yyyy-MM-dd HH:mm o yyyy/MM/dd HH:mm:ss.'
        )
    _components_from_match(match)
    parsed = datetime(
        int(match.group(1)),
        int(match.group(2)),
        int(match.group(3)),
        int(match.group(4)),
        int(match.group(5)),
        int(match.group(6) or 0),
    )
    canonical = parsed.strftime('%Y-%m-%d %H:%M:%S')
    return ParsedDeviceTimestamp(parsed, canonical)