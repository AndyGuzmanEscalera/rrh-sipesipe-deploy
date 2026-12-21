"""Orchestrates the unchanged pure evaluator over local, date-effective inputs."""
import uuid
from bisect import bisect_right
from datetime import date,datetime,time,timedelta
from sqlalchemy import select
from app.attendance.models import MarkReview
from app.attendance.record_activations import inactive_workdays
from app.core.clock import local_now, local_today
from app.core.config import get_settings
from app.core.errors import problem
from app.attendance.repository import AttendanceRepository,employee_header
from app.attendance.periods import period_for
from app.attendance.day_detail import filter_detail_days
from app.attendance.evaluation import evaluate_day, period_summary, calendar_days
from app.attendance.coverage_pending import biometric_coverage_pending
from app.attendance.evaluation_timing import evaluation_day_closed
from app.core.identifiers import normalize_institutional_identifier, is_valid_institutional_identifier
from app.attendance.exit_authorizations import active_lists_by_date
from app.attendance.exit_authorization_eval import apply_exit_authorizations
from app.attendance.mark_justification_eval import apply_mark_justifications
from app.attendance.mark_justifications import active_for_employee
from app.shifts.employee_directory import active_shift_snapshot
from app.attendance.evaluation_models import EvaluationPeriod,IndividualReport,ShiftHeader,GenerationResult,EmployeeEvaluationSummary,DayStatus
from app.attendance import special_schedules
from app.shifts.repository import ShiftRepository, effective_parameters, resolve_evaluation_shift_id
from app.shift_roles.presentation import shift_role_info


def _schedule_shift_uuid(schedule):
    if schedule is None:
        return None
    try:
        return uuid.UUID(str(schedule.shift_id))
    except ValueError:
        return None


