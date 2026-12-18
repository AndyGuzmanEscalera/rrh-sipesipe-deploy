"""Pure, conservative attendance evaluator. No SQL, hardware or record mutations.

Reglas de la version 2 (documentadas y aplicadas de forma uniforme):

1. Las marcaciones RAW son evidencia inmutable: nunca se editan, no se
   reordenan entre si y no se descartan.
2. Las marcaciones principales se eligen de forma determinista: la salida
   principal es la PRIMERA marcacion valida desde la hora final esperada;
   entrada, salida y retorno son las siguientes marcas en orden cronologico.
   Las demas se conservan como marcaciones adicionales.
3. La jornada en curso (dia actual cuya hora local todavia no llega a la salida
   final esperada) se informa EN CURSO: se muestran las marcaciones ya
   clasificables y se dejan en blanco las que todavia no existen.
4. Tolerancia inclusiva: se descuenta la tolerancia y solo el exceso es
   penalizable. Dentro de la tolerancia el valor es 0; en el borde exacto
   tambien es 0. Nunca se usa ceil.
5. Los minutos son enteros (piso de los segundos exactos). Los segundos
   exactos se conservan para auditoria. Sin minutos negativos ni observaciones
   de atraso/salida anticipada cuando el resultado es cero.
6. La ausencia se calcula como el horario de trabajo esperado que no esta
   cubierto por los intervalos de presencia. El descanso normal entre bloques no
   cuenta como ausencia.
7. Las horas extra son informativas: tiempo registrado despues de la hora
   final esperada. No implican autorizacion ni pago.
8. Atrasos y salidas anticipadas se contabilizan en sus propios indicadores;
   sus minutos de borde no se duplican en el total de ausencia.
"""
from collections import Counter
from bisect import bisect_left
from itertools import combinations
from datetime import datetime, time, timedelta

from app.attendance.evaluation_timing import evaluation_day_closed
from app.attendance.mark_redundancy import (
    drop_same_second_as_selected,
    unit_is_same_second_cluster,
)

from app.attendance.evaluation_models import (
    CalendarDay, DailyEvaluation, DayStatus, EventAssessment, EventKind,
    Incident, IncidentType, IntermediateInterval, PeriodSummary, Severity, Suggestion,
)


def _minutes(seconds: int) -> int:
    """Minutos enteros a partir de segundos exactos (piso, nunca decimal)."""
    return seconds // 60


def _deviation_after(expected_at: datetime, recorded_at: datetime, tolerance: int) -> int:
    """Segundos de retraso: la tolerancia perdona, el exceso se cuenta.

    Dentro de la tolerancia el valor es 0; fuera de ella cuenta el exceso
    sobre la tolerancia (los minutos de trabajo realmente perdidos).
    """
    delta = int((recorded_at - expected_at).total_seconds())
    return max(0, delta - tolerance)


def _deviation_before(expected_at: datetime, recorded_at: datetime, tolerance: int) -> int:
    """Segundos de salida anticipada: misma regla que el retraso.

    Salir despues de la hora esperada nunca penaliza; dentro de la tolerancia
    tampoco; fuera de ella cuenta el exceso sobre la tolerancia.
    """
    delta = int((expected_at - recorded_at).total_seconds())
    if delta <= 0:
        return 0
    return max(0, delta - tolerance)


def _event_metrics(event, mark, parameters):
    """Comparison directional; seconds are authoritative, no rounding policy invented."""
    tolerance = parameters.tolerance(event.kind)
    if event.kind.is_entry:
        late = _deviation_after(event.expected_at, mark.timestamp, tolerance)
        code = IncidentType.LATE_RETURN if event.kind == EventKind.AFTERNOON_ENTRY else IncidentType.LATE
        return {"status": code.value if _minutes(late) > 0 else "NORMAL", "late_seconds": late,
                "gross_early_exit_seconds": 0, "early_exit_seconds": 0,
                "exit_tolerance_policy_pending": False}
    gross = max(0, int((event.expected_at - mark.timestamp).total_seconds()))
    early = _deviation_before(event.expected_at, mark.timestamp, tolerance)
    return {"status": IncidentType.EARLY_EXIT.value if _minutes(early) > 0 else "NORMAL", "late_seconds": 0,
            "gross_early_exit_seconds": gross, "early_exit_seconds": early,
            "exit_tolerance_policy_pending": False}


