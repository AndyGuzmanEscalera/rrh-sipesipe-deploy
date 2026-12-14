/// Immutable presentation data mapped from the actual RRHH API contracts.
/// No attendance classification, matching, time penalties or raw-code inference.
typedef AttendanceJson = Map<String, dynamic>;
List<AttendanceJson> _rows(dynamic value) => (value as List? ?? const [])
    .map((e) => Map<String, dynamic>.from(e as Map))
    .toList(growable: false);
List<String> _strings(dynamic value) =>
    (value as List? ?? const []).cast<String>();
DateTime? _date(dynamic value) =>
    value == null ? null : DateTime.parse(value as String);
double? _number(dynamic value) => (value as num?)?.toDouble();
int _count(AttendanceJson json, String key) =>
    (json[key] as num?)?.toInt() ?? 0;

class AttendanceFilter {
  const AttendanceFilter(
      {required this.contractId, required this.year, required this.month});
  final String contractId;
  final int year, month;
}

class AttendanceContract {
  const AttendanceContract({required this.id, required this.name});
  final String id, name;
  factory AttendanceContract.fromJson(AttendanceJson j) =>
      AttendanceContract(id: j['id'] as String, name: j['name'] as String);
}

class AttendanceContracts {
  AttendanceContracts.fromJson(AttendanceJson j)
      : items = List.unmodifiable(
            _rows(j['items']).map(AttendanceContract.fromJson)),
        pending = List.unmodifiable(_strings(j['pending_configuration']));
  final List<AttendanceContract> items;
  final List<String> pending;
}

class AttendanceParameters {
  AttendanceParameters.fromJson(AttendanceJson j)
      : seconds = Map.unmodifiable(
            {for (final key in keys) key: (j[key] as num?)?.toInt()}),
        configured = j['configured'] == true,
        updatedAt = _date(j['updated_at']),
        validFrom = _date(j['valid_from']),
        validTo = _date(j['valid_to']);
  static const keys = [
    'morning_entry_tolerance',
    'morning_exit_tolerance',
    'afternoon_entry_tolerance',
    'afternoon_exit_tolerance',
    'minimum_return_interval',
    'duplicate_window'
  ];
  final Map<String, int?> seconds;
  final bool configured;
  final DateTime? updatedAt;
  final DateTime? validFrom, validTo;
}

class BiometricDeviceStatus {
  BiometricDeviceStatus.fromJson(AttendanceJson j)
      : connected = j['connected'] == true,
        apiAvailable = j['api_available'] as bool?,
        deviceConnected = j['device_connected'] as bool?,
        deviceId = j['device_id'] as String,
        model = j['model'] as String?,
        transport = j['transport'] as String?;
  final bool connected;
  final bool? apiAvailable, deviceConnected;
  final String deviceId;
  final String? model, transport;
}

class BiometricSync {
  BiometricSync.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        deviceId = j['device_id'] as String,
        status = j['status'] as String,
        createdAt = _date(j['created_at']),
        startedAt = _date(j['started_at']),
        finishedAt = _date(j['finished_at']),
        downloaded = _count(j, 'downloaded_records'),
        newRecords = _count(j, 'new_records'),
        errorMessage = j['error_message'] as String?;
  final String id, deviceId, status;
  final DateTime? createdAt, startedAt, finishedAt;
  final int downloaded, newRecords;
  final String? errorMessage;
  bool get isActive =>
      const {'pending', 'processing', 'queued', 'running'}.contains(status);
}

class AttendancePeriod {
  AttendancePeriod.fromJson(AttendanceJson j)
      : start = DateTime.parse(j['start_date'] as String),
        endExclusive = DateTime.parse(j['end_exclusive'] as String);
  final DateTime start, endExclusive;
}

class AttendanceEmployee {
  AttendanceEmployee.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        name = j['full_name'] as String,
        document = j['document_number'] as String?,
        itemCode = j['item_code'] as String?,
        unit = j['unit_name'] as String?,
        position = j['position_name'] as String?,
        contract = j['contract_type_name'] as String?,
        isActive = j['is_active'] as bool? ?? true;
  final String id, name;
  final String? document, itemCode, unit, position, contract;
  final bool isActive;
}

