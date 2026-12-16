"""Snapshot the official Flutter template for the server's headless Dart build."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess


def snapshot(frontend, output):
    output.mkdir(parents=True, exist_ok=True)
    model = 'packages/rrhh_repository/lib/src/features/attendance/entities/'
    presentation = 'lib/features/attendance/models/'
    hashes = {}

    def read(relative):
        source = (frontend / relative).read_bytes()
        hashes[relative] = sha256(source.replace(b'\r\n', b'\n')).hexdigest()
        return source.decode('utf-8').replace('\r\n', '\n')

    source = read(presentation + 'attendance_pdf.dart')
    header = """import 'dart:typed_data';
import 'package:intl/intl.dart';
import 'package:pdf/pdf.dart';
import 'package:pdf/widgets.dart' as pw;
import 'app_identity.dart';
import 'attendance_models.dart';
import 'attendance_presentation.dart';
import 'institutional_period.dart';
import 'work_shift.dart';

"""
    start = source.index('const _ink')
    launcher = source.index('String attendancePdfFilename')
    template = source.index('Future<List<int>> buildAttendancePdf')
    source = header + source[start:launcher] + source[template:]
    source = source.replace('  WorkShift shift, {', '  WorkShift shift,\n  Uint8List crestBytes, {', 1)
    source, count = re.subn(r"  final asset = await rootBundle\.load\([^\n]+\n  final crest = pw\.MemoryImage\(\n[^\n]+\n", '  final crest = pw.MemoryImage(crestBytes);\n', source)
    if count != 1:
        raise RuntimeError('The official asset loader changed')
    files = {'attendance_pdf.dart': source}
    for name in ('attendance_models.dart', 'work_shift.dart'):
        files[name] = read(model + name)
    for name in ('attendance_presentation.dart', 'institutional_period.dart'):
        source = read(presentation + name)
        source = source.replace("import 'package:rrhh_repository/rrhh_repository.dart';",
                                "import 'attendance_models.dart';")
        source = re.sub(r"^import '[^']*(?:material|ui_colors)\.dart';\n", '', source, flags=re.M)
        source = re.sub(r'^Color attendanceStatusColor.*?^\s*};\n', '', source, flags=re.M | re.S)
        files[name] = source
    files['app_identity.dart'] = read('lib/core/app/app_identity.dart')
    for name, contents in files.items():
        (output / name).write_text(contents, encoding='utf-8', newline='\n')

    asset = 'assets/branding/sipe_sipe_crest.png'
    (output / 'sipe_sipe_crest.png').write_bytes((frontend / asset).read_bytes())
    hashes[asset] = sha256((frontend / asset).read_bytes()).hexdigest()
    revision = subprocess.check_output(['git', '-C', str(frontend), 'rev-parse', 'HEAD'], text=True).strip()
    (output / 'source.json').write_text(json.dumps(dict(frontend_sha=revision, sha256=hashes),
                                                  indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('frontend', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    snapshot(args.frontend, args.output)
