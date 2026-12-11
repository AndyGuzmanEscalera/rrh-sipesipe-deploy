"""Run the official Dart attendance template without a browser."""
import json
import os
from pathlib import Path
import subprocess


def attendance_pdf_payload(report, shift, schedules):
    return {
        'report': report.model_dump(mode='json'),
        'shift': shift,
        'schedules': schedules,
    }


def build_attendance_pdf(report, shift, schedules):
    renderer = os.environ.get('RRHH_ATTENDANCE_PDF_RENDERER', '/usr/local/bin/rrhh-attendance-pdf')
    crest = Path(__file__).with_name('renderer') / 'sipe_sipe_crest.png'
    payload = attendance_pdf_payload(report, shift, schedules)
    try:
        result = subprocess.run(
            [renderer, str(crest)],
            input=json.dumps(payload, ensure_ascii=False, default=str).encode('utf-8'),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError('No se pudo ejecutar la plantilla oficial de asistencia.') from exc
    if not result.stdout.startswith(b'%PDF-'):
        raise RuntimeError('La plantilla oficial no devolvió un PDF válido.')
    return result.stdout
