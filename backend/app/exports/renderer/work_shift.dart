class ShiftBlock {
  const ShiftBlock(this.entry, this.exit, this.tolerance,
      {this.startsNextDay = false, this.endsNextDay = false});

  ShiftBlock.fromJson(Map<String, dynamic> json)
      : this(json['entry_time'] as String, json['exit_time'] as String,
            json['entry_tolerance'] as int?,
            startsNextDay: json['starts_next_day'] == true,
            endsNextDay: json['ends_next_day'] == true);

  final String entry, exit;
  final int? tolerance;
  final bool startsNextDay, endsNextDay;
  String get hours =>
      '$entry${startsNextDay ? ' (+1 día)' : ''}–$exit${endsNextDay ? ' (+1 día)' : ''}';

  Map<String, Object?> toJson() => {
        'entry_time': entry,
        'exit_time': exit,
        'entry_tolerance': tolerance ?? 0,
        'starts_next_day': startsNextDay,
        'ends_next_day': endsNextDay,
      };
}

class WorkShift {
  WorkShift.fromJson(Map<String, dynamic> json)
      : id = json['id'] as String,
        name = json['name'] as String,
        description = json['description'] as String?,
        active = json['is_active'] == true,
        assignedCount = json['assigned_count'] as int? ?? 0,
        effectiveFrom =
            DateTime.parse(json['schedule_effective_from'] as String),
        blocks = (json['blocks'] as List)
            .map((item) =>
                ShiftBlock.fromJson(Map<String, dynamic>.from(item as Map)))
            .toList(growable: false);

  final String id, name;
  final String? description;
  final bool active;
  final int assignedCount;
  final DateTime effectiveFrom;
  final List<ShiftBlock> blocks;
}

class EmployeeShiftSnapshot {
  const EmployeeShiftSnapshot({required this.shiftId, required this.shiftName});

  factory EmployeeShiftSnapshot.fromJson(Map<String, dynamic> json) =>
      EmployeeShiftSnapshot(
        shiftId: json['shift_id'] as String,
        shiftName: json['shift_name'] as String? ?? 'Turno',
      );

  final String shiftId;
  final String shiftName;
}

class EmployeeShiftAssignment {
  EmployeeShiftAssignment.fromJson(Map<String, dynamic> json)
      : employeeId = json['funcionario_id_external'] as String,
        shiftId = json['shift_id'] as String,
        from = DateTime.parse(json['valid_from'] as String),
        to = DateTime.tryParse(json['valid_to'] as String? ?? '');

  final String employeeId, shiftId;
  final DateTime from;
  final DateTime? to;

  bool activeOn(DateTime day) =>
      !from.isAfter(day) && (to == null || !to!.isBefore(day));
}

class BulkShiftAssignmentResult {
  BulkShiftAssignmentResult({
    required this.effectiveFrom,
    required this.shiftId,
    required this.succeeded,
    required this.failed,
    required this.total,
    required this.successCount,
    required this.failedCount,
  });

  factory BulkShiftAssignmentResult.fromJson(Map<String, dynamic> json) {
    final succeeded =
        List<String>.from(json['succeeded'] as List? ?? const []);
    final failed = (json['failed'] as List? ?? const [])
        .map((row) => BulkShiftAssignmentFailure.fromJson(
            Map<String, dynamic>.from(row as Map)))
        .toList();
    final summary = json['summary'] as Map?;
    return BulkShiftAssignmentResult(
      effectiveFrom: json['effective_from'] as String?,
      shiftId: json['shift_id'] as String?,
      succeeded: succeeded,
      failed: failed,
      total: summary?['total'] as int? ?? succeeded.length + failed.length,
      successCount:
          summary?['succeeded'] as int? ?? succeeded.length,
      failedCount: summary?['failed'] as int? ?? failed.length,
    );
  }

  final String? effectiveFrom, shiftId;
  final List<String> succeeded;
  final List<BulkShiftAssignmentFailure> failed;
  final int total, successCount, failedCount;
}

class BulkShiftAssignmentFailure {
  BulkShiftAssignmentFailure.fromJson(Map<String, dynamic> json)
      : employeeId = json['employee_id'] as String,
        message = json['message'] as String? ?? 'Error desconocido';

  final String employeeId, message;
}
