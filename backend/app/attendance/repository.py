
from datetime import date,datetime,time
from sqlalchemy import select,or_,func
from pydantic import ValidationError
from app.attendance.models import Parameters,Policy,RecordActivation
from app.attendance.evaluation_models import EmployeeHeader, EvaluationParameters, RawMark
from app.core.identifiers import normalize_institutional_identifier, is_valid_institutional_identifier
from app.biometric.models import Record,Coverage

def applicable(model,day):
    return model.valid_from<=day,or_(
        model.valid_to.is_(None),
        model.valid_to>=day
    )

class AttendanceRepository:
    def __init__(self,db):
        self.db=db

    def parameters_on(self,day):
        rows=list(self.db.scalars(
            select(Parameters).where(*applicable(Parameters,day))
        ))
        row=rows[0] if len(rows)==1 else None

        if row is None:
            return None,None

        try:
            return EvaluationParameters(**{
                key:getattr(row,key)
                for key in EvaluationParameters.model_fields
            }),row
        except ValidationError:
            return None,row

    def report_parameters(self, dates):
        rows = tuple(self.db.scalars(
            select(Parameters).where(
                Parameters.valid_from <= dates[-1],
                or_(
                    Parameters.valid_to.is_(None),
                    Parameters.valid_to >= dates[0]
                )
            )
        ))

        result = {}

        for day in dates:
            candidates = [
                row for row in rows
                if row.valid_from <= day
                and (row.valid_to is None or day <= row.valid_to)
            ]

            if len(candidates) != 1:
                continue

            row = candidates[0]

            try:
                parameters = EvaluationParameters(**{
                    key: getattr(row, key)
                    for key in EvaluationParameters.model_fields
                })
            except ValidationError:
                continue

            result[day] = parameters, row.id

        return result

    def report_coverage(self, employee_id, start, end, document_number=None):
        """Dispositivos con marcaciones del CI en el periodo.

        La identidad es el CI: los vínculos y los UUID históricos
        no intervienen. Se ignoran los espacios exteriores del CI.
        """
        document = normalize_institutional_identifier(document_number)

        if not document:
            raise ValueError('The official has no institutional CI')

        devices=set(self.db.scalars(
            select(Record.device_id).where(
                func.trim(Record.biometric_user_id) == document,
                Record.date.between(start, end)
            ).distinct()
        ))

        if not devices:
            return devices, {}

        complete = {}

        for device, day in self.db.execute(
            select(Coverage.device_id, Coverage.date).where(
                Coverage.device_id.in_(devices),
                Coverage.date.between(start, end),
                Coverage.status == 'COMPLETE'
            )
        ):
            complete.setdefault(day, set()).add(device)

        return devices, complete

    def policy(self,contract_id,day):
        rows=list(self.db.scalars(
            select(Policy).where(
                Policy.contract_type_id_external==contract_id,
                *applicable(Policy,day)
            )
        ))

        return rows[0] if len(rows)==1 else None

    def record_activations(self,record_ids):
        """Decisiones de activacion registradas para las marcas indicadas."""

        if not record_ids:
            return {}

        rows=self.db.scalars(
            select(RecordActivation).where(
                RecordActivation.record_id.in_(tuple(record_ids))
            )
        )

        return {row.record_id:row for row in rows}

    def inactive_record_ids(self,record_ids):
        """Marcas desactivadas por el usuario: no participan en la evaluacion."""

        if not record_ids:
            return set()

        rows=self.db.scalars(
            select(RecordActivation.record_id).where(
                RecordActivation.record_id.in_(tuple(record_ids)),
                RecordActivation.is_active.is_(False)
            )
        )

        return set(rows)

    def records(self,employee_id,period,document_number=None):
        """Read RAW by institutional CI. The CI is the only valid identity.

        Every official is registered on the biometric devices with the same CI
        that Correspondencia holds, so the CI is the single criterion to find
        the marks. ``funcionario_id_external`` and the biometric links are not
        part of the search: they neither select nor exclude rows.

        Leading and trailing spaces in the stored biometric CI are ignored
        during comparison, without modifying the original RAW record.

        The marks of every device that shares the CI are returned, in
        chronological order. ``employee_id`` only identifies the official
        inside the report; it never filters.
        """
        document = normalize_institutional_identifier(document_number)

        if not document:
            raise ValueError('The official has no institutional CI')

        rows=self.db.scalars(
            select(Record).where(
                func.trim(Record.biometric_user_id) == document,
                Record.timestamp>=datetime.combine(
                    period.start_date,time.min
                ),
                Record.timestamp<datetime.combine(
                    period.end_exclusive,time.min
                )
            ).order_by(
                Record.timestamp,
                Record.record_id
            )
        )

        marks = tuple(
            RawMark(
                record_id=r.record_id,
                device_id=r.device_id,
                user_id=r.biometric_user_id,
                funcionario_id=employee_id,
                timestamp=r.timestamp,
                status=r.status_raw,
                punch=r.punch_raw,
                uid=r.uid_raw,
                source=r.source,
                source_file_name=r.source_file_name,
                import_batch_id=r.import_batch_id
            )
            for r in rows
        )
        from app.biometric.dedup import dedupe_report_rows

        activations = self.record_activations([mark.record_id for mark in marks])
        return dedupe_report_rows(marks, preserved_record_ids=frozenset(activations))

    def records_in_interval(self,employee_id,start,end,document_number=None):
        """RAW del CI dentro de un intervalo de horas (jornada de varios dias).

        El intervalo es cerrado en ambos extremos: una marcacion exactamente en
        la hora de inicio o en la de fin pertenece a la jornada.

        Se ignoran los espacios exteriores del CI almacenado.
        """
        document = normalize_institutional_identifier(document_number)

        if not document:
            raise ValueError('The official has no institutional CI')

        rows=self.db.scalars(
            select(Record).where(
                func.trim(Record.biometric_user_id) == document,
                Record.timestamp>=start,
                Record.timestamp<=end
            ).order_by(
                Record.timestamp,
                Record.record_id
            )
        )

        marks = tuple(
            RawMark(
                record_id=r.record_id,
                device_id=r.device_id,
                user_id=r.biometric_user_id,
                funcionario_id=employee_id,
                timestamp=r.timestamp,
                status=r.status_raw,
                punch=r.punch_raw,
                uid=r.uid_raw,
                source=r.source,
                source_file_name=r.source_file_name,
                import_batch_id=r.import_batch_id
            )
            for r in rows
        )
        from app.biometric.dedup import dedupe_report_rows

        activations = self.record_activations([mark.record_id for mark in marks])
        return dedupe_report_rows(marks, preserved_record_ids=frozenset(activations))

    def coverage(self,employee_id,day,today,document_number=None):
        """Cobertura del dia segun las marcaciones del CI.

        Los vínculos y los UUID históricos no intervienen en la cobertura.
        Sin marcaciones del CI ese dia no hay dispositivo que exigir.

        Se ignoran los espacios exteriores del CI almacenado.
        """
        document = normalize_institutional_identifier(document_number)

        if not document:
            raise ValueError('The official has no institutional CI')

        devices=set(self.db.scalars(
            select(Record.device_id).where(
                func.trim(Record.biometric_user_id) == document,
                Record.date==day
            ).distinct()
        ))

        if not devices:
            return None,()

        complete=set(self.db.scalars(
            select(Coverage.device_id).where(
                Coverage.device_id.in_(devices),
                Coverage.date==day,
                Coverage.status=='COMPLETE'
            )
        ))

        return (
            (True,())
            if day<today and devices<=complete
            else (None,('biometric_coverage',))
        )

def _contract_type_label(employee) -> str | None:
    contract = getattr(employee, 'contract_type', None)
    if contract is None:
        return None
    if hasattr(contract, 'value'):
        return str(contract.value)
    return str(contract)


def employee_header(employee):
    return EmployeeHeader(
        id=employee.id,
        full_name=f'{employee.first_name} {employee.last_name}',
        document_number=employee.document_number,
        unit_id=employee.unit_id,
        unit_name=employee.unit_name,
        position_id=employee.position_id,
        position_name=employee.position_name,
        contract_type_name=_contract_type_label(employee),
        is_active=getattr(employee, 'is_active', True),
    )