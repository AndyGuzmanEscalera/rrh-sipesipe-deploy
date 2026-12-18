#!/usr/bin/env python3
"""Informe de duplicados lógicos (solo lectura; no modifica biometric_records).

La deduplicación efectiva es en ingestión + lectura (``dedupe_report_rows``).
No se eliminan filas RAW: los triggers ``rrhh_guard_raw_evidence`` lo impiden.

    python -m app.scripts.deduplicate_attendance_marks
    python -m app.scripts.deduplicate_attendance_marks --manifest /tmp/logical_dup_report.json

``--apply`` quedó deshabilitado de forma permanente.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.biometric.duplicate_groups import all_duplicate_groups, canonical_with_dependencies
from app.db.session import session_factory


def plan(session):
    groups = all_duplicate_groups(session)
    planned = []
    skipped = []
    for group in groups:
        canonical, reason = canonical_with_dependencies(session, group)
        if canonical is None:
            skipped.append(
                {
                    'reason': reason,
                    'record_ids': [row.record_id for row in group.rows],
                    'timestamp': group.rows[0].timestamp.isoformat(timespec='seconds'),
                }
            )
            continue
        redundant = [row for row in group.rows if row.record_id != canonical.record_id]
        if not redundant:
            continue
        planned.append(
            {
                'canonical_record_id': canonical.record_id,
                'redundant_record_ids': [row.record_id for row in redundant],
                'timestamp': canonical.timestamp.isoformat(timespec='seconds'),
                'ci': canonical.biometric_user_id.strip(),
                'sources': sorted({row.source for row in group.rows}),
                'note': 'Solo lectura: las filas redundantes permanecen en RAW; el cálculo usa la canónica.',
            }
        )
    return planned, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--manifest', type=Path, help='Ruta del informe JSON')
    parser.add_argument('--apply', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--confirm', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.apply or args.confirm:
        raise SystemExit(
            'El saneamiento físico de marcaciones está deshabilitado. '
            'Use el release con deduplicación lógica en ingestión y lectura.'
        )
    with session_factory() as session:
        planned, skipped = plan(session)
        result = {
            'mode': 'logical_report',
            'generated_at': datetime.now(timezone.utc).isoformat(),
            'groups_with_redundancy': len(planned),
            'groups_skipped': len(skipped),
            'redundant_rows_logical': sum(len(item['redundant_record_ids']) for item in planned),
            'planned': planned,
            'skipped': skipped,
        }
        if args.manifest:
            args.manifest.expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            args.manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
        print(
            json.dumps(
                {k: result[k] for k in ('mode', 'groups_with_redundancy', 'groups_skipped', 'redundant_rows_logical')},
                indent=2,
            )
        )
        for item in planned[:20]:
            print(
                f"CANONICAL {item['canonical_record_id']} "
                f"({len(item['redundant_record_ids'])} redundantes en RAW) @ {item['timestamp']} CI {item['ci']}"
            )
        if len(planned) > 20:
            print(f"... {len(planned) - 20} grupos adicionales")


if __name__ == '__main__':
    main()