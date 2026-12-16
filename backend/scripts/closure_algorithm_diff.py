#!/usr/bin/env python3
"""Diff de informes JSON (legacy vs ATTENDANCE_ORDERED_MARKS) para UAT de cierre.

Exportar el mismo informe dos veces (misma base QA, mismo funcionario y rango)
con ATTENDANCE_ORDERED_MARKS=false y true; luego:

  python scripts/closure_algorithm_diff.py legacy.json ordered.json > diff.csv

No accede a base de datos.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


def _days(payload: dict) -> dict[str, dict]:
    return {row['date']: row for row in payload.get('days') or []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('legacy', type=Path)
    parser.add_argument('ordered', type=Path)
    args = parser.parse_args()
    legacy = json.loads(args.legacy.read_text(encoding='utf-8'))
    ordered = json.loads(args.ordered.read_text(encoding='utf-8'))
    employee = (legacy.get('employee') or {}).get('id') or (ordered.get('employee') or {}).get('id')
    legacy_days, ordered_days = _days(legacy), _days(ordered)
    dates = sorted(set(legacy_days) | set(ordered_days))
    writer = csv.writer(sys.stdout)
    writer.writerow([
        'employee_id', 'date', 'legacy_late', 'ordered_late', 'legacy_absence', 'ordered_absence',
        'legacy_status', 'ordered_status',
    ])
    for day in dates:
        left, right = legacy_days.get(day), ordered_days.get(day)
        if not left and not right:
            continue
        if (left or {}).get('late_minutes') != (right or {}).get('late_minutes') or \
           (left or {}).get('absence_minutes') != (right or {}).get('absence_minutes') or \
           (left or {}).get('status') != (right or {}).get('status'):
            writer.writerow([
                employee, day,
                (left or {}).get('late_minutes'), (right or {}).get('late_minutes'),
                (left or {}).get('absence_minutes'), (right or {}).get('absence_minutes'),
                (left or {}).get('status'), (right or {}).get('status'),
            ])


if __name__ == '__main__':
    main()