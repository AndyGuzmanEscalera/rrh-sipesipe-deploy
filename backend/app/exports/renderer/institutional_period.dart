import 'package:intl/intl.dart';
import 'attendance_models.dart';

class InstitutionalPeriodRow {
  const InstitutionalPeriodRow({
    required this.date,
    required this.kind,
    required this.detail,
  });

  final DateTime date;
  final String kind;
  final String detail;
}

List<InstitutionalPeriodRow> institutionalPeriodRows({
  required List<SpecialSchedule> schedules,
  required List<ServerAttendanceDay> days,
}) {
  final byDate = <String, InstitutionalPeriodRow>{};
  final dateKey = DateFormat('yyyy-MM-dd');
  for (final schedule in schedules.where((row) => row.isActive)) {
    byDate[dateKey.format(schedule.date)] = InstitutionalPeriodRow(
      date: schedule.date,
      kind: 'Jornada especial',
      detail: '${schedule.reason} · ${schedule.scheduleLabel}',
    );
  }
  for (final day in days) {
    final key = dateKey.format(day.date);
    final embedded = day.specialSchedule;
    if (embedded != null && !byDate.containsKey(key)) {
      byDate[key] = InstitutionalPeriodRow(
        date: day.date,
        kind: 'Jornada especial',
        detail: '${embedded.reason} · ${embedded.scheduleLabel}',
      );
    }
    if (day.nonWorking) {
      byDate[key] = InstitutionalPeriodRow(
        date: day.date,
        kind: 'Dia no laborable',
        detail: day.shift ?? 'Sin jornada laboral confirmada',
      );
    }
  }
  final rows = byDate.values.toList()
    ..sort((a, b) => a.date.compareTo(b.date));
  return rows;
}