def _incident(kind, severity, description, records=(), seconds=None, event=None, suggestion=None):
    return Incident(type=kind, severity=severity, description=description, seconds=seconds,
                    minutes=_minutes(seconds) if seconds is not None else None,
                    record_ids=tuple(mark.record_id for mark in records), event_kind=event, suggestion=suggestion)


def _candidate_slots(mark, events):
    return tuple(i for i, event in enumerate(events) if event.window_start <= mark.timestamp <= event.window_end)


def _units_and_duplicates(marks, events, window):
    """Flag repetitions; bounded span from the first mark, never transitive chaining.

    Matching device/user/raw codes and candidate windows is only a compatibility
    signal, never an interpretation of status/punch. A different expected event
    window breaks the group, so a scheduled break isn't treated as a duplicate.
    """
    units = []
    for mark in marks:
        if units and window > 0:
            anchor = units[-1][0]
            compatible = ((mark.device_id, mark.user_id, mark.status, mark.punch) ==
                          (anchor.device_id, anchor.user_id, anchor.status, anchor.punch))
            same_slots = _candidate_slots(mark, events) == _candidate_slots(anchor, events)
            spans_events = sum(anchor.timestamp <= e.expected_at <= mark.timestamp for e in events) > 1
            if compatible and same_slots and not spans_events and (mark.timestamp - anchor.timestamp).total_seconds() <= window:
                units[-1].append(mark)
                continue
        units.append([mark])
    return units


def select_principal_marks(units, events, *, allow_early_final=True,
                           authorized_returns=(), excused=()):
    """Asocia marcas sin convertir una entrada temprana en atraso.

    Para entradas se conserva la primera marca válida del evento. Las salidas
    mantienen la asociación temporal más cercana (y la salida final conserva
    su regla explícita). La reconstrucción de salidas intermedias conserva las
    asociaciones históricas fuera de la ventana estrecha del evento.
    """
    selected = {}
    used = set()
    final_event = next((event for event in events if event.kind is EventKind.FINAL_EXIT), None)

    if final_event is not None and final_event.kind not in excused:
        after = [(index, mark) for index, unit in enumerate(units) for mark in unit
                 if final_event.window_start <= mark.timestamp <= final_event.window_end
                 and mark.timestamp >= final_event.expected_at]
        chosen = min(after, key=lambda item: (item[1].timestamp, item[0])) if after else None
        if chosen is None and allow_early_final:
            previous_expected = events[-2].expected_at
            early = [(index, mark) for index, unit in enumerate(units) for mark in unit
                     if previous_expected < mark.timestamp < final_event.expected_at
                     and final_event.window_start <= mark.timestamp <= final_event.window_end]
            chosen = min(early, key=lambda item: (abs((item[1].timestamp-final_event.expected_at).total_seconds()),
                                                   -item[1].timestamp.timestamp())) if early else None
        if chosen is not None:
            selected[EventKind.FINAL_EXIT] = chosen[1]
            used.add(chosen[0])

    limit = selected.get(EventKind.FINAL_EXIT)
    limit = limit.timestamp if limit is not None else (final_event.expected_at if final_event else None)
    continuous = [event.kind for event in events] == [EventKind.MORNING_ENTRY, EventKind.FINAL_EXIT]
    entry_event = next((event for event in events if event.kind is EventKind.MORNING_ENTRY), None)
    candidates = [(index, unit[0]) for index, unit in enumerate(units)
                  if index not in used and len(unit) == 1
                  and (limit is None or unit[0].timestamp < limit)
                  and (not continuous or entry_event is None or
                       entry_event.window_start <= unit[0].timestamp <= entry_event.window_end)]
    pending_events = [event for event in events
                      if event.kind is not EventKind.FINAL_EXIT and event.kind not in excused]
    best = None
    for count in range(min(len(candidates), len(pending_events)), 0, -1):
        options = []
        for event_indexes in combinations(range(len(pending_events)), count):
            for candidate_indexes in combinations(range(len(candidates)), count):
                pairs = [(pending_events[event_index], candidates[candidate_index][1])
                         for event_index, candidate_index in zip(event_indexes, candidate_indexes)]
                if any(event.kind in authorized_returns
                       and not event.window_start <= mark.timestamp <= event.window_end
                       for event, mark in pairs):
                    continue
                distance = sum(abs((candidates[candidate_index][1].timestamp -
                                    pending_events[event_index].expected_at).total_seconds())
                               for event_index, candidate_index in zip(event_indexes, candidate_indexes))
                options.append(((distance, event_indexes, candidate_indexes),
                                event_indexes, candidate_indexes))
        if options:
            _, event_indexes, candidate_indexes = min(options, key=lambda item: item[0])
            best = (event_indexes, candidate_indexes)
            break
    if best is not None:
        event_indexes, candidate_indexes = best
        for event_index, candidate_index in zip(event_indexes, candidate_indexes):
            unit_index, mark = candidates[candidate_index]
            selected[pending_events[event_index].kind] = mark
            used.add(unit_index)

    # La asociación histórica usa cercanía temporal para reconstruir jornadas,
    # pero una entrada temprana válida que quedó adicional no puede convertirse
    # en atraso por una marca posterior más cercana al horario.  Ajustamos sólo
    # ese caso sin alterar salidas, retornos ni la selección de jornada.
    for event in pending_events:
        if (not event.kind.is_entry or event.kind not in selected
                or event.kind in authorized_returns):
            continue
        current = selected[event.kind]
        replacement = next(((index, unit[0]) for index, unit in enumerate(units)
                            if index not in used and len(unit) == 1
                            and event.window_start <= unit[0].timestamp <= event.window_end
                            and unit[0].timestamp < current.timestamp), None)
        if replacement is None:
            continue
        current_index = next(index for index, unit in enumerate(units)
                             if any(mark.record_id == current.record_id for mark in unit))
        used.remove(current_index)
        used.add(replacement[0])
        selected[event.kind] = replacement[1]

    additional = []
    for index, unit in enumerate(units):
        if index not in used:
            additional.append(unit)
            continue
        chosen_mark = next((mark for mark in selected.values()
                            if any(item.record_id == mark.record_id for item in unit)), None)
        if chosen_mark is not None:
            additional.extend([[mark] for mark in unit if mark.record_id != chosen_mark.record_id])
    return selected, additional


