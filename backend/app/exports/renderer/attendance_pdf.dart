import 'dart:typed_data';
import 'package:intl/intl.dart';
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'app_identity.dart';
import 'attendance_models.dart';
import 'attendance_presentation.dart';
import 'institutional_period.dart';
import 'work_shift.dart';

const _ink = PdfColor.fromInt(0xFF172B3B);
const _accent = PdfColor.fromInt(0xFF17635C);
const _muted = PdfColor.fromInt(0xFF4C6270);
const _line = PdfColor.fromInt(0xFFD8E2E6);
const _paper = PdfColor.fromInt(0xFFF3F7F8);

Future<List<int>> buildAttendancePdf(
  AttendanceReport report,
  WorkShift shift,
  Uint8List crestBytes, {
  List<SpecialSchedule> institutionalSchedules = const [],
}) async {
  final employee = report.employee;
  final crest = pw.MemoryImage(crestBytes);
  final days = report.days.where((day) {
    final excluded = day.excludedRecordIds.toSet();
    final hasActiveMarks =
        day.records.any((mark) => !excluded.contains(mark.recordId));
    final hasExitAuthorization =
        day.exitAuthorizations.any((auth) => auth.isActive) ||
            (day.justificationObservation?.trim().isNotEmpty ?? false);
    return hasActiveMarks || hasExitAuthorization;
  }).toList()
    ..sort((a, b) => a.date.compareTo(b.date));
  final singleShift = report.singleShift;
  final institutionalRows = institutionalPeriodRows(
      schedules: institutionalSchedules, days: report.days);
  final document = pw.Document(title: 'Informe individual de asistencia');

  document.addPage(pw.MultiPage(
    maxPages: 400,
    pageFormat: PdfPageFormat.letter,
    margin: const pw.EdgeInsets.fromLTRB(26, 22, 26, 24),
    theme: pw.ThemeData(
        defaultTextStyle: const pw.TextStyle(color: _ink, fontSize: 7)),
    header: (context) => pw.Container(
      margin: const pw.EdgeInsets.only(bottom: 8),
      padding: const pw.EdgeInsets.only(bottom: 6),
      decoration: const pw.BoxDecoration(
          border: pw.Border(bottom: pw.BorderSide(color: _accent, width: 2))),
      child: pw.Row(children: [
        pw.Image(crest, width: 36, height: 32, fit: pw.BoxFit.contain),
        pw.SizedBox(width: 8),
        pw.Expanded(
            child: pw.Column(
          crossAxisAlignment: pw.CrossAxisAlignment.start,
          children: [
            pw.Text(AppIdentity.institution.toUpperCase(),
                style: pw.TextStyle(
                    color: _accent,
                    fontSize: 11,
                    letterSpacing: .5,
                    fontWeight: pw.FontWeight.bold)),
            pw.SizedBox(height: 2),
            pw.Text('Informe individual de asistencia',
                style:
                    pw.TextStyle(fontSize: 10.5, fontWeight: pw.FontWeight.bold)),
          ],
        )),
      ]),
    ),
    footer: (context) => pw.Container(
      margin: const pw.EdgeInsets.only(top: 4),
      padding: const pw.EdgeInsets.only(top: 3),
      decoration: const pw.BoxDecoration(
          border: pw.Border(top: pw.BorderSide(color: _line))),
      alignment: pw.Alignment.centerRight,
      child: pw.Text('Pagina ${context.pageNumber} de ${context.pagesCount}',
          style: const pw.TextStyle(fontSize: 7, color: _muted)),
    ),
    build: (context) => [
      pw.Container(
        padding: const pw.EdgeInsets.symmetric(horizontal: 8, vertical: 7),
        decoration: const pw.BoxDecoration(
            color: _paper,
            border: pw.Border.fromBorderSide(pw.BorderSide(color: _line))),
        child: pw.Column(
          crossAxisAlignment: pw.CrossAxisAlignment.stretch,
          children: [
            _field('Funcionario', employee.name),
            pw.SizedBox(height: 5),
            pw.Row(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
              pw.Expanded(child: _field('CI', employee.document ?? '-')),
              pw.Expanded(
                  flex: 2,
                  child: _field(
                      'Periodo',
                      attendancePeriod(report.period, report.periodConfirmed))),
            ]),
            pw.SizedBox(height: 4),
            pw.Row(crossAxisAlignment: pw.CrossAxisAlignment.start, children: [
              pw.Expanded(child: _field('Cargo', employee.position ?? '-')),
              pw.Expanded(child: _field('Unidad', employee.unit ?? '-')),
            ]),
            pw.SizedBox(height: 4),
            _field(
                'Turno asignado',
                [
                  shift.name,
                  ...shift.blocks.map((block) => _printable(block.hours))
                ].join('  |  ')),
          ],
        ),
      ),
      if (institutionalRows.isNotEmpty) ...[
        pw.SizedBox(height: 8),
        pw.Container(
          padding: const pw.EdgeInsets.symmetric(horizontal: 8, vertical: 6),
          decoration: const pw.BoxDecoration(
              color: _paper,
              border: pw.Border.fromBorderSide(pw.BorderSide(color: _line))),
          child: pw.Column(
            crossAxisAlignment: pw.CrossAxisAlignment.start,
            children: [
              pw.Text('Calendario institucional del periodo',
                  style: pw.TextStyle(
                      fontWeight: pw.FontWeight.bold, fontSize: 8.5)),
              pw.SizedBox(height: 4),
              for (final row in institutionalRows)
                pw.Padding(
                  padding: const pw.EdgeInsets.only(bottom: 2),
                  child: pw.Text(
                    '${attendanceDate(row.date)}  ${_printable(row.kind)}: ${_printable(row.detail)}',
                    style: const pw.TextStyle(fontSize: 7),
                    softWrap: true,
                  ),
                ),
            ],
          ),
        ),
      ],
      pw.SizedBox(height: 8),
      if (days.isNotEmpty)
        pw.TableHelper.fromTextArray(
          headers: _pdfTableHeaders(singleShift),
          data: days.map((day) => _attendanceRow(day, singleShift)).toList(),
          border: const pw.TableBorder(
            left: pw.BorderSide(color: _line),
            right: pw.BorderSide(color: _line),
            bottom: pw.BorderSide(color: _line),
            horizontalInside: pw.BorderSide(color: _line),
            verticalInside: pw.BorderSide(color: _line, width: .5),
          ),
          headerDecoration: const pw.BoxDecoration(color: _ink),
          headerStyle: pw.TextStyle(
              color: PdfColors.white,
              fontWeight: pw.FontWeight.bold,
              fontSize: 6.8),
          headerAlignment: pw.Alignment.centerLeft,
          cellStyle: const pw.TextStyle(fontSize: 6.5),
          cellPadding:
              const pw.EdgeInsets.symmetric(horizontal: 3, vertical: 3.5),
          cellAlignment: pw.Alignment.centerLeft,
          cellAlignments: _pdfCellAlignments(singleShift),
          oddRowDecoration: const pw.BoxDecoration(color: _paper),
          columnWidths: _pdfColumnWidths(singleShift),
        )
      else
        pw.Padding(
            padding: const pw.EdgeInsets.symmetric(vertical: 6),
            child: pw.Text(
                'No hay fechas con marcaciones activas en el periodo.',
                style: const pw.TextStyle(color: _muted))),
      pw.SizedBox(height: 8),
      pw.Container(
        padding: const pw.EdgeInsets.symmetric(horizontal: 8, vertical: 6),
        decoration: const pw.BoxDecoration(
            color: _paper,
            border: pw.Border(left: pw.BorderSide(color: _accent, width: 3))),
        child: pw.Column(
          crossAxisAlignment: pw.CrossAxisAlignment.stretch,
          children: [
            pw.Text('Totales del periodo',
                style:
                    pw.TextStyle(fontWeight: pw.FontWeight.bold, fontSize: 9)),
            pw.SizedBox(height: 5),
            pw.Row(children: [
              pw.Expanded(
                  child: _field('Atraso (min)',
                      _pdfMinutes(report.summary?.lateMinutes))),
              pw.Expanded(
                  child: _field(
                      'Salida anticipada (min)',
                      _pdfMinutes(report.summary?.earlyMinutes))),
              pw.Expanded(
                  child: _field('Horas extra (min)',
                      _pdfMinutes(report.summary?.overtimeMinutes))),
            ]),
          ],
        ),
      ),
      pw.Container(
        padding: const pw.EdgeInsets.only(top: 36),
        alignment: pw.Alignment.center,
        child: pw.Column(children: [
          pw.Container(width: 220, height: .75, color: _ink),
          pw.SizedBox(height: 5),
          pw.Text('Firma y sello', style: const pw.TextStyle(color: _muted, fontSize: 8)),
        ]),
      ),
    ],
  ));
  return document.save();
}

