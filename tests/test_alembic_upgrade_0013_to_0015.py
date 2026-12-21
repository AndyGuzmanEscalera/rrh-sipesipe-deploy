"""Verifica cadena 0013 → 0015 en PostgreSQL aislado (requiere Docker)."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'


def _docker_ready() -> bool:
    if not shutil.which('docker'):
        return False
    return subprocess.run(['docker', 'info'], capture_output=True, timeout=30).returncode == 0


class AlembicUpgradeChainTests(unittest.TestCase):
    @unittest.skipUnless(_docker_ready(), 'docker daemon required')
    def test_upgrade_from_0013_to_head(self):
        name = 'rrhh-alembic-0013-0015-test'
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True)
        port = '55433'
        subprocess.check_call(
            [
                'docker',
                'run',
                '-d',
                '--name',
                name,
                '-e',
                'POSTGRES_PASSWORD=rrhh_test_secret_64_chars________________________________',
                '-e',
                'POSTGRES_DB=rrhh',
                '-p',
                f'{port}:5432',
                'postgres:16-alpine',
            ],
            stdout=subprocess.DEVNULL,
        )
        self.addCleanup(lambda: subprocess.run(['docker', 'rm', '-f', name], capture_output=True))
        url = (
            f'postgresql+psycopg://postgres:rrhh_test_secret_64_chars________________________________'
            f'@127.0.0.1:{port}/rrhh'
        )
        env = {**os.environ, 'DATABASE_URL': url, 'PYTHONPATH': str(BACKEND)}
        for _ in range(30):
            probe = subprocess.run(
                ['python', '-m', 'alembic', 'current'],
                cwd=BACKEND,
                env=env,
                capture_output=True,
                text=True,
            )
            if probe.returncode == 0 or 'connection' not in (probe.stderr or '').lower():
                break
            time.sleep(1)
        subprocess.check_call(
            ['python', '-m', 'alembic', 'upgrade', '0013_export_format'],
            cwd=BACKEND,
            env=env,
        )
        at_13 = subprocess.check_output(
            ['python', '-m', 'alembic', 'current'],
            cwd=BACKEND,
            env=env,
            text=True,
        )
        self.assertIn('0013_export_format', at_13)
        subprocess.check_call(['python', '-m', 'alembic', 'upgrade', 'head'], cwd=BACKEND, env=env)
        at_head = subprocess.check_output(
            ['python', '-m', 'alembic', 'current'],
            cwd=BACKEND,
            env=env,
            text=True,
        )
        self.assertIn('0015_shift_role_unplanned', at_head)


if __name__ == '__main__':
    unittest.main()