"""Orchestrates the unchanged pure evaluator over local, date-effective inputs."""
import uuid
from datetime import date,datetime,time,timedelta
from app.core.clock import local_now, local_today
from app.core.errors import problem
from app.attendance.repository import AttendanceRepository,employee_header
from app.attendance.periods import period_for
from app.attendance.evaluation import evaluate_day,period_summary,calendar_days
from app.attendance.evaluation_models import EvaluationPeriod,IndividualReport,ShiftHeader,GenerationResult,EmployeeEvaluationSummary,DayStatus,EvaluationParameters,DaySchedule,ExpectedEvent,EventKind
from app.attendance import special_schedules
from app.shifts.repository import ShiftRepository


class AttendanceService:
    def __init__(self,db,client,today_fn=local_today,now_fn=local_now):
        self.db,self.client,self.today_fn,self.now_fn=db,client,today_fn,now_fn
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
        document=(employee.document_number or '').strip()
        if not document:
            raise problem('biometric_document_number_required',
                'El funcionario no tiene CI registrado en Correspondencia; '
                'sin CI no se pueden recuperar sus marcaciones biometricas.',422)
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
        days=[]; revisions=[]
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
            self.specials=special_schedules.active_by_date(self.db,period_dates)
            # La cobertura se resuelve una vez por periodo con los dispositivos
            # del CI: un dia sin marcaciones no es un problema de configuracion.
            devices,complete=self.repository.report_coverage(
                employee_id,period.start_date,period.end_exclusive-timedelta(days=1),document)
            today=self.today_fn()
            while day<period.end_exclusive:
                parameters,revision=self.repository.parameters_on(day)
                if revision: revisions.append(revision)
                schedule,issues=self.shifts.schedule(employee_id,day)
                special=self.specials.get(day)
                if special is not None:
                    # La jornada institucional activa tiene prioridad global
                    # sobre la configuracion individual de ese dia.
                    schedule=special_schedules.build_day_schedule(special,day)
                    parameters=special_schedules.evaluation_parameters(special,parameters)
                    issues=()
                covered=bool(devices) and day<today and devices<=complete.get(day,set())
                result=evaluate_day(employee_id,day,schedule,parameters,by_day.get(day,()),covered,self.now_fn())
                # Keep all institutionally pending decisions, including exit policy.
                requirements=() if covered else (('biometric_coverage',) if devices else ())
                all_issues=tuple(dict.fromkeys((*result.pending_configuration,*issues,*requirements)))
                result=result.model_copy(update={'pending_configuration':all_issues,
                    'parameters_snapshot':parameters,'parameters_revision_id':revision.id if revision else None,
                    'special_schedule':special_schedules.schedule_info(special) if special is not None else None,
                    # El RAW se conserva completo: la marca desactivada sigue
                    # visible, aunque no participa del calculo del dia.
                    'original_records':tuple(all_by_day.get(day,())),
                    'excluded_record_ids':tuple(excluded_by_day.get(day,()))})
                pending.extend(all_issues)
                days.append(result)
                day+=timedelta(days=1)
        unique_revisions={r.id:r for r in revisions}
        # A single top-level parameter snapshot cannot represent several revisions.
        top_parameters=self.repository.parameters_on(period.start_date)[0] if period and len(unique_revisions)==1 else None
        report=IndividualReport(ready=bool(days) and not pending,employee=header,period=period,
            period_confirmed=period is not None and 'confirmed_contract_period_semantics' not in pending,
            parameters=top_parameters,parameters_updated_at=next(iter(unique_revisions.values())).updated_at if len(unique_revisions)==1 else None,
            shifts=tuple(ShiftHeader(id=key,name=name) for key,name in dict.fromkeys(
                (d.schedule.shift_id,d.schedule.name) for d in days if d.schedule)),
            biometric_coverage='confirmed' if days and all(d.coverage is True for d in days) else 'unknown',
            pending_configuration=tuple(dict.fromkeys(pending)),days=tuple(days),calendar=calendar_days(days),
            summary=period_summary(days) if days else None)
        return report

    def report_range(self, employee_id, start, end, evaluation=None):
        if not start or not end or not start <= end < date.max or (end - start).days > 366:
            raise problem('invalid_report_range', 'Seleccione un rango válido de hasta 367 días.', 422)
        employee = self.client.get_employee(employee_id)
        header = employee_header(employee)
        document = self._document_number(employee)
        period = EvaluationPeriod(start_date=start, end_exclusive=end + timedelta(days=1))
        dates = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        self.specials = special_schedules.active_by_date(self.db, dates)
        all_marks = self.repository.records(employee_id, period, document)
        marks, excluded = self._apply_activation_states(all_marks)
        by_day = {}
        for record in marks:
            by_day.setdefault(record.timestamp.date(), []).append(record)
        all_by_day = {}
        for record in all_marks:
            all_by_day.setdefault(record.timestamp.date(), []).append(record)
        excluded_by_day = {}
        for record in excluded:
            excluded_by_day.setdefault(record.timestamp.date(), []).append(record.record_id)
        schedules, configured_shifts = self.shifts.report_schedules(employee_id, dates)
        parameters = self.repository.report_parameters(dates)
        single_shift = bool(evaluation and evaluation.get('single_shift', False))
        if evaluation:
            try:
                clock_keys = ('morning_start', 'morning_end') if single_shift else (
                    'morning_start', 'morning_end', 'afternoon_start', 'afternoon_end')
                clocks = [time.fromisoformat(evaluation[key]) for key in clock_keys]
                if any(value.second or value.microsecond for value in clocks) or any(a >= b for a,b in zip(clocks, clocks[1:])): raise ValueError
                tolerance_keys = ('morning_start_tolerance', 'morning_end_tolerance') if single_shift else (
                    'morning_start_tolerance', 'morning_end_tolerance', 'afternoon_start_tolerance', 'afternoon_end_tolerance')
                tolerances = [evaluation[key] for key in tolerance_keys]
                if any(type(value) is not int or value < 0 for value in tolerances): raise ValueError
            except (KeyError, TypeError, ValueError):
                raise problem('invalid_report_schedule', 'La jornada debe usar horas HH:mm en orden válido y tolerancias no negativas.', 422)
            if single_shift:
                values = EvaluationParameters(morning_entry_tolerance=tolerances[0] * 60, morning_exit_tolerance=0,
                    afternoon_entry_tolerance=0, afternoon_exit_tolerance=tolerances[1] * 60,
                    minimum_return_interval=0, duplicate_window=0)
                kinds = (EventKind.MORNING_ENTRY, EventKind.FINAL_EXIT)
                schedule_name = 'Jornada continua temporal'
            else:
                values = EvaluationParameters(morning_entry_tolerance=tolerances[0] * 60, morning_exit_tolerance=tolerances[1] * 60,
                    afternoon_entry_tolerance=tolerances[2] * 60, afternoon_exit_tolerance=tolerances[3] * 60,
                    minimum_return_interval=0, duplicate_window=0)
                kinds = (EventKind.MORNING_ENTRY, EventKind.MORNING_EXIT, EventKind.AFTERNOON_ENTRY, EventKind.FINAL_EXIT)
                schedule_name = 'Jornada temporal de consulta'
            for day in dates:
                day_start = datetime.combine(day, time.min)
                day_end = datetime.combine(day, time(23, 59, 59))
                events = tuple(
                    ExpectedEvent(kind=kind, expected_at=expected_at,
                        window_start=max(day_start, expected_at-timedelta(hours=4)),
                        window_end=min(day_end, expected_at+timedelta(hours=4)))
                    for kind,clock in zip(kinds,clocks)
                    for expected_at in (datetime.combine(day, clock),))
                schedules[day] = (DaySchedule(day=day, shift_id='temporary-report', name=schedule_name, events=events), ())
                parameters[day] = (values, None)
        devices, complete = self.repository.report_coverage(employee_id, start, end, document)
        today = self.today_fn()
        now = self.now_fn()
        days = []
        pending = {}
        for day in dates:
            schedule, issues = schedules[day]
            values, revision = parameters.get(day, (None, None))
            special = self.specials.get(day)
            if special is not None:
                # La jornada institucional activa tiene prioridad global sobre
                # la jornada temporal de consulta y sobre el turno configurado.
                schedule = special_schedules.build_day_schedule(special, day)
                values = special_schedules.evaluation_parameters(special, values)
                issues = ()
            covered = bool(devices) and day < today and devices <= complete.get(day, set())
            result = evaluate_day(employee_id, day, schedule, values, by_day.get(day, ()), covered, now)
            requirements = () if covered else (('biometric_coverage',) if devices else ())
            all_issues = tuple(dict.fromkeys((*result.pending_configuration, *issues, *requirements)))
            pending.update(dict.fromkeys(all_issues))
            days.append(result.model_copy(update={'pending_configuration': all_issues,
                'parameters_snapshot': values, 'parameters_revision_id': revision,
                'special_schedule': special_schedules.schedule_info(special) if special is not None else None,
                # El RAW se conserva completo: la marca desactivada sigue
                # visible, aunque no participa del calculo del dia.
                'original_records': tuple(all_by_day.get(day, ())),
                'excluded_record_ids': tuple(excluded_by_day.get(day, ()))}))
        return IndividualReport(ready=not pending, single_shift=single_shift, employee=header, period=period, period_confirmed=True,
            configured_shift_names=configured_shifts,
            shifts=tuple(ShiftHeader(id=key, name=name) for key, name in dict.fromkeys(
                (day.schedule.shift_id, day.schedule.name) for day in days if day.schedule and day.schedule.events)),
            biometric_coverage='confirmed' if all(day.coverage is True for day in days) else 'unknown',
            pending_configuration=tuple(pending), days=tuple(days), summary=period_summary(days))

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