List<String> _pdfTableHeaders(bool singleShift) => [
      'Fecha',
      if (singleShift) ...[
        'Entrada',
        'Salida',
      ] else ...[
        'Ent. 1',
        'Sal. 1',
        'Ent. 2',
        'Sal. 2',
      ],
      'Atraso',
      'Sal. ant.',
      'H. extra',
      'Marc.',
      'Estado',
      'Observaciones',
    ];

Map<int, pw.TableColumnWidth> _pdfColumnWidths(bool singleShift) {
  final timeCols = singleShift ? 2 : 4;
  final map = <int, pw.TableColumnWidth>{0: const pw.FlexColumnWidth(1.0)};
  var index = 1;
  for (var i = 0; i < timeCols; i++) {
    map[index++] = const pw.FlexColumnWidth(0.78);
  }
  map[index++] = const pw.FlexColumnWidth(0.62);
  map[index++] = const pw.FlexColumnWidth(0.62);
  map[index++] = const pw.FlexColumnWidth(0.62);
  map[index++] = const pw.FlexColumnWidth(0.5);
  map[index++] = const pw.FlexColumnWidth(0.82);
  map[index] = const pw.FlexColumnWidth(2.45);
  return map;
}

Map<int, pw.Alignment> _pdfCellAlignments(bool singleShift) {
  final timeCols = singleShift ? 2 : 4;
  final numericStart = 1 + timeCols;
  final map = <int, pw.Alignment>{0: pw.Alignment.centerLeft};
  for (var i = 1; i < numericStart; i++) {
    map[i] = pw.Alignment.center;
  }
  for (var i = numericStart; i < numericStart + 4; i++) {
    map[i] = pw.Alignment.centerRight;
  }
  map[numericStart + 4] = pw.Alignment.centerLeft;
  map[numericStart + 5] = pw.Alignment.topLeft;
  return map;
}

