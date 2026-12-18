#!/usr/bin/env python3
"""Saneamiento controlado de duplicados lógicos en biometric_records.

Modo predeterminado: simulación (sin escrituras).

    python -m app.scripts.deduplicate_attendance_marks
    python -m app.scripts.deduplicate_attendance_marks --apply --confirm --manifest /tmp/manifest.json

Requiere respaldo válido (--backup-check) antes de --apply.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select, text, update

from app.attendance.models import MarkReview, RecordActivation
from app.biometric.duplicate_groups import (
    activation_by_record,
    all_duplicate_groups,
    canonical_with_dependencies,
)
from app.biometric.models import Record
from app.db.session import session_factory


def _backup_ok(path: Path | None) -> bool:
    if path is None:
        return False
    resolved = path.expanduser().resolve()
    if not resolved.is_file() or resolved.stat().st_size == 0:
        return False
    try:
        subprocess.run(
            ['pg_restore', '-l', str(resolved)],
            capture_output=True,
            check=True,
            timeout=120,
        )
        return True
    except FileNotFoundError:
        with resolved.open('rb') as handle:
            return handle.read(5) == b'PGDMP'
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return False


def _write_manifest(path: Path, payload: dict) -> None:
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding='utf-8')


def _reassign_dependencies(session, canonical_id: str, redundant_ids: list[str]) -> dict:
    changes = {'activations_moved': 0, 'reviews_updated': 0, 'redundant_deleted': len(redundant_ids)}
    activations = activation_by_record(session, [canonical_id, *redundant_ids])
    if canonical_id not in activations:
        for rid in redundant_ids:
            if rid in activations:
                session.execute(
                    update(RecordActivation)
                    .where(RecordActivation.record_id == rid)
                    .values(record_id=canonical_id)
                )
                changes['activations_moved'] += 1
                break
    for review in session.scalars(select(MarkReview)):
        decisions = dict(review.decisions or {})
        touched = False
        for rid in redundant_ids:
            if rid not in decisions:
                continue
            if canonical_id not in decisions:
                decisions[canonical_id] = decisions.pop(rid)
            else:
                decisions.pop(rid, None)
            touched = True
        if touched:
            review.decisions = decisions
            changes['reviews_updated'] += 1
    if redundant_ids:
        session.execute(delete(Record).where(Record.record_id.in_(tuple(redundant_ids))))
    return changes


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
                'redundant_export': [
                    {
                        'record_id': row.record_id,
                        'device_id': row.device_id,
                        'source': row.source,
                        'import_batch_id': str(row.import_batch_id) if row.import_batch_id else None,
                        'raw_payload': row.raw_payload,
                    }
                    for row in redundant
                ],
            }
        )
    return planned, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Ejecutar saneamiento (requiere --confirm)')
    parser.add_argument('--confirm', action='store_true', help='Confirmación explícita de escritura')
    parser.add_argument('--manifest', type=Path, help='Ruta del manifiesto JSON de la operación')
    parser.add_argument('--backup-check', type=Path, help='Archivo de respaldo PostgreSQL (pg_dump) existente')
    args = parser.parse_args()
    dry_run = not (args.apply and args.confirm)
    if args.apply and not args.confirm:
        raise SystemExit('Use --apply junto con --confirm')
    if args.apply and not _backup_ok(args.backup_check):
        raise SystemExit(
            'Antes de --apply indique --backup-check con una ruta visible en este contenedor '
            '(montar /var/backups/municipal/rrhh_updates) y un pg_dump -Fc válido (pg_restore -l).'
        )
    if args.manifest:
        try:
            _write_manifest(args.manifest, {'probe': True})
            args.manifest.unlink(missing_ok=True)
        except OSError as exc:
            raise SystemExit(f'No se puede escribir el manifiesto en {args.manifest}: {exc}') from exc
    with session_factory() as session:
        locked = False
        try:
            if args.apply:
                session.execute(text('SELECT pg_advisory_lock(94837201)'))
                locked = True
            planned, skipped = plan(session)
            result = {
                'mode': 'dry_run' if dry_run else 'apply',
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'groups_planned': len(planned),
                'groups_skipped': len(skipped),
                'rows_to_delete': sum(len(item['redundant_record_ids']) for item in planned),
                'planned': planned,
                'skipped': skipped,
            }
            if args.manifest:
                _write_manifest(args.manifest, result)
            if dry_run:
                print(json.dumps({k: result[k] for k in ('mode', 'groups_planned', 'groups_skipped', 'rows_to_delete')}, indent=2))
                for item in planned[:20]:
                    print(
                        f"KEEP {item['canonical_record_id']} DELETE {len(item['redundant_record_ids'])} @ {item['timestamp']} CI {item['ci']}"
                    )
                if len(planned) > 20:
                    print(f"... {len(planned) - 20} grupos adicionales")
                if skipped:
                    print(f"Omitidos: {len(skipped)}")
                return
            for item in planned:
                _reassign_dependencies(session, item['canonical_record_id'], item['redundant_record_ids'])
            session.commit()
            print(f"Saneamiento aplicado. Filas eliminadas: {result['rows_to_delete']}")
        except Exception:
            session.rollback()
            raise
        finally:
            if locked:
                session.execute(text('SELECT pg_advisory_unlock(94837201)'))
                session.commit()


if __name__ == '__main__':
    main()