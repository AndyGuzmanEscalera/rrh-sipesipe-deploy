"""Aplica justificativos de marcación sobre eventos faltantes."""

from datetime import datetime, time, timedelta

from app.attendance.evaluation import _absence_seconds, _expected_work_intervals, _minutes
from app.attendance.evaluation_models import (
    DailyEvaluation, DayStatus, EventKind, IncidentType, MarkJustificationSnapshot, Severity,
)
from app.attendance.exit_authorization_eval import _authorized_presence, _merge_intervals
from app.attendance.models import MarkJustification as MarkJustificationRow


def _clip_day(row: MarkJustificationRow, day) -> tuple[datetime, datetime] | None:
    start = datetime.combine(day, time.min)
    end = start + timedelta(days=1)
    clipped_start = max(row.starts_at, start)
    clipped_end = min(row.ends_at, end)
    if clipped_start < clipped_end:
        return clipped_start, clipped_end
    return None


def _observation(row: MarkJustificationRow, clipped: tuple[datetime, datetime]) -> str:
    start, end = clipped
    start_text = start.strftime('%H:%M')
    end_text = end.strftime('%H:%M')
    if end.date() > start.date():
        start_text = start.strftime('%d/%m %H:%M')
        end_text = end.strftime('%d/%m %H:%M')
    return f'Justificativo — {row.reason} ({start_text}–{end_text})'


def _event_in_interval(event, clipped_start, clipped_end) -> bool:
    return clipped_start <= event.expected_at <= clipped_end


def _mark_presence_intervals(day: DailyEvaluation, events) -> list[tuple[datetime, datetime]]:
    pairs = ((EventKind.MORNING_ENTRY, day.morning_entry, EventKind.MORNING_EXIT, day.morning_exit),)
    if len(events) > 2:
        pairs = (
            (EventKind.MORNING_ENTRY, day.morning_entry, EventKind.MORNING_EXIT, day.morning_exit),
            (EventKind.AFTERNOON_ENTRY, day.afternoon_entry, EventKind.FINAL_EXIT, day.final_exit),
        )
    intervals = []
    for _entry_kind, entry_stamp, _exit_kind, exit_stamp in pairs:
        if entry_stamp is not None and exit_stamp is not None:
            intervals.append((entry_stamp, exit_stamp))
    return intervals


def _justified_absence_seconds(day: DailyEvaluation, ranges) -> int | None:
    events = day.schedule.events if day.schedule else ()
    expected_intervals = _expected_work_intervals(events)
    if not expected_intervals:
        return day.absence_seconds
    presence = _mark_presence_intervals(day, events)
    for _row, (clip_start, clip_end) in ranges:
        presence.extend(_authorized_presence(clip_start, clip_end, expected_intervals))
    presence = _merge_intervals(presence)
    if not presence:
        return sum(max(0, int((end - start).total_seconds())) for start, end in expected_intervals)
    return _absence_seconds(expected_intervals, presence)


def apply_mark_justifications(
        day: DailyEvaluation, rows: list[MarkJustificationRow] | None) -> DailyEvaluation:
    active = [row for row in (rows or []) if row.is_active]
    if not active or day.schedule is None or not day.schedule.events:
        if not active:
            return day
        snapshots = tuple(
            MarkJustificationSnapshot(
                id=row.id, starts_at=row.starts_at, ends_at=row.ends_at,
                reason=row.reason, observation=_observation(row, clipped),
            )
            for row in active
            if (clipped := _clip_day(row, day.date)) is not None
        )
        if not snapshots:
            return day
        observations = [snapshot.observation for snapshot in snapshots]
        return day.model_copy(update={
            'mark_justifications': snapshots,
            'mark_justification_observation': ' | '.join(observations),
        })

    active = sorted(active, key=lambda row: row.starts_at)
    ranges = []
    for row in active:
        clipped = _clip_day(row, day.date)
        if clipped is not None:
            ranges.append((row, clipped))

    if not ranges:
        return day

    updated_events = []
    justified_missing: list[str] = []
    for assessment in day.events:
        biometric_justified = assessment.biometric_justified
        if assessment.record_id is None and assessment.association == 'MISSING':
            for row, (clip_start, clip_end) in ranges:
                if _event_in_interval(assessment.expected, clip_start, clip_end):
                    biometric_justified = True
                    justified_missing.append(assessment.expected.kind.value)
                    break
        updated_events.append(assessment.model_copy(update={'biometric_justified': biometric_justified}))

    absence_seconds = _justified_absence_seconds(day, ranges)

    filtered_incidents = []
    for incident in day.incidents:
        if incident.type is IncidentType.MISSING_MARK and incident.event_kind:
            event = next((item.expected for item in day.events
                          if item.expected.kind == incident.event_kind), None)
            if event is not None and any(
                    _event_in_interval(event, clip_start, clip_end)
                    for _, (clip_start, clip_end) in ranges):
                continue
        if incident.type is IncidentType.ABSENCE:
            if absence_seconds is None or absence_seconds == 0:
                continue
        filtered_incidents.append(incident)

    last_row = ranges[-1][0]
    snapshots = tuple(
        MarkJustificationSnapshot(
            id=row.id, starts_at=row.starts_at, ends_at=row.ends_at,
            reason=row.reason,
            observation=_observation(row, clipped),
            justified_missing_events=tuple(justified_missing) if row is last_row else (),
        )
        for row, clipped in ranges
    )
    observations = [snapshot.observation for snapshot in snapshots]

    severities = {incident.severity for incident in filtered_incidents}
    penalizable = severities & {Severity.ANOMALY, Severity.OBSERVATION}
    if day.status is DayStatus.IN_PROGRESS:
        status = DayStatus.IN_PROGRESS
    elif justified_missing and not penalizable:
        status = DayStatus.JUSTIFIED
    elif Severity.ANOMALY in severities:
        status = DayStatus.ANOMALY
    elif Severity.OBSERVATION in severities:
        status = DayStatus.OBSERVATION
    else:
        status = day.status

    return day.model_copy(update={
        'status': status,
        'events': tuple(updated_events),
        'incidents': tuple(filtered_incidents),
        'absence_seconds': absence_seconds if absence_seconds is not None else None,
        'absence_minutes': _minutes(absence_seconds) if absence_seconds is not None else None,
        'mark_justifications': snapshots,
        'mark_justification_observation': ' | '.join(observations),
    })