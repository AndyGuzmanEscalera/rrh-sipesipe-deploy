#!/usr/bin/env python3
"""Auditoría de solo lectura de duplicados lógicos en biometric_records.

Uso:

    DATABASE_URL=postgresql+psycopg://... python -m app.scripts.audit_attendance_duplicates
    docker compose exec api python -B -m app.scripts.audit_attendance_duplicates --format json -o /tmp/dup.json
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from app.attendance.models import RecordActivation
from app.biometric.duplicate_groups import (
    device_unlinked_groups,
    employee_groups,
    merge_groups,
    report_side_groups,
)
from app.biometric.models import Record
from app.db.session import get_engine, session_factory


def _summarize_groups(groups):
    redundant = sum(group.redundant_count for group in groups)
    return {
        'group_count': len(groups),
        'redundant_rows': redundant,
        'groups': [
            {
                'kind': group.kind,
                'key': [str(part) for part in group.key],
                'size': len(group.rows),
                'record_ids': [row.record_id for row in group.rows],
                'sources': [row.source for row in group.rows],
                'devices': sorted({row.device_id for row in group.rows}),
                'funcionario_ids': sorted(
                    {str(row.funcionario_id_external) for row in group.rows if row.funcionario_id_external}
                ),
                'timestamp': group.rows[0].timestamp.isoformat(timespec='seconds'),
                'biometric_user_ids': sorted({row.biometric_user_id.strip() for row in group.rows}),
            }
            for group in groups
        ],
    }


def build_report(session):
    total = session.scalar(select(func.count()).select_from(Record)) or 0
    report_groups = report_side_groups(session)
    employee = employee_groups(session)
    unlinked = device_unlinked_groups(session)
    merged = merge_groups(report_groups + employee + unlinked)
    activation_rows = session.scalar(select(func.count()).select_from(RecordActivation)) or 0
    inactive = session.scalar(
        select(func.count()).select_from(RecordActivation).where(RecordActivation.is_active.is_(False))
    ) or 0
    by_origin = dict(session.execute(
        select(Record.source, func.count()).group_by(Record.source)
    ).all())
    by_device = dict(session.execute(
        select(Record.device_id, func.count()).group_by(Record.device_id)
    ).all())
    by_month = dict(session.execute(
        select(func.to_char(Record.timestamp, 'YYYY-MM'), func.count()).group_by(
            func.to_char(Record.timestamp, 'YYYY-MM')
        )
    ).all())
    by_year = dict(session.execute(
        select(func.to_char(Record.timestamp, 'YYYY'), func.count()).group_by(
            func.to_char(Record.timestamp, 'YYYY')
        )
    ).all())
    per_employee = Counter()
    per_device = Counter()
    per_origin_within_dup = Counter()
    for group in report_groups:
        ci = group.key[0]
        per_employee[ci] += group.redundant_count
        for row in group.rows:
            per_device[row.device_id] += 1
            per_origin_within_dup[row.source] += 1
    return {
        'generated_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        'totals': {
            'records': total,
            'report_duplicate_groups': len(report_groups),
            'report_redundant_rows': sum(g.redundant_count for g in report_groups),
            'employee_duplicate_groups': len(employee),
            'unlinked_duplicate_groups': len(unlinked),
            'merged_components': len(merged),
            'activation_rows': activation_rows,
            'inactive_activation_rows': inactive,
        },
        'distribution': {
            'by_origin': by_origin,
            'by_device': by_device,
            'by_month': dict(sorted(by_month.items())),
            'by_year': dict(sorted(by_year.items())),
            'duplicate_redundant_by_ci': dict(per_employee.most_common()),
            'duplicate_rows_by_device': dict(per_device),
            'duplicate_rows_by_origin': dict(per_origin_within_dup),
        },
        'report_ci_second': _summarize_groups(report_groups),
        'employee_second': _summarize_groups(employee),
        'device_user_second': _summarize_groups(unlinked),
        'merged_components': _summarize_groups(merged),
    }


def write_csv(report, path: Path):
    rows = report['report_ci_second']['groups']
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=['kind', 'timestamp', 'ci', 'size', 'record_ids', 'sources', 'devices'],
        )
        writer.writeheader()
        for group in rows:
            writer.writerow(
                {
                    'kind': group['kind'],
                    'timestamp': group['timestamp'],
                    'ci': group['biometric_user_ids'][0] if group['biometric_user_ids'] else '',
                    'size': group['size'],
                    'record_ids': '|'.join(group['record_ids']),
                    'sources': '|'.join(group['sources']),
                    'devices': '|'.join(group['devices']),
                }
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--format', choices=('text', 'json', 'csv'), default='text')
    parser.add_argument('-o', '--output', type=Path, help='Archivo de salida (json o csv)')
    parser.add_argument(
        '--check-migration-ready',
        action='store_true',
        help='Sale con código 1 si aún hay duplicados que bloquearían la migración 0014',
    )
    args = parser.parse_args()
    engine = get_engine()
    session = session_factory(engine)()
    try:
        report = build_report(session)
    finally:
        session.close()
    if args.check_migration_ready:
        totals = report['totals']
        blocked = (
            totals['report_redundant_rows'] > 0
            or totals['employee_duplicate_groups'] > 0
            or totals['unlinked_duplicate_groups'] > 0
        )
        if blocked:
            print(
                'BLOQUEADO: duplicados lógicos pendientes — '
                f"CI+segundo={totals['report_redundant_rows']}, "
                f"funcionario+segundo={totals['employee_duplicate_groups']}, "
                f"dispositivo+usuario+segundo={totals['unlinked_duplicate_groups']}."
            )
            raise SystemExit(1)
        print('OK: no hay duplicados lógicos pendientes para migración 0014.')
    if args.format == 'json':
        payload = json.dumps(report, indent=2, ensure_ascii=False)
        if args.output:
            args.output.write_text(payload, encoding='utf-8')
        else:
            print(payload)
        return
    if args.format == 'csv':
        if not args.output:
            raise SystemExit('CSV requiere --output')
        write_csv(report, args.output)
        print(f'CSV escrito en {args.output}')
        return
    totals = report['totals']
    print(f"Marcaciones totales: {totals['records']}")
    print(f"Grupos duplicados (CI+segundo): {totals['report_duplicate_groups']}")
    print(f"Filas redundantes (CI+segundo): {totals['report_redundant_rows']}")
    print(f"Grupos vinculados (funcionario+segundo): {totals['employee_duplicate_groups']}")
    print(f"Grupos sin vínculo (dispositivo+usuario+segundo): {totals['unlinked_duplicate_groups']}")
    print(f"Componentes fusionadas para saneamiento: {totals['merged_components']}")
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
        print(f'Diagnóstico JSON guardado en {args.output}')


if __name__ == '__main__':
    main()