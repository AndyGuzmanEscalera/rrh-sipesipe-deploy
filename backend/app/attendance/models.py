import uuid
from datetime import date, datetime, time
from sqlalchemy import String, Date, DateTime, Time, Integer, Boolean, CheckConstraint, Index, func, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class Parameters(Base):
    __tablename__ = 'attendance_parameters'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    morning_entry_tolerance: Mapped[int | None] = mapped_column(Integer)
    morning_exit_tolerance: Mapped[int | None] = mapped_column(Integer)
    afternoon_entry_tolerance: Mapped[int | None] = mapped_column(Integer)
    afternoon_exit_tolerance: Mapped[int | None] = mapped_column(Integer)
    minimum_return_interval: Mapped[int | None] = mapped_column(Integer)
    duplicate_window: Mapped[int | None] = mapped_column(Integer)
    exit_tolerance_semantics: Mapped[str | None] = mapped_column(String(50))
    updated_by_user_id_external: Mapped[uuid.UUID | None]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (CheckConstraint('valid_to IS NULL OR valid_to >= valid_from'),) + tuple(
        CheckConstraint(f'{key} BETWEEN 0 AND 86400') for key in (
            'morning_entry_tolerance','morning_exit_tolerance','afternoon_entry_tolerance',
            'afternoon_exit_tolerance','minimum_return_interval','duplicate_window'))


class Policy(Base):
    """RRHH evaluation scope only; not a personnel/contract master."""
    __tablename__ = 'attendance_policies'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    contract_type_id_external: Mapped[uuid.UUID] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(200))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    cutoff_day: Mapped[int | None] = mapped_column(Integer)
    period_semantics_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    population_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    employee_ids_external: Mapped[list] = mapped_column(JSONB, default=list)
    confirmed_by_user_id_external: Mapped[uuid.UUID | None]
    confirmation_reference: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (CheckConstraint('cutoff_day BETWEEN 1 AND 31'),
        CheckConstraint('valid_to IS NULL OR valid_to >= valid_from'),)


class SpecialSchedule(Base):
    """Jornada institucional exception for a specific date.

    RRHH owned: it only describes the working day of that date, never a
    personnel/contract master. An active row always wins over the individual
    report configuration (jornada temporal) for the same date.
    """
    __tablename__ = 'attendance_special_schedules'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    date: Mapped[date] = mapped_column(Date, index=True)
    reason: Mapped[str] = mapped_column(String(300))
    shift_type: Mapped[str] = mapped_column(String(20))
    entry_time: Mapped[time] = mapped_column(Time)
    exit_time: Mapped[time] = mapped_column(Time)
    second_entry_time: Mapped[time | None] = mapped_column(Time)
    second_exit_time: Mapped[time | None] = mapped_column(Time)
    entry_tolerance: Mapped[int | None] = mapped_column(Integer)
    exit_tolerance: Mapped[int | None] = mapped_column(Integer)
    second_entry_tolerance: Mapped[int | None] = mapped_column(Integer)
    second_exit_tolerance: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by_user_id_external: Mapped[uuid.UUID | None]
    updated_by_user_id_external: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    __table_args__ = (
        CheckConstraint("shift_type IN ('single','split')"),
        CheckConstraint('exit_time > entry_time'),
        CheckConstraint("(shift_type = 'single' AND second_entry_time IS NULL AND second_exit_time IS NULL) OR "
                        "(shift_type = 'split' AND second_entry_time IS NOT NULL AND second_exit_time IS NOT NULL)"),
        CheckConstraint("(second_entry_time IS NULL OR second_entry_time > exit_time) AND "
                        "(second_exit_time IS NULL OR second_exit_time > second_entry_time)"),
        *(CheckConstraint(f'{key} BETWEEN 0 AND 1440') for key in (
            'entry_tolerance', 'exit_tolerance', 'second_entry_tolerance',
            'second_exit_tolerance')),
    )


class SpecialScheduleShift(Base):
    __tablename__ = 'attendance_special_schedule_shifts'
    schedule_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('attendance_special_schedules.id', ondelete='CASCADE'), primary_key=True)
    shift_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class SpecialScheduleAudit(Base):
    """Immutable trail of every change over a special schedule."""
    __tablename__ = 'attendance_special_schedule_audits'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    schedule_id: Mapped[uuid.UUID] = mapped_column(index=True)
    action: Mapped[str] = mapped_column(String(30))
    actor_user_id_external: Mapped[uuid.UUID | None]
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MarkReview(Base):
    __tablename__ = 'attendance_mark_reviews'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    employee_id: Mapped[uuid.UUID]
    shift_id: Mapped[uuid.UUID]
    day: Mapped[date] = mapped_column(Date)
    decisions: Mapped[dict] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(String(300))
    actor_user_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index('ix_attendance_mark_reviews_scope', 'employee_id', 'shift_id', 'day', 'id'),)