class AttendanceSummary {
  AttendanceSummary.fromJson(AttendanceJson j)
      : evaluated = _count(j, 'days_evaluated'),
        normal = _count(j, 'normal_days'),
        observations = _count(j, 'observation_days'),
        anomalies = _count(j, 'anomaly_days'),
        noData = _count(j, 'no_data_days'),
        records = _count(j, 'total_records'),
        incidents = _count(j, 'total_incidents'),
        lateMinutes = _number(j['total_late_minutes']),
        earlyMinutes = _number(j['total_early_exit_minutes']),
        grossEarlyMinutes = _number(j['total_gross_early_exit_minutes']),
        absenceMinutes = _number(j['total_absence_minutes']),
        overtimeMinutes = _number(j['total_overtime_minutes']),
        totalsComplete = j['totals_complete'] == true;
  final int evaluated,
      normal,
      observations,
      anomalies,
      noData,
      records,
      incidents;
  final double? lateMinutes,
      earlyMinutes,
      grossEarlyMinutes,
      absenceMinutes,
      overtimeMinutes;
  final bool totalsComplete;
}

class AttendanceEmployeeResult {
  AttendanceEmployeeResult.fromJson(AttendanceJson j)
      : employee = AttendanceEmployee.fromJson(
            Map<String, dynamic>.from(j['employee'] as Map)),
        summary = j['summary'] == null
            ? null
            : AttendanceSummary.fromJson(
                Map<String, dynamic>.from(j['summary'] as Map)),
        status = j['status'] as String? ?? 'UNKNOWN',
        ready = j['ready'] == true,
        shifts = List.unmodifiable(
            _rows(j['shifts']).map((e) => e['name'] as String));
  final AttendanceEmployee employee;
  final AttendanceSummary? summary;
  final String status;
  final bool ready;
  final List<String> shifts;
}

class AttendanceGeneration {
  AttendanceGeneration.fromJson(AttendanceJson j)
      : ready = j['ready'] == true,
        periodConfirmed = j['period_confirmed'] == true,
        period = j['period'] == null
            ? null
            : AttendancePeriod.fromJson(
                Map<String, dynamic>.from(j['period'] as Map)),
        pending = List.unmodifiable(_strings(j['pending_configuration'])),
        employees = List.unmodifiable(
            _rows(j['employees']).map(AttendanceEmployeeResult.fromJson)),
        message = j['message'] as String? ?? '',
        coverage = j['biometric_coverage'] as String? ?? 'unknown';
  final bool ready, periodConfirmed;
  final AttendancePeriod? period;
  final List<String> pending;
  final List<AttendanceEmployeeResult> employees;
  final String message, coverage;
}

class AttendanceMark {
  AttendanceMark.fromJson(AttendanceJson j)
      : timestamp = DateTime.parse(j['timestamp'] as String),
        recordId = j['record_id'] as String,
        status = j['status'] as int?,
        punch = j['punch'] as int?,
        uid = j['uid'] as int?,
        sourceFileName = j['source_file_name'] as String?,
        importBatchId = j['import_batch_id'] as String?,
        source = j['source'] as String;
  final DateTime timestamp;
  final String recordId, source;
  final int? status, punch, uid;
  final String? sourceFileName, importBatchId;
}

class ServerAttendanceSuggestion {
  ServerAttendanceSuggestion.fromJson(AttendanceJson j)
      : description = j['description'] as String,
        recordIds = List.unmodifiable(_strings(j['record_ids'])),
        suggestedRecordId = j['suggested_record_id'] as String?;
  final String description;
  final List<String> recordIds;
  final String? suggestedRecordId;
}

class ServerExitAuthorization {
  ServerExitAuthorization.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        authorizedFrom = DateTime.parse(j['authorized_from'] as String),
        authorizedTo = DateTime.parse(j['authorized_to'] as String),
        reason = j['reason'] as String,
        reasonCode = j['reason_code'] as String?,
        modality = j['modality'] as String? ?? 'hours',
        detail = j['detail'] as String?,
        sheetNumber = j['sheet_number'] as String?,
        isActive = j['is_active'] as bool? ?? true,
        observation = j['observation'] as String? ?? '',
        justifiedMissingEvents = List.unmodifiable(
            _strings(j['justified_missing_events'] ?? j['justified_missing']));
  final String id, reason, observation;
  final String? reasonCode, modality, detail;
  final DateTime authorizedFrom, authorizedTo;
  final String? sheetNumber;
  final bool isActive;
  final List<String> justifiedMissingEvents;
}

