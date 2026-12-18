"""Consultas de agregación seguras para auditoría P0 (PostgreSQL / psycopg 3)."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.biometric.models import Record


def count_grouped_by(session: Session, bucket_expr, *, order: bool = False) -> dict[str, int]:
    """Una sola expresión en SELECT y GROUP BY (evita parámetros distintos en to_char)."""
    bucket = bucket_expr.label('bucket')
    stmt = select(bucket, func.count()).group_by(bucket)
    if order:
        stmt = stmt.order_by(bucket)
    rows = session.execute(stmt).all()
    return {str(key): int(count) for key, count in rows if key is not None}


def record_distribution(session: Session) -> dict[str, dict[str, int]]:
    month_expr = func.to_char(func.date_trunc('month', Record.timestamp), 'YYYY-MM')
    year_expr = func.to_char(Record.timestamp, 'YYYY')
    return {
        'by_origin': count_grouped_by(session, Record.source),
        'by_device': count_grouped_by(session, Record.device_id),
        'by_month': count_grouped_by(session, month_expr, order=True),
        'by_year': count_grouped_by(session, year_expr, order=True),
    }