def authorized_entry_anchor(entry, exit_at, intervals):
    anchor = entry
    for start, finish in sorted(intervals):
        if start <= anchor < finish:
            anchor = min(finish, exit_at)
    return anchor


def select_ordered_marks(units, events, pinned, *, allow_early_final, excused=()):
    """Optimize coverage first, then temporal evidence, with strict chronology."""
    marks = sorted((mark for unit in units for mark in unit), key=lambda mark: (
        mark.timestamp, mark.record_id))
    stamps = [mark.timestamp for mark in marks]
    group = {mark.record_id: index for index, unit in enumerate(units) for mark in unit}
    previous_group = {}
    for index, mark in enumerate(marks):
        previous_group.setdefault(group[mark.record_id], bisect_left(stamps, mark.timestamp))

    # Each cell contains the best path through the previous events and the
    # first N marks. This also leaves skipped marks available as evidence.
    empty = ((0, 0, 0, 0), (), False)
    previous = [empty] * (len(marks) + 1)
    for event_index, event in enumerate(events):
        pin = pinned.get(event.kind)
        final = event_index == len(events) - 1
        current = [None if pin else previous[0]]
        for index, mark in enumerate(marks):
            choices = [current[-1]]
            if not pin:
                choices.append(previous[index + 1])
            stamp = mark.timestamp
            delta = (stamp - event.expected_at).total_seconds()
            available = event.window_start <= stamp <= event.window_end
            if final and delta >= 0:
                available = True  # caller has already partitioned the workday
            if not final and not event.kind.is_entry and delta >= 0:
                available = stamp < events[event_index + 1].expected_at
            if final and delta < 0 and not allow_early_final:
                available = False
            if event.kind in excused:
                available = False
            if pin:
                available = mark.record_id == pin.record_id
            prior = previous[previous_group[group[mark.record_id]]]
            if available and prior is not None:
                score, path, ambiguous = prior
                choices.append(((score[0] - 1,
                                 score[1] + int(not event.kind.is_entry and delta < 0),
                                 score[2] + (abs(delta) if final else 0),
                                 score[3] + (abs(delta) if not final else 0)),
                                (*path, (event.kind, mark)), ambiguous))
            valid = [item for item in choices if item is not None]
            best = min(valid, key=lambda item: item[0], default=None)
            if best is not None:
                score, path, ambiguous = best
                best = (score, path, ambiguous or any(
                    other_score == score and (other_path != path or other_ambiguous)
                    for other_score, other_path, other_ambiguous in valid))
            current.append(best)
        previous = current
    best = previous[-1]
    selected = dict(best[1]) if best is not None else dict(pinned)
    selected_ids = {mark.record_id for mark in selected.values()}
    additional = [[mark for mark in unit if mark.record_id not in selected_ids] for unit in units]
    return selected, additional, best[2] if best is not None else False