class ServerAttendanceIncident {
  ServerAttendanceIncident.fromJson(AttendanceJson j)
      : type = j['type'] as String,
        severity = j['severity'] as String,
        description = j['description'] as String,
        minutes = _number(j['minutes']),
        recordIds = List.unmodifiable(_strings(j['record_ids'])),
        suggestion = j['suggestion'] == null
            ? null
            : ServerAttendanceSuggestion.fromJson(
                Map<String, dynamic>.from(j['suggestion'] as Map));
  final String type, severity, description;
  final double? minutes;
  final List<String> recordIds;
  final ServerAttendanceSuggestion? suggestion;
}

class ServerDaySpecialSchedule {
  ServerDaySpecialSchedule.fromJson(AttendanceJson j)
      : reason = j['reason'] as String,
        shiftType = j['shift_type'] as String,
        entryTime = j['entry_time'] as String,
        exitTime = j['exit_time'] as String,
        secondEntryTime = j['second_entry_time'] as String?,
        secondExitTime = j['second_exit_time'] as String?;
  final String reason, shiftType, entryTime, exitTime;
  final String? secondEntryTime, secondExitTime;

  String get scheduleLabel {
    if (shiftType != 'split') return '$entryTime - $exitTime';
    return '$entryTime - $exitTime / $secondEntryTime - $secondExitTime';
  }
}

class ServerAttendanceDay {
  ServerAttendanceDay.fromJson(AttendanceJson j)
      : date = DateTime.parse(j['date'] as String),
        status = j['status'] as String,
        shift = j['schedule'] == null
            ? null
            : (j['schedule'] as Map)['name'] as String?,
        scheduleShiftId = (j['schedule'] as Map?)?['shift_id'] as String?,
        nonWorking = (j['schedule'] as Map?)?['shift_id'] == 'nonworking',
        specialSchedule = j['special_schedule'] == null
            ? null
            : ServerDaySpecialSchedule.fromJson(
                Map<String, dynamic>.from(j['special_schedule'] as Map)),
        expectedTimes = List.unmodifiable(j['schedule'] == null
            ? <DateTime>[]
            : _rows((j['schedule'] as Map)['events'])
                .map((e) => DateTime.parse(e['expected_at'] as String))),
        crossDay = (j['schedule'] as Map?)?['cross_day'] == true,
        eventKinds = List.unmodifiable(_rows((j['schedule'] as Map?)?['events'])
            .map((event) => event['kind'] as String)),
        evaluatedRecordKinds = Map.unmodifiable({
          for (final event in _rows(j['events']))
            if (event['record_id'] case final String recordId)
              if ((event['expected'] as Map?)?['kind'] case final String kind)
                recordId: kind,
        }),
        manualDecisions = Map.unmodifiable(Map<String, String>.from(
            j['manual_decisions'] as Map? ?? const {})),
        workdayMarksActive = j['workday_marks_active'] as bool? ?? true,
        entryTolerances = _entryTolerances(j),
        morningEntry = _date(j['morning_entry']),
        morningExit = _date(j['morning_exit']),
        afternoonEntry = _date(j['afternoon_entry']),
        finalExit = _date(j['final_exit']),
        lateMinutes = _number(j['late_minutes']),
        earlyMinutes = _number(j['early_exit_minutes']),
        grossEarlyMinutes = _number(j['gross_early_exit_minutes']),
        absenceMinutes = _number(j['absence_minutes']),
        nonEvaluableMinutes = _number(j['non_evaluable_minutes']),
        overtimeMinutes = _number(j['overtime_minutes']),
        records = List.unmodifiable(
            _rows(j['original_records']).map(AttendanceMark.fromJson).toList()
              ..sort((a, b) => a.timestamp.compareTo(b.timestamp))),
        excludedRecordIds =
            List.unmodifiable(_strings(j['excluded_record_ids'])),
        incidents = List.unmodifiable(
            _rows(j['incidents']).map(ServerAttendanceIncident.fromJson)),
        suggestions = List.unmodifiable(
            _rows(j['suggestions']).map(ServerAttendanceSuggestion.fromJson)),
        pending = List.unmodifiable(_strings(j['pending_configuration'])),
        exitAuthorizations = _exitAuthorizations(j),
        justificationObservation = j['justification_observation'] as String?,
        markJustificationObservation =
            j['mark_justification_observation'] as String?,
        biometricJustifiedKinds = List.unmodifiable(_rows(j['events'])
            .where((event) => event['biometric_justified'] == true)
            .map((event) =>
                ((event['expected'] as Map?)?['kind'] as String?) ?? '')
            .where((kind) => kind.isNotEmpty));

