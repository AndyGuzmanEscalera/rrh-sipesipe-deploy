"""Aplica hojas de salida sobre la evaluación diaria sin inventar marcaciones."""

from app.attendance.evaluation import (
    _absence_seconds, _deviation_after, _expected_work_intervals, _minutes,
    authorized_entry_anchor,
)
from app.attendance.evaluation_models import (
    DailyEvaluation, DayStatus, EventKind, ExitAuthorizationSnapshot,
    IncidentType, Severity,
)
from app.attendance.exit_authorizations import ExitAuthorization, format_observation, interval_for_day


def _event_covered(event, auth_start, auth_end) -> bool:
    return auth_start <= event.expected_at <= auth_end


def _segment_anchor(entry_kind, events, auth_ranges):
    for entry, exit_event in zip(events[::2], events[1::2]):
        if entry.kind == entry_kind:
            return authorized_entry_anchor(entry.expected_at, exit_event.expected_at, auth_ranges)
    return None


def _authorization_aware_late_seconds(day, events, event_by_kind, auth_ranges, returns_required):
    """Recalcula atrasos con ancla de papeleta; no reutiliza tardíos contra horario original."""
    parameters = day.parameters_snapshot
    total = 0
    for assessment in day.events:
        if not assessment.expected.kind.is_entry or assessment.recorded_at is None:
            continue
        schedule_event = event_by_kind.get(assessment.expected.kind)
        if schedule_event is None:
            continue
        covered = any(_event_covered(schedule_event, start, end) for start, end in auth_ranges)
        tolerance = parameters.tolerance(assessment.expected.kind) if parameters else 0
        if covered:
            if schedule_event.kind not in returns_required:
                continue
            anchor = _segment_anchor(schedule_event.kind, events, auth_ranges)
            if anchor is None or assessment.recorded_at <= anchor:
                continue
            total += _deviation_after(anchor, assessment.recorded_at, tolerance)
            continue
        expected_at = assessment.expected.expected_at
        total += _deviation_after(expected_at, assessment.recorded_at, tolerance)
    return total


def _return_recorded_on_time(assessments, entry_kind, events, auth_ranges) -> bool:
    for assessment in assessments:
        if assessment.expected.kind != entry_kind or assessment.recorded_at is None:
            continue
        anchor = assessment.expected.expected_at
        for entry, exit_event in zip(events[::2], events[1::2]):
            if entry.kind == entry_kind:
                anchor = authorized_entry_anchor(anchor, exit_event.expected_at, auth_ranges)
        return assessment.recorded_at <= anchor
    return False


def _authorized_presence(auth_start, auth_end, expected_intervals):
    return [
        (max(ws, auth_start), min(we, auth_end))
        for ws, we in expected_intervals
        if min(we, auth_end) > max(ws, auth_start)
    ]


def _merge_intervals(intervals):
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: item[0])
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def apply_exit_authorizations(
        day: DailyEvaluation, rows: list[ExitAuthorization] | None, *,
        authorization_aware: bool = False) -> DailyEvaluation:
    active = [row for row in (rows or []) if row.is_active]
    if not active:
        return day
    active = sorted(active, key=lambda row: row.authorized_from)
    return _apply_all(day, active, authorization_aware=authorization_aware)


def apply_exit_authorization(day: DailyEvaluation, row: ExitAuthorization | None) -> DailyEvaluation:
    if row is None or not row.is_active:
        return day
    return _apply_all(day, [row])