def _expected_work_intervals(events):
    """Bloques de jornada esperada: (inicio, fin) de cada par de eventos."""
    intervals = []
    pending = None
    for event in events:
        if pending is None:
            pending = event.expected_at
        else:
            intervals.append((pending, event.expected_at))
            pending = None
    return intervals


def _presence_edge(mark, event, parameters):
    """Borde de presencia: la tolerancia perdona la desviacion si cabe entera.

    Si la desviacion cabe en la tolerancia, el funcionario se considera
    presente desde (o hasta) la hora esperada. Si la excede, no hay perdon: el
    tiempo que falta es real y cuenta como ausencia.
    """
    deviation = int((mark.timestamp - event.expected_at).total_seconds())
    if abs(deviation) <= parameters.tolerance(event.kind):
        return event.expected_at
    return mark.timestamp


def _presence_intervals(selected, events, parameters):
    """Intervalos de presencia para cada par entrada/salida del horario."""
    intervals = []
    for start_event, end_event in zip(events[::2], events[1::2]):
        start_mark = selected.get(start_event.kind)
        end_mark = selected.get(end_event.kind)
        if start_mark is not None and end_mark is not None:
            intervals.append((_presence_edge(start_mark, start_event, parameters),
                              _presence_edge(end_mark, end_event, parameters)))
    return intervals


def _absence_seconds(expected_intervals, presence_intervals):
    """Minutos de jornada esperada sin cobertura de presencia.

    Devuelve None cuando falta alguna marcacion para cubrir un bloque: no se
    inventa un valor que pueda subestimar la ausencia.
    """
    if not expected_intervals:
        return None
    total = 0
    for start, end in expected_intervals:
        covered = 0
        for p_start, p_end in presence_intervals:
            overlap_start = max(start, p_start)
            overlap_end = min(end, p_end)
            if overlap_end > overlap_start:
                covered += int((overlap_end - overlap_start).total_seconds())
        total += max(0, int((end - start).total_seconds()) - covered)
    return total