  static List<ServerExitAuthorization> _exitAuthorizations(AttendanceJson j) {
    final rows = _rows(j['exit_authorizations']);
    if (rows.isNotEmpty) {
      return List.unmodifiable(
          rows.map((row) => ServerExitAuthorization.fromJson(row)).toList());
    }
    if (j['exit_authorization'] == null) return const [];
    return [
      ServerExitAuthorization.fromJson(
          Map<String, dynamic>.from(j['exit_authorization'] as Map))
    ];
  }

  static List<num> _entryTolerances(AttendanceJson json) {
    final schedule = json['schedule'] as Map?;
    final parameters = json['parameters_snapshot'] as Map?;
    if (schedule == null || parameters == null) return const [];
    return [
      for (final event in _rows(schedule['events']))
        if ((event['kind'] as String).endsWith('_entry'))
          ((parameters['${event['kind']}_tolerance'] as num?) ?? 0) / 60,
    ].map((value) => value == value.toInt() ? value.toInt() : value).toList();
  }

  final DateTime date;
  final String status;
  final String? shift;
  final String? scheduleShiftId;
  final bool nonWorking;
  final ServerDaySpecialSchedule? specialSchedule;
  final List<DateTime> expectedTimes;
  final List<num> entryTolerances;
  final bool crossDay;
  final List<String> eventKinds;
  final Map<String, String> evaluatedRecordKinds;
  final Map<String, String> manualDecisions;
  final bool workdayMarksActive;
  final DateTime? morningEntry, morningExit, afternoonEntry, finalExit;
  final double? lateMinutes,
      earlyMinutes,
      grossEarlyMinutes,
      absenceMinutes,
      nonEvaluableMinutes,
      overtimeMinutes;
  final List<AttendanceMark> records;

  /// Marcas desactivadas por el usuario: siguen visibles, pero no se evaluan.
  final List<String> excludedRecordIds;
  final List<ServerAttendanceIncident> incidents;
  final List<ServerAttendanceSuggestion> suggestions;
  final List<String> pending;
  final List<ServerExitAuthorization> exitAuthorizations;
  final String? justificationObservation;
  final String? markJustificationObservation;
  final List<String> biometricJustifiedKinds;

  bool isBiometricJustifiedKind(String kind) =>
      biometricJustifiedKinds.contains(kind);

  ServerExitAuthorization? get exitAuthorization =>
      exitAuthorizations.isEmpty ? null : exitAuthorizations.last;
}

class ServerAttendanceCalendarDay {
  ServerAttendanceCalendarDay.fromJson(AttendanceJson j)
      : date = DateTime.parse(j['date'] as String),
        status = j['status'] as String,
        totalRecords = _count(j, 'total_records'),
        firstMark = _date(j['first_mark']),
        lastMark = _date(j['last_mark']),
        incidentCount = _count(j, 'incident_count');
  final DateTime date;
  final String status;
  final int totalRecords, incidentCount;
  final DateTime? firstMark, lastMark;
}

class AttendanceReport {
  AttendanceReport.fromJson(AttendanceJson j)
      : ready = j['ready'] == true,
        singleShift = j['single_shift'] == true,
        periodConfirmed = j['period_confirmed'] == true,
        employee = AttendanceEmployee.fromJson(
            Map<String, dynamic>.from(j['employee'] as Map)),
        period = j['period'] == null
            ? null
            : AttendancePeriod.fromJson(
                Map<String, dynamic>.from(j['period'] as Map)),
        summary = j['summary'] == null
            ? null
            : AttendanceSummary.fromJson(
                Map<String, dynamic>.from(j['summary'] as Map)),
        shifts = List.unmodifiable(
            _rows(j['shifts']).map((e) => e['name'] as String)),
        currentShift = j['current_shift'] == null
            ? null
            : (j['current_shift'] as Map)['name'] as String?,
        configuredShifts =
            List.unmodifiable(_strings(j['configured_shift_names'])),
        pending = List.unmodifiable(_strings(j['pending_configuration'])),
        pendingPolicies = List.unmodifiable(_strings(j['pending_policies'])),
        days = List.unmodifiable(
            _rows(j['days']).map(ServerAttendanceDay.fromJson)),
        calendar = List.unmodifiable(
            _rows(j['calendar']).map(ServerAttendanceCalendarDay.fromJson));
  final bool ready, singleShift, periodConfirmed;
  final AttendanceEmployee employee;
  final AttendancePeriod? period;
  final AttendanceSummary? summary;
  final List<String> shifts, configuredShifts, pending, pendingPolicies;
  final String? currentShift;
  final List<ServerAttendanceDay> days;
  final List<ServerAttendanceCalendarDay> calendar;
}