class RecordActivation(Base):
    """Decision taken over an individual biometric mark.

    The RAW record is never modified: this table only states whether the mark
    takes part in the evaluation. The row is keyed by the mark identifier, so
    the decision survives re-importing or synchronizing the same mark.
    """
    __tablename__ = 'attendance_record_activations'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    record_id: Mapped[str] = mapped_column(
        String(64), ForeignKey('biometric_records.record_id', name='fk_record_activation_record',
                               ondelete='CASCADE'), index=True)
    __table_args__ = (UniqueConstraint('record_id', name='uq_record_activation_record'),)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(String(300))
    decided_by_user_id_external: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class ExitAuthorization(Base):
    """Autorización de ausencia parcial por hoja de salida.

    Independiente del turno usado en la consulta: se ancla al funcionario y a la
    fecha de asistencia, con el intervalo real autorizado.
    """
    __tablename__ = 'attendance_exit_authorizations'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    employee_id_external: Mapped[uuid.UUID] = mapped_column(index=True)
    attendance_date: Mapped[date] = mapped_column(Date, index=True)
    authorized_from: Mapped[datetime] = mapped_column(DateTime())
    authorized_to: Mapped[datetime] = mapped_column(DateTime())
    reason: Mapped[str] = mapped_column(String(500))
    reason_code: Mapped[str | None] = mapped_column(String(64))
    modality: Mapped[str] = mapped_column(String(10), default='hours')
    detail: Mapped[str | None] = mapped_column(String(500))
    sheet_number: Mapped[str | None] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by_user_id_external: Mapped[uuid.UUID | None]
    updated_by_user_id_external: Mapped[uuid.UUID | None]
    voided_by_user_id_external: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint('authorized_to > authorized_from', name='ck_exit_auth_range'),
    )


class MarkJustification(Base):
    __tablename__ = 'attendance_mark_justifications'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    starts_at: Mapped[datetime] = mapped_column(DateTime())
    ends_at: Mapped[datetime] = mapped_column(DateTime())
    reason: Mapped[str] = mapped_column(String(500))
    scope_type: Mapped[str] = mapped_column(String(20))
    scope_shift_ids: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by_user_id_external: Mapped[uuid.UUID | None]
    updated_by_user_id_external: Mapped[uuid.UUID | None]
    voided_by_user_id_external: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint('ends_at > starts_at', name='ck_mark_justification_range'),
        CheckConstraint(
            "scope_type IN ('all_active','shifts','employees')",
            name='ck_mark_justification_scope'),
        Index('ix_mark_justifications_active_interval', 'is_active', 'starts_at', 'ends_at'),
    )


class MarkJustificationEmployee(Base):
    __tablename__ = 'attendance_mark_justification_employees'
    justification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey('attendance_mark_justifications.id', ondelete='CASCADE'), primary_key=True)
    employee_id_external: Mapped[uuid.UUID] = mapped_column(primary_key=True, index=True)


class MarkJustificationAudit(Base):
    __tablename__ = 'attendance_mark_justification_audits'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    justification_id: Mapped[uuid.UUID] = mapped_column(index=True)
    action: Mapped[str] = mapped_column(String(30))
    actor_user_id_external: Mapped[uuid.UUID | None]
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkdayActivationAudit(Base):
    __tablename__ = 'attendance_workday_activation_audit'
    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[uuid.UUID]
    day: Mapped[date]
    is_active: Mapped[bool]
    reason: Mapped[str | None] = mapped_column(String(300))
    actor_user_id: Mapped[uuid.UUID]
    record_ids: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index('ix_attendance_workday_activation_scope', 'employee_id', 'day', 'id'),)


class BulkExportJob(Base):
    __tablename__ = 'attendance_bulk_export_jobs'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(30), default='pending', index=True)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    contract_filters: Mapped[list] = mapped_column(JSONB, default=list)
    employee_plan: Mapped[list] = mapped_column(JSONB, default=list)
    output_format: Mapped[str] = mapped_column(String(3), server_default='zip')
    total_employees: Mapped[int] = mapped_column(Integer, default=0)
    processed_count: Mapped[int] = mapped_column(Integer, default=0)
    generated_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    incidents: Mapped[list] = mapped_column(JSONB, default=list)
    zip_path: Mapped[str | None] = mapped_column(String(500))
    error_message: Mapped[str | None] = mapped_column(String(500))
    created_by_user_id_external: Mapped[uuid.UUID | None] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            'uq_bulk_export_active_user',
            'created_by_user_id_external',
            unique=True,
            postgresql_where=text("status IN ('pending','processing')"),
        ),
    )


class RecordActivationAudit(Base):
    """Immutable trail of every activation decision over a mark."""
    __tablename__ = 'attendance_record_activation_audits'
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    record_id: Mapped[str] = mapped_column(String(64), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(300))
    actor_user_id_external: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