def evaluate_day(employee_id, day, schedule, parameters, records, coverage=None, now=None,
                 allow_span=False, manual=None, ordered_marks=False, authorized_intervals=()):
    marks = tuple(sorted(records, key=lambda mark: (mark.timestamp, mark.record_id)))
    from app.biometric.dedup import dedupe_report_rows

    assignment_marks = dedupe_report_rows(marks) if marks else marks
    if any(mark.funcionario_id != employee_id for mark in marks):
        raise ValueError("Records must belong to the evaluated employee")
    if not allow_span and any(mark.timestamp.date() != day for mark in marks):
        raise ValueError("Records must belong to the evaluated employee and local day")
    if len({mark.record_id for mark in marks}) != len(marks):
        raise ValueError("Repeated input record identity")
    if schedule is not None and schedule.day != day:
        raise ValueError("Schedule belongs to another day")
    base = {"date": day, "original_records": marks, "schedule": schedule, "coverage": coverage}
    if not marks:
        if (
            schedule is not None
            and parameters is not None
            and schedule.events
            and coverage is True
            and now is not None
        ):
            today = now.date()
            closed = evaluation_day_closed(day, schedule, today, now)
            final_event = schedule.events[-1]
            in_progress = bool(now < final_event.expected_at and day >= today)
            if closed and not in_progress:
                events = schedule.events
                assessments = tuple(
                    EventAssessment(
                        expected=event,
                        record_id=None,
                        recorded_at=None,
                        candidate_record_ids=(),
                        association="MISSING",
                        status="NORMAL",
                        late_seconds=0,
                        gross_early_exit_seconds=0,
                        early_exit_seconds=0,
                        exit_tolerance_policy_pending=False,
                    )
                    for event in events
                )

                def _missing_label(kind):
                    return {
                        EventKind.MORNING_ENTRY: "entrada",
                        EventKind.MORNING_EXIT: "salida",
                        EventKind.AFTERNOON_ENTRY: "retorno",
                        EventKind.FINAL_EXIT: "salida final",
                    }[kind]

                incidents = [
                    _incident(
                        IncidentType.MISSING_MARK,
                        Severity.ANOMALY,
                        f"Falta marcación de {_missing_label(event.kind)}.",
                        event=event.kind,
                    )
                    for event in events
                ]
                expected_intervals = _expected_work_intervals(events)
                absence_seconds = sum(
                    max(0, int((end - start).total_seconds()))
                    for start, end in expected_intervals
                )
                if absence_seconds > 0:
                    incidents.append(
                        _incident(
                            IncidentType.ABSENCE,
                            Severity.ANOMALY,
                            f"Ausencia en jornada laboral: {_minutes(absence_seconds)} min.",
                            (),
                            absence_seconds,
                        )
                    )
                return DailyEvaluation(
                    **base,
                    status=DayStatus.ANOMALY,
                    events=assessments,
                    incidents=tuple(incidents),
                    absence_seconds=absence_seconds or None,
                    absence_minutes=_minutes(absence_seconds) if absence_seconds else None,
                    late_seconds=0,
                    late_minutes=0,
                    gross_early_exit_seconds=0,
                    gross_early_exit_minutes=0,
                    early_exit_seconds=0,
                    early_exit_minutes=0,
                    overtime_seconds=0,
                    overtime_minutes=0,
                    additional_records=0,
                    reconstruction_complete=False,
                    reason=None,
                    pending_configuration=(),
                )
        reason = (
            "no_records_not_proof_of_absence"
            if coverage is not False
            else "outside_confirmed_coverage"
        )
        return DailyEvaluation(
            **base,
            status=DayStatus.NO_DATA,
            reason=reason,
            pending_configuration=()
            if coverage is not False
            else ("biometric_coverage",),
        )
    if schedule is None:
        # Hay evidencia pero no se puede clasificar sin jornada confirmada.
        return DailyEvaluation(**base, status=DayStatus.ANOMALY, reason="missing_shift_assignment",
                               pending_configuration=("employee_shift_source",))
    if parameters is None:
        return DailyEvaluation(**base, status=DayStatus.ANOMALY, reason="missing_parameters",
                               pending_configuration=("attendance_parameters",))
    if not schedule.events:
        return DailyEvaluation(**base, status=DayStatus.NO_DATA, reason="no_expected_work_session")

    events = schedule.events
    assessment_events = {event.kind: event for event in events}
    expected = {event.kind: event for event in events}
    units = _units_and_duplicates(assignment_marks, events, parameters.duplicate_window)
    incidents: list[Incident] = []
    suggestions: list[Suggestion] = []

    final_event = expected.get(EventKind.FINAL_EXIT)
    # La jornada sigue abierta si la hora local todavía no llega a la salida esperada.
    in_progress = bool(now is not None and final_event is not None and now < final_event.expected_at)
    pinned = {manual[mark.record_id]: mark for mark in assignment_marks
              if manual and manual.get(mark.record_id) in expected}
    if pinned:
        pinned_ids = {mark.record_id for mark in pinned.values()}
        automatic_units = tuple(tuple(mark for mark in unit if mark.record_id not in pinned_ids) for unit in units)
        automatic_units = tuple(unit for unit in automatic_units if unit)
    else:
        automatic_units = units
    excused = set()
    authorized_returns = set()
    for entry, segment_exit in zip(events[::2], events[1::2]):
        end = segment_exit.expected_at
        anchor = authorized_entry_anchor(entry.expected_at, end, authorized_intervals)
        if anchor == end:
            excused.update((entry.kind, segment_exit.kind))
        elif entry.expected_at < anchor:
            authorized_returns.add(entry.kind)
            assessment_events[entry.kind] = entry.model_copy(update={
                'expected_at': anchor,
                'window_start': entry.expected_at,
                'window_end': max(anchor, end - timedelta(seconds=1)),
            })
    assignment_events = tuple(assessment_events.values())
    if ordered_marks:
        selected, additional, ambiguous = select_ordered_marks(
            units, assignment_events, pinned, allow_early_final=not in_progress, excused=excused)
        if ambiguous:
            incidents.append(_incident(IncidentType.MULTIPLE_MARKS, Severity.OBSERVATION,
                "Hay alternativas de asignación con la misma evidencia temporal. Revise las marcaciones."))
    else:
        selected, additional = select_principal_marks(
            automatic_units, assignment_events, allow_early_final=not in_progress,
            authorized_returns=authorized_returns, excused=excused)
    if pinned and not ordered_marks:
        selected = {kind: mark for kind, mark in selected.items()
                    if kind not in pinned and mark.record_id not in pinned_ids}
        selected.update(pinned)
        for index, event in enumerate(events):
            mark = selected.get(event.kind)
            if mark is None or event.kind in pinned:
                continue
            if any((other.kind in pinned and pinned[other.kind].timestamp >= mark.timestamp)
                   for other in events[:index]) or any(
                   (other.kind in pinned and pinned[other.kind].timestamp <= mark.timestamp)
                   for other in events[index + 1:]):
                del selected[event.kind]
        selected_ids = {mark.record_id for mark in selected.values()}
        additional = tuple(mark for mark in assignment_marks if mark.record_id not in selected_ids)
    final_mark = selected.get(EventKind.FINAL_EXIT)

    for unit in units:
        if len(unit) > 1:
            if unit_is_same_second_cluster(unit):
                continue
            is_exit_cluster = (final_mark is not None and final_event is not None
                and any(mark.record_id == final_mark.record_id for mark in unit)
                and all(mark.timestamp >= final_event.expected_at
                        and (mark.timestamp-final_event.expected_at).total_seconds() <= parameters.duplicate_window
                        for mark in unit))
            if is_exit_cluster:
                incidents.append(_incident(IncidentType.MULTIPLE_MARKS, Severity.INFO,
                    "Múltiples marcaciones registradas en salida.", unit))
                continue
            compatible_events = [event for event in events if all(
                event.window_start <= mark.timestamp <= event.window_end for mark in unit)]
            principal = min(unit, key=lambda mark: (min(abs((mark.timestamp - event.expected_at).total_seconds())
                            for event in compatible_events), mark.record_id)) if len(compatible_events) == 1 else None
            suggestion = Suggestion(description="Revisar las marcas cercanas; la selección principal es solo una sugerencia.",
                                    record_ids=tuple(mark.record_id for mark in unit),
                                    suggested_record_id=principal.record_id if principal else None)
            suggestions.append(suggestion)
            incidents.append(_incident(IncidentType.POSSIBLE_DUPLICATE, Severity.OBSERVATION,
                f"Se detectaron {len(unit)} marcaciones cercanas entre {unit[0].timestamp:%H:%M:%S} y {unit[-1].timestamp:%H:%M:%S}.",
                unit, suggestion=suggestion))

    assessments = []
    for event in events:
        mark = selected.get(event.kind)
        fields = {}
        if mark is not None:
            fields = _event_metrics(assessment_events[event.kind], mark, parameters)
        assessed_event = assessment_events[event.kind]
        assessments.append(EventAssessment(expected=assessed_event, record_id=mark.record_id if mark else None,
            recorded_at=mark.timestamp if mark else None,
            candidate_record_ids=(mark.record_id,) if mark else (),
            association="ASSIGNED" if mark else ("PENDING" if in_progress else "MISSING"),
            **fields))

    def _missing_label(kind):
        return {EventKind.MORNING_ENTRY: "entrada", EventKind.MORNING_EXIT: "salida",
                EventKind.AFTERNOON_ENTRY: "retorno", EventKind.FINAL_EXIT: "salida final"}[kind]

    for event in events:
        if event.kind in selected:
            continue
        if in_progress:
            # Todavia no corresponde: no es una falta, solo una marca pendiente.
            continue
        incidents.append(_incident(IncidentType.MISSING_MARK, Severity.ANOMALY,
            f"Falta marcación de {_missing_label(event.kind)}.", event=event.kind))

    # Marcaciones adicionales reales (sin duplicados lógicos del mismo segundo).
    additional_marks = drop_same_second_as_selected(
        [mark for unit in additional for mark in unit],
        list(selected.values()),
    )
    if additional_marks:
        incidents.append(_incident(
            IncidentType.EXTRA_MARK,
            Severity.INFO,
            "Marcación adicional",
            additional_marks,
        ))
    after_final = [mark for mark in additional_marks
                   if final_event is not None and mark.timestamp >= final_event.expected_at]
    if len(after_final) > 1:
        incidents.append(_incident(IncidentType.MULTIPLE_MARKS, Severity.INFO,
            "Múltiples marcaciones registradas en salida.", after_final))

    late_seconds = 0
    for event in events:
        mark = selected.get(event.kind)
        if mark is None or not event.kind.is_entry:
            continue
        tolerance = parameters.tolerance(event.kind)
        deviation = _deviation_after(assessment_events[event.kind].expected_at, mark.timestamp, tolerance)
        if not deviation:
            continue
        late_seconds += deviation
        if event.kind is EventKind.AFTERNOON_ENTRY:
            if _minutes(deviation) > 0:
                incidents.append(_incident(IncidentType.LATE_RETURN, Severity.OBSERVATION,
                    f"Retorno posterior a la tolerancia: {_minutes(deviation)} min.",
                    (mark,), deviation, event.kind))
            continue
        if _minutes(deviation) > 0:
            incidents.append(_incident(IncidentType.LATE, Severity.OBSERVATION,
                f"Llegada posterior al horario establecido: {_minutes(deviation)} min.", (mark,), deviation, event.kind))

    early_seconds = None
    gross_early_seconds = None
    for event in events:
        mark = selected.get(event.kind)
        if mark is None or event.kind.is_entry:
            continue
        early = _deviation_before(event.expected_at, mark.timestamp, 0)
        if early or event.kind is EventKind.FINAL_EXIT:
            early_seconds = (early_seconds or 0) + early
        gross_early_seconds = early_seconds
        if _minutes(early) > 0:
            incidents.append(_incident(IncidentType.EARLY_EXIT, Severity.OBSERVATION,
                f"Salida anticipada: {_minutes(early)} min.", (mark,), early, event.kind))
    final_mark = selected.get(EventKind.FINAL_EXIT)

    overtime_seconds = None
    if final_mark is not None and final_event is not None:
        overtime_seconds = max(0, int((final_mark.timestamp - final_event.expected_at).total_seconds()))

    expected_intervals = _expected_work_intervals(events)
    presence_intervals = _presence_intervals(selected, events, parameters)
    absence_seconds = None
    if presence_intervals and len(presence_intervals) == len(expected_intervals):
        absence_seconds = _absence_seconds(expected_intervals, presence_intervals)
        # La falta de cobertura en los límites se contabiliza como atraso o
        # salida anticipada: se resta el intervalo completo del borde para no
        # duplicarlo en ausencia (regla institucional previa).
        boundary_seconds = 0
        for event in events:
            mark = selected.get(event.kind)
            if mark is None:
                continue
            delta = int((mark.timestamp - event.expected_at).total_seconds())
            if event.kind.is_entry and delta > parameters.tolerance(event.kind):
                boundary_seconds += delta
            elif not event.kind.is_entry and delta < -parameters.tolerance(event.kind):
                boundary_seconds -= delta
        absence_seconds = max(0, absence_seconds - boundary_seconds)
        if _minutes(absence_seconds) > 0:
            incidents.append(_incident(IncidentType.ABSENCE, Severity.OBSERVATION,
                f"Posible ausencia durante la jornada: {_minutes(absence_seconds)} min.", (), absence_seconds))

    severity = {incident.severity for incident in incidents}
    if in_progress:
        status = DayStatus.IN_PROGRESS
    elif Severity.ANOMALY in severity:
        status = DayStatus.ANOMALY
    elif Severity.OBSERVATION in severity:
        status = DayStatus.OBSERVATION
    else:
        status = DayStatus.NORMAL

    return DailyEvaluation(**base, status=status, events=tuple(assessments),
        morning_entry=selected[EventKind.MORNING_ENTRY].timestamp if EventKind.MORNING_ENTRY in selected else None,
        morning_exit=selected[EventKind.MORNING_EXIT].timestamp if EventKind.MORNING_EXIT in selected else None,
        afternoon_entry=selected[EventKind.AFTERNOON_ENTRY].timestamp if EventKind.AFTERNOON_ENTRY in selected else None,
        final_exit=selected[EventKind.FINAL_EXIT].timestamp if EventKind.FINAL_EXIT in selected else None,
        late_seconds=late_seconds, late_minutes=_minutes(late_seconds),
        gross_early_exit_seconds=gross_early_seconds,
        gross_early_exit_minutes=_minutes(gross_early_seconds) if gross_early_seconds is not None else None,
        early_exit_seconds=early_seconds,
        early_exit_minutes=_minutes(early_seconds) if early_seconds is not None else None,
        observed_late_seconds=late_seconds,
        observed_gross_early_exit_seconds=gross_early_seconds or 0,
        absence_seconds=absence_seconds,
        absence_minutes=_minutes(absence_seconds) if absence_seconds is not None else None,
        overtime_seconds=overtime_seconds,
        overtime_minutes=_minutes(overtime_seconds) if overtime_seconds is not None else None,
        additional_records=len(additional_marks),
        reconstruction_complete=all(event.association == "ASSIGNED" for event in assessments) and not additional_marks,
        reason=None,
        pending_configuration=(), incidents=tuple(incidents), suggestions=tuple(suggestions),
        intermediate_intervals=())


