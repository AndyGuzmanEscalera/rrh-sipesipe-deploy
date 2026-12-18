"""Provision rrhh_api_test_dedup (no secrets on stdout).

Priority:
1. PGADMIN_URL (admin connection to postgres database)
2. Local project files on port 5433 (gestion .env, deploy .env.local)
"""
import os
import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
TEST_DB = 'rrhh_api_test_dedup'


def _urls_from_files() -> list[str]:
    urls: list[str] = []
    if os.environ.get('PGADMIN_URL'):
        urls.append(os.environ['PGADMIN_URL'])
    for path in (
        Path(r'c:\dev\sipe_sipe_gestion\.env'),
        ROOT.parent / 'rrhh_sipe_sipe_api_deploy' / '.env.local',
        ROOT.parent / 'rrhh_sipe_sipe_api_deploy' / '.env',
    ):
        if not path.is_file():
            continue
        values: dict[str, str] = {}
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, val = line.split('=', 1)
            values[key.strip()] = val.strip()
        if values.get('DATABASE_URL') and '5433' in values['DATABASE_URL']:
            base = values['DATABASE_URL']
            urls.append(re.sub(r'/[^/?#]+(\?.*)?$', r'/postgres\1', base, count=1))
        user = values.get('POSTGRES_USER')
        password = values.get('POSTGRES_PASSWORD')
        port = values.get('POSTGRES_PORT', values.get('GESTION_POSTGRES_PORT', '5433'))
        if user and password and str(port) == '5433':
            urls.append(f'postgresql+psycopg://{user}:{password}@127.0.0.1:5433/postgres')
    return urls


def _provision(conn, *, dedicated_role: bool) -> None:
    conn.execute(text(f'DROP DATABASE IF EXISTS {TEST_DB}'))
    if dedicated_role:
        conn.execute(text('DROP ROLE IF EXISTS rrhh_test'))
        conn.execute(text("CREATE ROLE rrhh_test LOGIN PASSWORD 'secret'"))
        conn.execute(text(f'CREATE DATABASE {TEST_DB} OWNER rrhh_test'))
    else:
        conn.execute(text(f'CREATE DATABASE {TEST_DB}'))


def main() -> int:
    candidates = _urls_from_files()
    if not candidates:
        print(
            'MISSING: PGADMIN_URL o DATABASE_URL local en puerto 5433',
            file=sys.stderr,
        )
        return 2
    failures: list[str] = []
    for admin in dict.fromkeys(candidates):
        for dedicated in (True, False):
            try:
                engine = create_engine(admin, isolation_level='AUTOCOMMIT')
                with engine.connect() as conn:
                    _provision(conn, dedicated_role=dedicated)
                print('OK_DATABASE_CREATED')
                print('RRHH_TEST_DATABASE_URL_SET=1')
                if dedicated:
                    print(
                        'Use test URL: postgresql+psycopg://rrhh_test:***@127.0.0.1:5433/'
                        + TEST_DB
                    )
                else:
                    print(
                        'Use test URL: reuse the same user as PGADMIN_URL with database '
                        + TEST_DB
                    )
                return 0
            except Exception as exc:  # noqa: BLE001
                failures.append(type(exc).__name__)
                continue
    print(
        'FAILED: no admin connection on 127.0.0.1:5433 '
        f'({", ".join(dict.fromkeys(failures))}). '
        'Provide PGADMIN_URL with a role that can CREATE DATABASE.',
        file=sys.stderr,
    )
    return 1


if __name__ == '__main__':
    raise SystemExit(main())