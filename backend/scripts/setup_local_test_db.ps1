param(
    [string]$AdminUrl = 'postgresql+psycopg://postgres@127.0.0.1:5433/postgres',
    [string]$TestUrl = 'postgresql+psycopg://rrhh_test:secret@127.0.0.1:5433/rrhh_api_test_dedup'
)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not $env:PGADMIN_URL) { $env:PGADMIN_URL = $AdminUrl }
python -c @"
import os
from sqlalchemy import create_engine, text
admin = create_engine(os.environ['PGADMIN_URL'], isolation_level='AUTOCOMMIT')
with admin.connect() as conn:
    conn.execute(text('DROP DATABASE IF EXISTS rrhh_api_test_dedup'))
    conn.execute(text(\"DROP ROLE IF EXISTS rrhh_test\"))
    conn.execute(text('CREATE ROLE rrhh_test LOGIN PASSWORD ''secret'''))
    conn.execute(text('CREATE DATABASE rrhh_api_test_dedup OWNER rrhh_test'))
print('OK', '$TestUrl')
"@
Write-Host "Use: `$env:RRHH_TEST_DATABASE_URL='$TestUrl'"