def _apply_all(day: DailyEvaluation, rows: list[ExitAuthorization], *, authorization_aware=False) -> DailyEvaluation:
    if day.schedule is None or not day.schedule.events:
        observations = [format_observation(row) for row in rows]
        snapshots = tuple(
            ExitAuthorizationSnapshot(
                id=row.id,
                authorized_from=row.authorized_from,
                authorized_to=row.authorized_to,
                reason=row.reason,
                sheet_number=row.sheet_number,
                is_active=True,
                observation=format_observation(row),
                justified_missing_events=(),
            )
            for row in rows
        )
        return day.model_copy(update={
            'status': DayStatus.JUSTIFIED,
            'exit_authorizations': snapshots,
            'exit_authorization': snapshots[-1] if snapshots else None,
            'justification_observation': ' | '.join(observations),
            'incidents': (),
        })

    events = day.schedule.events
    event_by_kind = {event.kind: event for event in events}
    auth_ranges = []
    for row in rows:
        clipped = ((row.authorized_from, row.authorized_to) if authorization_aware
                   else interval_for_day(row, day.date))
        if clipped is not None:
            auth_ranges.append(clipped)
    if not auth_ranges:
        return day

    def covered_by_any(event) -> bool:
        return any(_event_covered(event, start, end) for start, end in auth_ranges)

    returns_required = set()
    if authorization_aware:
        for entry, exit_event in zip(events[::2], events[1::2]):
            anchor = authorized_entry_anchor(entry.expected_at, exit_event.expected_at, auth_ranges)
            if entry.expected_at < anchor < exit_event.expected_at:
                returns_required.add(entry.kind)

    justified_missing = tuple(
        assessment.expected.kind.value
        for assessment in day.events
        if assessment.record_id is None and assessment.association == 'MISSING'
        and covered_by_any(assessment.expected)
        and assessment.expected.kind not in returns_required
    )

    filtered_incidents = []
    for incident in day.incidents:
        if incident.type is IncidentType.MISSING_MARK and incident.event_kind:
            event = event_by_kind.get(incident.event_kind)
            if event is not None and covered_by_any(event) and event.kind not in returns_required:
                continue
        if incident.event_kind and incident.severity is not Severity.INFO:
            event = event_by_kind.get(incident.event_kind)
            if event is not None and covered_by_any(event):
                if incident.type is IncidentType.EARLY_EXIT:
                    continue
                if incident.type is IncidentType.LATE:
                    if not authorization_aware:
                        continue
                    if (event.kind not in returns_required
                            or _return_recorded_on_time(day.events, event.kind, events, auth_ranges)):
                        continue
                if incident.type is IncidentType.LATE_RETURN and not authorization_aware:
                    continue
        if incident.type is IncidentType.ABSENCE:
            continue
        filtered_incidents.append(incident)

    expected_intervals = _expected_work_intervals(events)
    mark_presence = []
    pairs = ((EventKind.MORNING_ENTRY, day.morning_entry, EventKind.MORNING_EXIT, day.morning_exit),)
    if len(events) > 2:
        pairs = (
            (EventKind.MORNING_ENTRY, day.morning_entry, EventKind.MORNING_EXIT, day.morning_exit),
            (EventKind.AFTERNOON_ENTRY, day.afternoon_entry, EventKind.FINAL_EXIT, day.final_exit),
        )
    for entry_kind, entry_stamp, exit_kind, exit_stamp in pairs:
        if entry_stamp is not None and exit_stamp is not None:
            if entry_kind in event_by_kind and exit_kind in event_by_kind:
                mark_presence.append((entry_stamp, exit_stamp))

    presence_intervals = list(mark_presence)
    for start, end in auth_ranges:
        presence_intervals.extend(_authorized_presence(start, end, expected_intervals))
    presence_intervals = _merge_intervals(presence_intervals)

    absence_seconds = None
    if expected_intervals and presence_intervals:
        absence_seconds = _absence_seconds(expected_intervals, presence_intervals)
        if authorization_aware:
            assessed_gaps = []
            for assessment in day.events:
                if assessment.recorded_at is None or not assessment.expected.kind.is_entry:
                    continue
                schedule_event = event_by_kind.get(assessment.expected.kind)
                if schedule_event is None:
                    continue
                if not any(_event_covered(schedule_event, start, end) for start, end in auth_ranges):
                    continue
                anchor = _segment_anchor(schedule_event.kind, events, auth_ranges)
                if anchor is not None:
                    assessed_gaps.append((anchor, assessment.recorded_at))
            absence_seconds = _absence_seconds(
                expected_intervals, _merge_intervals([*presence_intervals, *assessed_gaps]))

    if authorization_aware:
        late_seconds = _authorization_aware_late_seconds(
            day, events, event_by_kind, auth_ranges, returns_required)
    else:
        late_seconds = 0
        for assessment in day.events:
            if not covered_by_any(assessment.expected):
                late_seconds += assessment.late_seconds or 0
    early_seconds = 0
    for assessment in day.events:
        if covered_by_any(assessment.expected):
            continue
        early_seconds += assessment.early_exit_seconds or 0

    severities = {incident.severity for incident in filtered_incidents}
    penalizable = severities & {Severity.ANOMALY, Severity.OBSERVATION}
    if day.status is DayStatus.IN_PROGRESS:
        status = DayStatus.IN_PROGRESS
    elif not penalizable:
        status = DayStatus.JUSTIFIED if justified_missing or rows else DayStatus.NORMAL
    elif Severity.ANOMALY in severities:
        status = DayStatus.ANOMALY
    elif Severity.OBSERVATION in severities:
        status = DayStatus.OBSERVATION
    else:
        status = DayStatus.NORMAL

    snapshots = tuple(
        ExitAuthorizationSnapshot(
            id=row.id,
            authorized_from=row.authorized_from,
            authorized_to=row.authorized_to,
            reason=row.reason,
            sheet_number=row.sheet_number,
            is_active=True,
            observation=format_observation(row),
            justified_missing_events=justified_missing if row is rows[-1] else (),
        )
        for row in rows
    )
    observations = [snapshot.observation for snapshot in snapshots]

    return day.model_copy(update={
        'status': status,
        'incidents': tuple(filtered_incidents),
        'late_seconds': late_seconds,
        'late_minutes': _minutes(late_seconds),
        'early_exit_seconds': early_seconds or None,
        'early_exit_minutes': _minutes(early_seconds) if early_seconds else None,
        'absence_seconds': absence_seconds,
        'absence_minutes': _minutes(absence_seconds) if absence_seconds is not None else None,
        'exit_authorizations': snapshots,
        'exit_authorization': snapshots[-1] if snapshots else None,
        'justification_observation': ' | '.join(observations),
    })