/// Jornada institucional (calendario institucional) para una fecha.
class SpecialSchedule {
  SpecialSchedule.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        date = DateTime.parse(j['date'] as String),
        reason = j['reason'] as String,
        shiftType = j['shift_type'] as String,
        shiftIds = List.unmodifiable(_strings(j['shift_ids'])),
        shiftScopeLabel = _shiftScopeLabel(j),
        entryTime = j['entry_time'] as String,
        exitTime = j['exit_time'] as String,
        secondEntryTime = j['second_entry_time'] as String?,
        secondExitTime = j['second_exit_time'] as String?,
        entryTolerance = (j['entry_tolerance'] as num?)?.toInt() ?? 0,
        exitTolerance = (j['exit_tolerance'] as num?)?.toInt() ?? 0,
        secondEntryTolerance =
            (j['second_entry_tolerance'] as num?)?.toInt() ?? 0,
        secondExitTolerance =
            (j['second_exit_tolerance'] as num?)?.toInt() ?? 0,
        isActive = j['is_active'] == true,
        createdAt = _date(j['created_at']),
        updatedAt = _date(j['updated_at']);
  final String id;
  final DateTime date;
  final String reason;
  final String shiftType;
  final List<String> shiftIds;
  final String shiftScopeLabel;
  final String entryTime;
  final String exitTime;
  final String? secondEntryTime;
  final String? secondExitTime;
  final int entryTolerance;
  final int exitTolerance;
  final int secondEntryTolerance;
  final int secondExitTolerance;
  final bool isActive;
  final DateTime? createdAt;
  final DateTime? updatedAt;

  static String _shiftScopeLabel(AttendanceJson json) {
    final explicit = json['shift_scope_label'] as String?;
    if (explicit != null && explicit.trim().isNotEmpty) return explicit.trim();
    final ids = _strings(json['shift_ids']);
    if (ids.isEmpty) return 'Todos los turnos';
    return ids.length == 1 ? '1 turno' : '${ids.length} turnos';
  }

  bool get isSplit => shiftType == 'split';

  /// Horario visible: un turno o dos, según la jornada institucional.
  String get scheduleLabel {
    if (!isSplit) return '$entryTime - $exitTime';
    return '$entryTime - $exitTime / $secondEntryTime - $secondExitTime';
  }
}

/// Cambio registrado sobre una jornada institucional.
class SpecialScheduleAudit {
  SpecialScheduleAudit.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        action = j['action'] as String,
        actorUserId = j['actor_user_id_external'] as String?,
        detail = Map.unmodifiable(
            Map<String, dynamic>.from((j['detail'] as Map?) ?? const {})),
        createdAt = _date(j['created_at']);
  final String id;
  final String action;
  final String? actorUserId;
  final Map<String, dynamic> detail;
  final DateTime? createdAt;
}

/// Papeleta de salida en el listado administrativo global.
class AdminExitSlip {
  AdminExitSlip.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        employeeId = j['employee_id'] as String,
        employeeName = j['employee_name'] as String?,
        employeeCi = j['employee_ci'] as String?,
        contractType = j['contract_type'] as String?,
        attendanceDate = j['attendance_date'] == null
            ? null
            : DateTime.parse(j['attendance_date'] as String),
        authorizedFrom = DateTime.parse(j['authorized_from'] as String),
        authorizedTo = DateTime.parse(j['authorized_to'] as String),
        reason = j['reason'] as String,
        reasonCode = j['reason_code'] as String?,
        modality = j['modality'] as String? ?? 'hours',
        detail = j['detail'] as String?,
        sheetNumber = j['sheet_number'] as String?,
        isActive = j['is_active'] as bool? ?? true,
        observation = j['observation'] as String? ?? '';

  final String id;
  final String employeeId;
  final String? employeeName;
  final String? employeeCi;
  final String? contractType;
  final DateTime? attendanceDate;
  final DateTime authorizedFrom;
  final DateTime authorizedTo;
  final String reason;
  final String? reasonCode;
  final String modality;
  final String? detail;
  final String? sheetNumber;
  final bool isActive;
  final String observation;
}

