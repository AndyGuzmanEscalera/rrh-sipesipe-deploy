import 'dart:convert';
import 'dart:io';

import 'attendance_models.dart';
import 'attendance_pdf.dart';
import 'work_shift.dart';

Future<void> main(List<String> args) async {
  if (args.length != 1) {
    stderr.writeln('Se requiere la ruta al escudo institucional.');
    exitCode = 64;
    return;
  }
  final input = jsonDecode(await stdin.transform(utf8.decoder).join())
      as Map<String, dynamic>;
  final report = AttendanceReport.fromJson(input['report']);
  final shift = WorkShift.fromJson(input['shift']);
  final schedules = (input['schedules'] as List)
      .map((item) => SpecialSchedule.fromJson(item))
      .toList();
  final output = await buildAttendancePdf(
    report, shift, await File(args.single).readAsBytes(),
    institutionalSchedules: schedules,
  );
  stdout.add(output);
  await stdout.flush();
}