def period_summary(days):
    counts = Counter(day.status for day in days)
    evaluated = [day for day in days if day.status is not DayStatus.NO_DATA]

    def total(field):
        # Los dias evaluados suman su valor; los no computables no se inventan.
        values = [getattr(day, field) for day in evaluated if getattr(day, field) is not None]
        return sum(values)

    late, gross, early = (total(field) for field in
                          ("late_seconds", "gross_early_exit_seconds", "early_exit_seconds"))
    absence, overtime = (total(field) for field in ("absence_seconds", "overtime_seconds"))
    complete = all(
        getattr(day, field) is not None
        for day in evaluated
        for field in ("late_seconds", "early_exit_seconds", "absence_seconds", "overtime_seconds")
    )
    return PeriodSummary(days_evaluated=len(evaluated),
        normal_days=counts[DayStatus.NORMAL], observation_days=counts[DayStatus.OBSERVATION],
        anomaly_days=counts[DayStatus.ANOMALY], no_data_days=counts[DayStatus.NO_DATA],
        in_progress_days=counts[DayStatus.IN_PROGRESS],
        justified_days=counts[DayStatus.JUSTIFIED],
        total_records=sum(len(day.original_records) for day in days),
        total_incidents=sum(len(day.incidents) for day in days), total_late_seconds=late,
        total_late_minutes=_minutes(late),
        total_gross_early_exit_seconds=gross,
        total_gross_early_exit_minutes=_minutes(gross),
        total_early_exit_seconds=early,
        total_early_exit_minutes=_minutes(early),
        total_absence_seconds=absence,
        total_absence_minutes=_minutes(absence),
        total_overtime_seconds=overtime,
        total_overtime_minutes=_minutes(overtime),
        observed_late_seconds=sum(day.observed_late_seconds for day in days),
        observed_gross_early_exit_seconds=sum(day.observed_gross_early_exit_seconds for day in days),
        totals_complete=complete and bool(evaluated))


def calendar_days(days):
    return tuple(CalendarDay(date=day.date, status=day.status, total_records=len(day.original_records),
        first_mark=day.original_records[0].timestamp if day.original_records else None,
        last_mark=day.original_records[-1].timestamp if day.original_records else None,
        incident_count=len(day.incidents)) for day in days)


def evaluate_period(employee_id, period, schedules, parameters, records, coverage=None, now=None):
    by_day = {}
    for mark in records:
        if mark.funcionario_id != employee_id or not period.start_date <= mark.timestamp.date() < period.end_exclusive:
            raise ValueError("Records outside evaluated employee or period")
        by_day.setdefault(mark.timestamp.date(), []).append(mark)
    days = []
    day = period.start_date
    while day < period.end_exclusive:
        days.append(evaluate_day(employee_id, day, schedules.get(day), parameters, by_day.get(day, ()),
                                  (coverage or {}).get(day), now))
        day += timedelta(days=1)
    return tuple(days)
