import 'package:intl/intl.dart';
import 'attendance_models.dart';

const attendanceMonths = [
  'Enero',
  'Febrero',
  'Marzo',
  'Abril',
  'Mayo',
  'Junio',
  'Julio',
  'Agosto',
  'Septiembre',
  'Octubre',
  'Noviembre',
  'Diciembre'
];

/// Texto de observaciones para PDF (misma fuente que la grilla, en una línea).
String attendancePdfObservations(ServerAttendanceDay day) {
  final text = attendanceObservations(day);
  if (text == '—') return '-';
  return text.replaceAll('\n', ' | ');
}

String attendanceExitSheetObservation(ServerAttendanceDay day) {
  final parts = day.exitAuthorizations
      .where((auth) => auth.isActive)
      .map((auth) {
        final text = auth.observation.trim();
        if (text.isNotEmpty) return text;
        return auth.reason.trim();
      })
      .where((text) => text.isNotEmpty);
  if (parts.isNotEmpty) return parts.join(' | ');
  final legacy = day.justificationObservation?.trim();
  if (legacy != null && legacy.isNotEmpty) return legacy;
  return '-';
}

bool attendanceShowDayPending(ServerAttendanceDay day, String key) {
  if (key != 'biometric_coverage') return true;
  if (day.status == 'NORMAL' && day.records.isNotEmpty) return false;
  if (day.status == 'IN_PROGRESS') return false;
  return true;
}

List<String> attendanceReportPendingKeys(List<String> pending) =>
    List<String>.unmodifiable(pending);

String attendanceEvaluatedMark(
  ServerAttendanceDay day,
  DateTime? stamp,
  String eventKind,
) {
  final justified = day.isBiometricJustifiedKind(eventKind);
  if (stamp == null) {
    return justified ? 'Justif. biom.' : '—';
  }
  final base = attendanceTime(stamp,
      seconds: false);
  if (!justified) return base;
  return '$base · justif.';
}

String attendanceObservations(ServerAttendanceDay day) {
  final exitSheet = day.justificationObservation?.trim();
  final markJust = day.markJustificationObservation?.trim();
  final messages = {
    if (exitSheet != null && exitSheet.isNotEmpty) exitSheet,
    if (markJust != null && markJust.isNotEmpty) markJust,
    for (final incident in day.incidents) incident.description,
    for (final suggestion in day.suggestions) suggestion.description,
    for (final pending in day.pending)
      if (attendanceShowDayPending(day, pending))
        attendanceDependency(pending),
  };
  return messages.isEmpty ? '—' : messages.join('\n');
}

String attendanceTime(DateTime? value, {bool seconds = false}) => value == null
    ? '—'
    : DateFormat(seconds ? 'HH:mm:ss' : 'HH:mm').format(value);
String attendanceMinutes(double? value) =>
    value == null ? '—' : NumberFormat('0.##').format(value);
String attendanceDate(DateTime value) => DateFormat('dd/MM/yyyy').format(value);
String attendancePeriod(AttendancePeriod? period, bool confirmed) => period ==
        null
    ? 'Período pendiente'
    : '${attendanceDate(period.start)} al ${attendanceDate(period.endExclusive.subtract(const Duration(days: 1)))}${confirmed ? '' : ' · provisional'}';
String attendanceStatusLabel(String status) =>
    const {
      'NORMAL': 'Normal',
      'OBSERVATION': 'Observación',
      'ANOMALY': 'Anomalía',
      'NO_DATA': 'Sin datos',
      'IN_PROGRESS': 'En curso',
      'JUSTIFIED': 'Justificado',
    }[status] ??
    'Sin clasificar';
String attendanceDependency(String key) =>
    const {
      'confirmed_contract_period_policy':
          'Política de corte contractual pendiente',
      'confirmed_contract_period_semantics':
          'Semántica del período contractual sin confirmar',
      'employee_contract_assignment':
          'Contratos y asignaciones de funcionarios pendientes',
      'employee_shift_source': 'Falta un horario para evaluar la asistencia',
      'association_windows': 'Ventanas de asociación de marcaciones pendientes',
      'attendance_parameters': 'Parámetros de asistencia sin configurar',
      'biometric_coverage':
          'Cobertura de marcaciones incompleta o todavía abierta',
      'confirmed_work_calendar':
          'Calendario laboral sin confirmar para estas fechas',
      'overnight_shift_policy': 'Reglas de turnos nocturnos pendientes',
      'biometric_employee_link':
          'Vínculo explícito entre biométrico y funcionario pendiente',
      'exit_tolerance_semantics':
          'Aplicación de tolerancia de salida pendiente',
      'absence_policy': 'Política de ausencias pendiente',
      'overtime_policy': 'Política de horas extra pendiente',
    }[key] ??
    'Configuración pendiente: ${key.replaceAll('_', ' ')}';
String attendanceIncidentLabel(String key) =>
    const {
      'LATE': 'Atraso',
      'LATE_RETURN': 'Retorno tardío',
      'EARLY_EXIT': 'Salida anticipada',
      'MISSING_MARK': 'Marcación faltante',
      'EXTRA_MARK': 'Marcación adicional',
      'POSSIBLE_DUPLICATE': 'Posible duplicado',
      'INTERMEDIATE_EXIT': 'Posible salida intermedia',
      'MINIMUM_BREAK_VIOLATION': 'Intervalo menor al mínimo',
      'INCONSISTENT_SEQUENCE': 'Secuencia por revisar',
      'ABSENCE': 'Posible ausencia durante la jornada',
      'MULTIPLE_MARKS': 'Marcaciones adicionales en salida',
    }[key] ??
    key;