class AttendanceService:
    def __init__(self,db,client,today_fn=local_today,now_fn=local_now):
        self.db,self.client,self.today_fn,self.now_fn=db,client,today_fn,now_fn
        self.ordered_marks = get_settings().attendance_ordered_marks
        self.repository=AttendanceRepository(db)
        self.shifts=ShiftRepository(db)
        # Jornadas institucionales activas del periodo evaluado (prioridad global).
        self.specials={}

    def _apply_activation_states(self,marks):
        """Separa las marcas desactivadas por el usuario.

        La decision vive en RRHH y no toca el RAW: la marca desactivada se
        conserva y se muestra, pero no participa del calculo del dia.
        """
        marks=tuple(marks)
        inactive=self.repository.inactive_record_ids([mark.record_id for mark in marks])
        if not inactive:
            return marks,()
        active=tuple(mark for mark in marks if mark.record_id not in inactive)
        excluded=tuple(mark for mark in marks if mark.record_id in inactive)
        return active,excluded

    def _document_number(self,employee):
        """CI vigente del funcionario en Correspondencia.

        Es el unico criterio valido para encontrar sus marcaciones: si el
        funcionario no tiene CI no hay busqueda alternativa posible.
        """
        document = normalize_institutional_identifier(employee.document_number)
        if not is_valid_institutional_identifier(document):
            raise problem(
                'biometric_document_number_required',
                'El funcionario no tiene CI registrado en Correspondencia; '
                'sin CI no se pueden recuperar sus marcaciones biometricas.',
                422,
            )
        return document

    def context(self,contract_id,year,month):
        # Policy is effective in the selected nominal month; it must also cover
        # the whole resulting period. A transition within it stays unconfirmed.
        policy=self.repository.policy(contract_id,date(year,month,1))
        pending=[]
        period=None
        if policy is None or not policy.period_semantics_confirmed or policy.cutoff_day is None:
            pending.append('confirmed_contract_period_policy')
        else:
            start,end=period_for(year,month,policy.cutoff_day)
            period=EvaluationPeriod(start_date=start,end_exclusive=end)
            if policy.valid_from>start or (policy.valid_to and policy.valid_to<end-timedelta(days=1)):
                pending.append('confirmed_contract_period_semantics')
        if policy is None or not policy.population_confirmed:
            pending.append('employee_contract_assignment')
        return policy,period,pending

    def report(self,employee_id,contract_id,year,month,start_date=None,end_date=None):
        employee=self.client.get_employee(employee_id)
        header=employee_header(employee)
        document=self._document_number(employee)
        policy,period,pending=self.context(contract_id,year,month)
        if start_date is not None or end_date is not None:
            if (start_date is None or end_date is None or period is None or
                    not period.start_date<=start_date<=end_date<period.end_exclusive):
                raise problem('invalid_report_range','El rango debe estar dentro del período confirmado.',422)
            period=EvaluationPeriod(start_date=start_date,end_exclusive=end_date+timedelta(days=1))
        if policy:
            header=header.model_copy(update={'contract_type_id':contract_id,'contract_type_name':policy.name})
        if policy and policy.population_confirmed and str(employee_id) not in policy.employee_ids_external:
            raise problem('employee_contract_mismatch','Funcionario fuera del ámbito confirmado.',422)
        days=[]; revisions=[]; configured_shifts=()
        # Missing contract population/semantics never triggers evaluation on guessed dates.
        if period and not pending:
            all_marks=self.repository.records(employee_id,period,document)
            marks,excluded=self._apply_activation_states(all_marks)
            by_day={}
            for mark in marks:
                by_day.setdefault(mark.timestamp.date(),[]).append(mark)
            all_by_day={}
            for mark in all_marks:
                all_by_day.setdefault(mark.timestamp.date(),[]).append(mark)
            excluded_by_day={}
            for mark in excluded:
                excluded_by_day.setdefault(mark.timestamp.date(),[]).append(mark.record_id)
            day=period.start_date
            period_dates=[period.start_date+timedelta(days=i)
                          for i in range((period.end_exclusive-period.start_date).days)]
            schedules, configured_shifts = self.shifts.evaluation_report_schedules(
                employee_id, period_dates)
            role_meta = self.shifts.last_shift_role_meta
            shift_ids_by_date = {
                day: _schedule_shift_uuid(schedules[day][0]) for day in period_dates}
            self.specials = special_schedules.active_by_date(
                self.db, period_dates, shift_ids_by_date=shift_ids_by_date)
            mark_shift_snapshot = active_shift_snapshot(self.db)
            mark_justifications = active_for_employee(
                self.db, employee_id, period.start_date,
                period.end_exclusive - timedelta(days=1), mark_shift_snapshot)
            # La cobertura se resuelve una vez por periodo con los dispositivos
            # del CI: un dia sin marcaciones no es un problema de configuracion.
            devices,complete=self.repository.report_coverage(
                employee_id,period.start_date,period.end_exclusive-timedelta(days=1),document)
            today = self.today_fn()
            now = self.now_fn()
            auths = active_lists_by_date(
                self.db, employee_id, period.start_date, period.end_exclusive - timedelta(days=1))
            disabled_days = inactive_workdays(self.db, employee_id, period.start_date,
                                             period.end_exclusive - timedelta(days=1))
            while day < period.end_exclusive:
                parameters,revision=self.repository.parameters_on(day)
                if revision: revisions.append(revision)
                schedule,issues=schedules[day]
                special=self.specials.get(day)
                if special is not None:
                    # La jornada institucional activa tiene prioridad global
                    # sobre la configuracion individual de ese dia.
                    schedule=special_schedules.build_day_schedule(special,day)
                    parameters=special_schedules.evaluation_parameters(special,parameters)
                    issues=()
                else:
                    parameters=effective_parameters(schedule,parameters)
                closed = evaluation_day_closed(day, schedule, today, now)
                devices_complete = bool(devices) and devices <= complete.get(day, set())
                if closed and devices_complete:
                    coverage_flag = True
                elif not closed:
                    coverage_flag = None
                else:
                    coverage_flag = False
                day_authorizations = list(auths.get(day, ()) or ())
                if schedule and schedule.cross_day and schedule.events:
                    following = auths.get(day + timedelta(days=1), ())
                    last_expected = schedule.events[-1].expected_at
                    day_authorizations = list({row.id: row for row in (
                        *day_authorizations,
                        *(row for row in following if row.authorized_from <= last_expected),
                    )}.values())
                result = evaluate_day(
                    employee_id, day, schedule, parameters,
                    () if day in disabled_days else by_day.get(day, ()), coverage_flag, now,
                    ordered_marks=self.ordered_marks,
                    authorized_intervals=tuple((row.authorized_from, row.authorized_to)
                                               for row in day_authorizations))
                day_marks = () if day in disabled_days else by_day.get(day, ())
                if biometric_coverage_pending(
                    coverage_flag=coverage_flag,
                    devices=devices,
                    closed=closed,
                    result=result,
                    has_marks=bool(day_marks),
                ):
                    requirements = ('biometric_coverage',)
                else:
                    requirements = ()
                all_issues=tuple(dict.fromkeys((*result.pending_configuration,*issues,*requirements)))
                result=result.model_copy(update={'pending_configuration':all_issues,
                    'parameters_snapshot':parameters,'parameters_revision_id':revision.id if revision else None,
                    'special_schedule':special_schedules.schedule_info(special) if special is not None else None,
                    'shift_role': shift_role_info(role_meta.get(day)),
                    # El RAW se conserva completo: la marca desactivada sigue
                    # visible, aunque no participa del calculo del dia.
                    'original_records':tuple(all_by_day.get(day,())),
                    'workday_marks_active': day not in disabled_days,
                    'excluded_record_ids': tuple(mark.record_id for mark in all_by_day.get(day, ()))
                    if day in disabled_days else tuple(excluded_by_day.get(day,()))})
                result=apply_exit_authorizations(
                    result, day_authorizations, authorization_aware=True)
                result=apply_mark_justifications(result,mark_justifications.get(day))
                pending.extend(all_issues)
                days.append(result)
                day+=timedelta(days=1)
        unique_revisions={r.id:r for r in revisions}
        # A single top-level parameter snapshot cannot represent several revisions.
        top_parameters=effective_parameters(None,self.repository.parameters_on(period.start_date)[0]) if period and len(unique_revisions)==1 else None
        today = self.today_fn()
        detail = filter_detail_days(tuple(days), today)
        report=IndividualReport(ready=bool(detail) and not pending,employee=header,period=period,
            period_confirmed=period is not None and 'confirmed_contract_period_semantics' not in pending,
            parameters=top_parameters,parameters_updated_at=next(iter(unique_revisions.values())).updated_at if len(unique_revisions)==1 else None,
            configured_shift_names=configured_shifts,
            shifts=tuple(ShiftHeader(id=key,name=name) for key,name in dict.fromkeys(
                (d.schedule.shift_id,d.schedule.name) for d in detail if d.schedule)),
            biometric_coverage='confirmed' if detail and all(d.coverage is True for d in detail) else 'unknown',
            pending_configuration=tuple(dict.fromkeys(pending)),days=detail,calendar=calendar_days(detail),
            summary=period_summary(detail) if detail else None)
        return report

    def report_range(self, employee_id, start, end, *, shift_id=None, employee=None):
        if not start or not end or not start <= end < date.max or (end - start).days > 366:
            raise problem('invalid_report_range', 'Seleccione un rango válido de hasta 367 días.', 422)
        employee = employee if employee is not None else self.client.get_employee(employee_id)
        header = employee_header(employee)
        document = self._document_number(employee)
        period = EvaluationPeriod(start_date=start, end_exclusive=end + timedelta(days=1))
        dates = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        effective_shift = resolve_evaluation_shift_id(self.db, employee_id, shift_id)
        if effective_shift is not None and (start == date.min or end.year == date.max.year):
            raise problem('invalid_report_range', 'Seleccione fechas entre los años 1901 y 9998.', 422)
        surrounding = ([start - timedelta(days=1), *dates, period.end_exclusive]
                         if effective_shift is not None else dates)
        schedules, configured_shifts = self.shifts.evaluation_report_schedules(
            employee_id, dates, shift_id=effective_shift, surrounding=surrounding)
        role_meta = self.shifts.last_shift_role_meta
        shift_ids_by_date = {day: _schedule_shift_uuid(schedules[day][0]) for day in surrounding}
        self.specials = special_schedules.active_by_date(
            self.db, surrounding, shift_ids_by_date=shift_ids_by_date)
        mark_shift_snapshot = active_shift_snapshot(self.db)
        mark_justifications = active_for_employee(
            self.db, employee_id, start, end, mark_shift_snapshot)
        if effective_shift is not None:
            for day, special in self.specials.items():
                schedules[day] = special_schedules.build_day_schedule(special, day), ()
            boundaries = []
            for previous, current in zip(surrounding, surrounding[1:]):
                boundary = datetime.combine(current, time.min)
                prior, _ = schedules[previous]
                following, _ = schedules[current]
                if prior and prior.cross_day:
                    last = prior.events[-1]
                    boundary = last.window_end
                    if self.ordered_marks:
                        boundary = datetime.combine(current + timedelta(days=1), time.min)
                    if following and following.events:
                        first = following.events[0]
                        midpoint = last.expected_at + max(first.expected_at - last.expected_at, timedelta()) / 2
                        next_cutoff = (max(last.expected_at, first.window_start)
                                       if self.ordered_marks else first.expected_at)
                        boundary = min(boundary, midpoint, next_cutoff)
                    boundary = max(boundary, datetime.combine(current, time.min))
                boundaries.append(boundary)
        else:
            boundaries = None
        query_period = period
        if boundaries and boundaries[-1] > datetime.combine(period.end_exclusive, time.min):
            query_period = EvaluationPeriod(start_date=start, end_exclusive=period.end_exclusive + timedelta(days=1))
        all_marks = self.repository.records(employee_id, query_period, document)
        def workday(record):
            if boundaries is None:
                return record.timestamp.date()
            index = bisect_right(boundaries, record.timestamp) - 1
            return dates[index] if 0 <= index < len(dates) else None

        _, excluded = self._apply_activation_states(all_marks)
        inactive = {record.record_id for record in excluded}
        all_by_day = {}
        for record in all_marks:
            all_by_day.setdefault(workday(record), []).append(record)
        reviews = {}
        if effective_shift is not None:
            for review in self.db.scalars(select(MarkReview).where(
                MarkReview.employee_id == employee_id, MarkReview.shift_id == effective_shift,
                MarkReview.day.between(start, end),
            ).distinct(MarkReview.day).order_by(MarkReview.day, MarkReview.id.desc())):
                reviews[review.day] = review.decisions
        parameters = self.repository.report_parameters(dates)
        devices, complete = self.repository.report_coverage(
            employee_id, start, query_period.end_exclusive - timedelta(days=1), document)
        today = self.today_fn()
        now = self.now_fn()
        auth_end = query_period.end_exclusive - timedelta(days=1)
        auths = active_lists_by_date(self.db, employee_id, start, auth_end)
        disabled_days = inactive_workdays(self.db, employee_id, start, end)
        days = []
        pending = {}
        for day in dates:
            schedule, issues = schedules[day]
            values, revision = parameters.get(day, (None, None))
            special = self.specials.get(day)
            if special is not None:
                # La jornada institucional activa tiene prioridad global sobre
                # el turno configurado para esa fecha.
                schedule = special_schedules.build_day_schedule(special, day)
                values = special_schedules.evaluation_parameters(special, values)
                issues = ()
            else:
                values = effective_parameters(schedule, values)
            coverage_end = (
                schedule.events[-1].expected_at.date()
                if schedule and schedule.events else day)
            devices_complete = bool(devices) and all(
                devices <= complete.get(day + timedelta(days=offset), set())
                for offset in range((coverage_end - day).days + 1))
            closed = evaluation_day_closed(day, schedule, today, now)
            if closed and devices_complete:
                coverage_flag = True
            elif not closed:
                coverage_flag = None
            else:
                coverage_flag = False
            decisions = reviews.get(day, {})
            original = all_by_day.get(day, ())
            active = tuple(mark for mark in original
                           if day not in disabled_days and decisions.get(mark.record_id) != 'inactive'
                           and (mark.record_id in decisions or mark.record_id not in inactive))
            used = {mark.record_id for mark in active}
            day_authorizations = auths.get(day, ())
            if schedule and schedule.cross_day and schedule.events:
                following = auths.get(day + timedelta(days=1), ())
                last_expected = schedule.events[-1].expected_at
                day_authorizations = list({row.id: row for row in (
                    *day_authorizations, *(row for row in following if row.authorized_from <= last_expected)
                )}.values())
            result = evaluate_day(
                employee_id, day, schedule, values, active, coverage_flag, now,
                allow_span=boundaries is not None, manual=decisions, ordered_marks=self.ordered_marks,
                authorized_intervals=tuple((row.authorized_from, row.authorized_to)
                                           for row in day_authorizations))
            requirements = (
                ('biometric_coverage',)
                if biometric_coverage_pending(
                    coverage_flag=coverage_flag,
                    devices=devices,
                    closed=closed,
                    result=result,
                    has_marks=bool(active),
                )
                else ()
            )
            all_issues = tuple(dict.fromkeys((*result.pending_configuration, *issues, *requirements)))
            pending.update(dict.fromkeys(all_issues))
            result = result.model_copy(update={'pending_configuration': all_issues,
                'parameters_snapshot': values, 'parameters_revision_id': revision,
                'special_schedule': special_schedules.schedule_info(special) if special is not None else None,
                'shift_role': shift_role_info(role_meta.get(day)),
                # El RAW se conserva completo: la marca desactivada sigue
                # visible, aunque no participa del calculo del dia.
                'original_records': tuple(original),
                'manual_decisions': decisions,
                'workday_marks_active': day not in disabled_days,
                'excluded_record_ids': tuple(mark.record_id for mark in original if mark.record_id not in used)})
            days.append(apply_mark_justifications(
                apply_exit_authorizations(result, day_authorizations, authorization_aware=True),
                mark_justifications.get(day)))
        today = self.today_fn()
        detail = filter_detail_days(tuple(days), today)
        working = [day.schedule for day in detail if day.schedule and day.schedule.events]
        single_shift = bool(working) and all(len(schedule.events) == 2 for schedule in working)
        return IndividualReport(ready=not pending, single_shift=single_shift, employee=header, period=period, period_confirmed=True,
            configured_shift_names=configured_shifts,
            shifts=tuple(ShiftHeader(id=key, name=name) for key, name in dict.fromkeys(
                (day.schedule.shift_id, day.schedule.name) for day in detail if day.schedule and day.schedule.events)),
            biometric_coverage='confirmed' if detail and all(day.coverage is True for day in detail) else 'unknown',
            pending_configuration=tuple(pending), days=detail, calendar=calendar_days(detail), summary=period_summary(detail))

    def generate(self,contract_id,year,month):
        policy,period,pending=self.context(contract_id,year,month)
        results=[]
        if policy and policy.population_confirmed and not pending:
            for employee_id in policy.employee_ids_external:
                report=self.report(uuid.UUID(employee_id),contract_id,year,month)
                status=(DayStatus.NO_DATA if report.summary is None or report.summary.days_evaluated==0 else
                    DayStatus.ANOMALY if report.summary.anomaly_days else
                    DayStatus.OBSERVATION if report.summary.observation_days else DayStatus.NORMAL)
                results.append(EmployeeEvaluationSummary(employee=report.employee,ready=report.ready,
                    summary=report.summary,pending_configuration=report.pending_configuration,shifts=report.shifts,status=status))
                pending.extend(report.pending_configuration)
        return GenerationResult(ready=period is not None and not pending and all(r.ready for r in results),
            contract_type_id=contract_id,year=year,month=month,period=period,
            period_confirmed=period is not None and 'confirmed_contract_period_semantics' not in pending,
            pending_configuration=tuple(dict.fromkeys(pending)),employees=tuple(results),
            total_employees=len(policy.employee_ids_external) if policy and policy.population_confirmed else None,
            message='Evaluación desde PostgreSQL RRHH; revise dependencias y políticas pendientes.')
