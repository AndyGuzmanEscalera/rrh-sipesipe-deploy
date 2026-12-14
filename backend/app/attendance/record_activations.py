"""Activacion y desactivacion de marcaciones individuales.

El registro RAW nunca se modifica: la decision vive en RRHH, en una estructura
propia ligada al identificador de la marca. Gracias a esa clave, la decision se
conserva cuando la misma marca vuelve a importarse o a sincronizarse.
"""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app.core.errors import problem
from app.attendance.models import RecordActivation, RecordActivationAudit, WorkdayActivationAudit


def inactive_workdays(db, employee_id, start, end):
    audit = WorkdayActivationAudit
    latest = db.scalars(select(audit).where(
        audit.employee_id == employee_id, audit.day.between(start, end)
    ).distinct(audit.day).order_by(audit.day, audit.id.desc()))
    return {row.day for row in latest if not row.is_active}


def record_activation_states(db, record_ids=()):
    """Estado de activacion por marca: {record_id: {is_active, reason, updated_at}}."""
    query = select(RecordActivation)
    if record_ids:
        query = query.where(RecordActivation.record_id.in_(tuple(record_ids)))
    return {
        row.record_id: {
            'is_active': row.is_active,
            'reason': row.reason,
            'updated_at': row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in db.scalars(query)
    }


def set_record_activation_state(db, record_id, is_active, reason, actor_id):
    """Registra la decision de activar o desactivar una marca."""
    row = db.scalar(select(RecordActivation).where(RecordActivation.record_id == record_id))
    if row is None:
        row = RecordActivation(record_id=record_id, is_active=is_active, reason=reason,
                               decided_by_user_id_external=actor_id)
        db.add(row)
    else:
        row.is_active = is_active
        row.reason = reason
        row.decided_by_user_id_external = actor_id
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise problem('record_not_found', 'La marcación no existe.', 404)
    db.add(RecordActivationAudit(record_id=record_id, is_active=is_active, reason=reason,
                                 actor_user_id_external=actor_id))
    db.commit()
    return {'record_id': record_id, 'is_active': is_active, 'reason': reason,
            'updated_at': row.updated_at.isoformat() if row.updated_at else None}


def activation_history(db, record_id):
    rows = db.scalars(select(RecordActivationAudit).where(RecordActivationAudit.record_id == record_id)
                      .order_by(RecordActivationAudit.created_at.desc()))
    return [{'is_active': row.is_active, 'reason': row.reason,
             'actor_user_id_external': str(row.actor_user_id_external) if row.actor_user_id_external else None,
             'created_at': row.created_at.isoformat() if row.created_at else None} for row in rows]