/// Justificativo de marcación biométrica (mantenimiento).
class MarkJustification {
  MarkJustification.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        startsAt = DateTime.parse(j['starts_at'] as String),
        endsAt = DateTime.parse(j['ends_at'] as String),
        reason = j['reason'] as String,
        scopeType = j['scope_type'] as String,
        recipientCount = (j['recipient_count'] as num?)?.toInt(),
        shiftIds = List.unmodifiable(_strings(j['shift_ids'])),
        employeeIds = List.unmodifiable(_strings(j['employee_ids'])),
        isActive = j['is_active'] as bool? ?? true,
        createdAt = _date(j['created_at']),
        updatedAt = _date(j['updated_at']),
        voidedAt = _date(j['voided_at']);

  final String id;
  final DateTime startsAt;
  final DateTime endsAt;
  final String reason;
  final String scopeType;
  final int? recipientCount;
  final List<String> shiftIds;
  final List<String> employeeIds;
  final bool isActive;
  final DateTime? createdAt;
  final DateTime? updatedAt;
  final DateTime? voidedAt;

  String get scopeLabel => switch (scopeType) {
        'all_active' => 'Todos los funcionarios activos',
        'shifts' => 'Por turnos',
        'employees' => 'Por funcionarios',
        _ => scopeType,
      };
}

class MarkJustificationAudit {
  MarkJustificationAudit.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        action = j['action'] as String,
        actorUserId = j['actor_user_id_external'] as String?,
        detail = Map.unmodifiable(
            Map<String, dynamic>.from((j['detail'] as Map?) ?? const {})),
        createdAt = _date(j['created_at']);

  final String id;
  final String action;
  final String? actorUserId;
  final Map<String, dynamic> detail;
  final DateTime? createdAt;
}

class BulkExportContractStat {
  BulkExportContractStat.fromJson(AttendanceJson j)
      : contractType = j['contract_type'] as String,
        count = (j['count'] as num?)?.toInt() ?? 0;

  final String contractType;
  final int count;
}

class BulkExportPreview {
  BulkExportPreview.fromJson(AttendanceJson j)
      : dateFrom = DateTime.parse(j['date_from'] as String),
        dateTo = DateTime.parse(j['date_to'] as String),
        totalEmployees = (j['total_employees'] as num?)?.toInt() ?? 0,
        contracts = List.unmodifiable(
            _rows(j['contracts']).map(BulkExportContractStat.fromJson));

  final DateTime dateFrom;
  final DateTime dateTo;
  final int totalEmployees;
  final List<BulkExportContractStat> contracts;
}

class BulkExportJob {
  BulkExportJob.fromJson(AttendanceJson j)
      : id = j['id'] as String,
        outputFormat = j['output_format'] as String? ?? 'zip',
        filename = j['filename'] as String?,
        status = j['status'] as String,
        dateFrom = DateTime.parse(j['date_from'] as String),
        dateTo = DateTime.parse(j['date_to'] as String),
        contractFilters = List.unmodifiable(_strings(j['contract_filters'])),
        totalEmployees = (j['total_employees'] as num?)?.toInt() ?? 0,
        processedCount = (j['processed_count'] as num?)?.toInt() ?? 0,
        generatedCount = (j['generated_count'] as num?)?.toInt() ?? 0,
        skippedCount = (j['skipped_count'] as num?)?.toInt() ?? 0,
        errorCount = (j['error_count'] as num?)?.toInt() ?? 0,
        incidents = List.unmodifiable(_rows(j['incidents'])),
        errorMessage = j['error_message'] as String?,
        createdAt = _date(j['created_at']),
        startedAt = _date(j['started_at']),
        finishedAt = _date(j['finished_at']),
        expiresAt = _date(j['expires_at']);

  final String id;
  final String outputFormat;
  final String? filename;
  final String status;
  final DateTime dateFrom;
  final DateTime dateTo;
  final List<String> contractFilters;
  final int totalEmployees;
  final int processedCount;
  final int generatedCount;
  final int skippedCount;
  final int errorCount;
  final List<AttendanceJson> incidents;
  final String? errorMessage;
  final DateTime? createdAt;
  final DateTime? startedAt;
  final DateTime? finishedAt;
  final DateTime? expiresAt;

  bool get isActive =>
      const {'pending', 'processing', 'queued', 'running'}.contains(status);
  bool get isCompleted => status == 'completed';
}