pw.Widget _field(String label, String value) => pw.Padding(
      padding: const pw.EdgeInsets.only(right: 6, bottom: 2),
      child: pw.Column(
        crossAxisAlignment: pw.CrossAxisAlignment.start,
        children: [
          pw.Text(label.toUpperCase(),
              style: pw.TextStyle(
                  fontSize: 6.8,
                  color: _muted,
                  letterSpacing: .4,
                  fontWeight: pw.FontWeight.bold)),
          pw.SizedBox(height: 1.5),
          pw.Text(_printable(value),
              style: pw.TextStyle(fontWeight: pw.FontWeight.bold, fontSize: 8),
              softWrap: true),
        ],
      ),
    );

List<dynamic> _attendanceRow(ServerAttendanceDay day, bool singleShift) {
  final times = singleShift
      ? [
          _markTime(
              day.morningEntry ?? day.afternoonEntry,
              day.date,
              'morning_entry',
              day),
          _markTime(day.finalExit ?? day.morningExit, day.date, 'final_exit', day),
        ]
      : [
          _markTime(day.morningEntry, day.date, 'morning_entry', day),
          _markTime(day.morningExit, day.date, 'morning_exit', day),
          _markTime(day.afternoonEntry, day.date, 'afternoon_entry', day),
          _markTime(day.finalExit, day.date, 'final_exit', day),
        ];
  final observation = _asciiObservation(attendancePdfObservations(day))
      .replaceAll(' | ', '\n');
  return [
    attendanceDate(day.date),
    ...times,
    _pdfMinutes(day.lateMinutes),
    _pdfMinutes(day.earlyMinutes),
    _pdfMinutes(day.overtimeMinutes),
    '${day.records.length}',
    attendanceStatusLabel(day.status),
    pw.Container(
      alignment: pw.Alignment.topLeft,
      child: pw.Text(
        observation,
        style: const pw.TextStyle(fontSize: 6.5),
        softWrap: true,
      ),
    ),
  ];
}

String _markTime(
    DateTime? stamp, DateTime day, String kind, ServerAttendanceDay evaluation) {
  if (stamp == null) {
    return evaluation.isBiometricJustifiedKind(kind) ? 'Justif.' : '-';
  }
  final sameDay = stamp.year == day.year &&
      stamp.month == day.month &&
      stamp.day == day.day;
  final text = DateFormat(sameDay ? 'HH:mm' : 'dd/MM HH:mm').format(stamp);
  return evaluation.isBiometricJustifiedKind(kind) ? '$text*' : text;
}

String _pdfMinutes(double? value) => _printable(attendanceMinutes(value));

String _printable(String value) =>
    value.replaceAll('\u2014', '-').replaceAll('\u2013', '-');

String _asciiObservation(String value) => _printable(value)
    .replaceAll('\u00B7', '-')
    .replaceAll('\u2014', '-')
    .replaceAll('\u2013', '-');