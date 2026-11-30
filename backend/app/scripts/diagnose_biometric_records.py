#!/usr/bin/env python3
"""Diagnóstico de solo lectura: dónde están las marcaciones de un funcionario.

No escribe nada: no modifica RAW, vínculos, lotes ni la base de datos. Usa
exclusivamente la consulta real del informe individual para contrastar lo
almacenado con lo que el reporte recuperaría.

Uso en el servidor (contenedor existente del proyecto):

    docker compose exec api python -B -m app.scripts.diagnose_biometric_records --ci 6437130
    docker compose exec api python -B -m app.scripts.diagnose_biometric_records --ci 6437130 --since 2026-01-01

O bien, desde el host con las variables del proyecto:

    DATABASE_URL=... python3 -B -m app.scripts.diagnose_biometric_records --ci 6437130
"""
import argparse
import uuid
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from app.attendance.repository import AttendanceRepository
from app.biometric.models import Coverage, Device, EmployeeLink, Record, Sync
from app.core.clock import local_now, local_today
from app.core.config import get_settings
from app.db.session import get_engine, session_factory


def _hr(titulo):
    print()
    print("=" * 78)
    print(titulo)
    print("=" * 78)


def _persona_por_ci(db, ci):
    """UUID vigente en Correspondencia para un CI (solo lectura y sin credenciales).

    Si Correspondencia no está configurado o no responde, el diagnóstico sigue
    adelante con lo que la base de datos permite afirmar.
    """
    from app.external.correspondencia.client import CorrespondenciaClient
    from app.external.correspondencia.config import CorrespondenciaConfig

    settings = get_settings()
    token = settings.correspondencia_api_token.get_secret_value().strip()
    if not token:
        print("AVISO: no hay CORRESPONDENCIA_API_TOKEN configurado; se omite el")
        print("       contraste con Correspondencia (el resto del diagnóstico sigue).")
        return []
    client = CorrespondenciaClient(CorrespondenciaConfig(
        settings.correspondencia_api_url, token, settings.correspondencia_api_timeout))
    try:
        pagina = client.list_employees(page=1, page_size=100, search=ci)
    except Exception as exc:  # noqa: BLE001 - el diagnostico no debe abortar
        print(f"AVISO: no se pudo consultar Correspondencia ({type(exc).__name__}).")
        return []
    return [empleado for empleado in pagina.items
            if (empleado.document_number or '').strip() == ci]


def _marcas_por_campo(db, ci, campo, valor):
    if campo == "biometric_user_id":
        return list(db.scalars(select(Record).where(Record.biometric_user_id == valor)))
    return list(db.scalars(select(Record).where(Record.funcionario_id_external == valor)))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ci", required=True, help="CI del funcionario (document_number)")
    parser.add_argument("--since", type=date.fromisoformat,
                        help="Fecha inicial del periodo a comparar (por defecto: todo el historico)")
    parser.add_argument("--days", type=int, default=366,
                        help="Dias del periodo a comparar con la consulta real (por defecto 366)")
    args = parser.parse_args()
    ci = args.ci.strip()
    settings = get_settings()
    print(f"Dispositivo configurado: {settings.biometric_device_id}")
    print(f"Zona horaria institucional: {settings.local_timezone} | hoy: {local_today()} | ahora: {local_now()}")

    engine = get_engine()
    with session_factory() as db:
        _hr("1. FUNCIONARIO EN CORRESPONDENCIA")
        empleados = _persona_por_ci(db, ci)
        if not empleados:
            if settings.correspondencia_api_token.get_secret_value().strip():
                print(f"AVISO: ningun funcionario vigente de Correspondencia tiene el CI {ci!r}.")
                print("       Si el CI no coincide exactamente (ceros, guiones, prefijo), el informe")
                print("       no podra recuperar las marcaciones por CI.")
            else:
                print("NOTA: sin acceso a Correspondencia no se puede confirmar el UUID vigente.")
                print("      El contraste posterior usa la rama de consulta por CI.")
        for empleado in empleados:
            print(f"UUID vigente: {empleado.id} | {empleado.first_name} {empleado.last_name} "
                  f"| CI registrado: {empleado.document_number!r}")
        if len(empleados) > 1:
            print("AVISO: hay mas de un funcionario con el mismo CI. La atribucion por CI seria ambigua.")

        _hr("2. TOTAL HISTORICO DE MARCACIONES RAW")
        total = db.scalar(select(func.count()).select_from(Record))
        con_ci = db.scalar(select(func.count()).select_from(Record).where(Record.biometric_user_id == ci))
        con_uuid = 0
        for empleado in empleados:
            con_uuid += db.scalar(select(func.count()).select_from(Record).where(
                Record.funcionario_id_external == empleado.id))
        print(f"Total RAW en la base: {total}")
        print(f"RAW con biometric_user_id == {ci!r}: {con_ci}")
        print(f"RAW con funcionario_id_external == UUID de Correspondencia: {con_uuid}")

        _hr("3. MARCACIONES POR DISPOSITIVO Y ORIGEN")
        for device_id, source, count in db.execute(select(
                Record.device_id, Record.source, func.count()).group_by(
                Record.device_id, Record.source).order_by(Record.device_id, Record.source)):
            print(f"{device_id:<28} {source:<12} {count:>8}")
        print()
        print("Dispositivos registrados:")
        for fila in db.scalars(select(Device).order_by(Device.device_id)):
            print(f"  {fila.device_id:<28} activo={fila.is_active} modelo={fila.model!r}")

        _hr("4. UUID HISTORICOS O NULOS")
        nulos = db.scalar(select(func.count()).select_from(Record).where(
            Record.funcionario_id_external.is_(None)))
        print(f"RAW sin funcionario_id_external (nulo): {nulos}")
        print("UUID distintos por empleado (posible UUID historico):")
        for valor, count in db.execute(select(Record.funcionario_id_external, func.count())
                                       .where(Record.biometric_user_id == ci)
                                       .group_by(Record.funcionario_id_external)):
            print(f"  {str(valor):<40} {count:>8}")

        _hr("5. VINCULACIONES BIOMETRICAS EXISTENTES")
        filas = list(db.execute(select(EmployeeLink.device_id, EmployeeLink.biometric_user_id,
                                        EmployeeLink.funcionario_id_external, EmployeeLink.is_active)
                                 .where(EmployeeLink.biometric_user_id == ci)))
        if not filas:
            print("Sin vinculos para este CI.")
        for device_id, biometric_user_id, funcionario_id, activo in filas:
            marca = "" if activo else "  (INACTIVO)"
            print(f"  {device_id:<28} {biometric_user_id:<16} -> {funcionario_id}{marca}")

        _hr("6. LOTES DE IMPORTACION ASOCIADOS")
        lotes = list(db.execute(select(Sync.id, Sync.device_id, Sync.origin, Sync.source_file_name,
                                       Sync.status, Sync.records_received, Sync.records_inserted,
                                       Sync.records_duplicated, Sync.error_records, Sync.created_at)
                                 .join(Record, Record.import_batch_id == Sync.id)
                                 .where(Record.biometric_user_id == ci)
                                 .group_by(Sync.id).order_by(Sync.created_at.desc())))
        if not lotes:
            print("Ninguna marcacion de este CI pertenece a un lote de importacion.")
        for fila in lotes:
            print(f"  {fila[0]} | {fila[1]} | {fila[2]} | archivo={fila[3]!r} | {fila[4]}")
            print(f"     leidos={fila[5]} insertados={fila[6]} duplicados={fila[7]} errores={fila[8]} "
                  f"| {fila[9]}")

        _hr("7. PRIMERA Y ULTIMA MARCACION")
        if con_ci:
            primera = db.scalar(select(func.min(Record.timestamp)).where(Record.biometric_user_id == ci))
            ultima = db.scalar(select(func.max(Record.timestamp)).where(Record.biometric_user_id == ci))
            print(f"primera: {primera} | ultima: {ultima}")
        else:
            print("Sin marcaciones para este CI.")

        _hr("8. MARCACIONES POR FECHA (ultimas 30 fechas con datos)")
        fechas = db.execute(select(Record.date, func.count()).where(Record.biometric_user_id == ci)
                            .group_by(Record.date).order_by(Record.date.desc()).limit(30)).all()
        if not fechas:
            print("Ninguna.")
        for dia, count in fechas:
            print(f"  {dia}  {count:>6}")

        _hr("9. CONTRASTE: RAW ALMACENADO VS CONSULTA REAL DEL INFORME")
        objetivo = empleados[0] if empleados else None
        if objetivo is None:
            print("Sin UUID vigente de Correspondencia: se contrasta solo la rama por CI,")
            print("que es la misma que usa el informe cuando el CI coincide.")
            objetivo_id = uuid.UUID(int=0)
            documento = ci
        else:
            objetivo_id = objetivo.id
            documento = objetivo.document_number
        inicio = args.since or date.min
        if args.since is None:
            exclusivo = date.max
        else:
            exclusivo = min(local_today() + timedelta(days=1), date.max)
        periodo = type("Periodo", (), {"start_date": inicio, "end_exclusive": exclusivo})()
        recuperadas = AttendanceRepository(db).records(objetivo_id, periodo, documento)
        ids_recuperados = {r.record_id for r in recuperadas}
        ids_raw_ci = {r.record_id for r in db.scalars(
            select(Record).where(Record.biometric_user_id == ci))}
        print(f"Funcionario {objetivo_id} (document_number={documento!r})")
        print(f"  RAW con el CI                       : {len(ids_raw_ci)}")
        print(f"  Recuperadas por la consulta real    : {len(ids_recuperados)}")
        print(f"  No recuperadas por el informe       : {len(ids_raw_ci - ids_recuperados)}")
        if ids_raw_ci - ids_recuperados:
            print("  -> Estas marcaciones NO llegan al informe. Causas posibles:")
            print("     * CI en el archivo distinto del CI de Correspondencia.")
            print("     * Vinculo explicito de otro funcionario para el mismo par")
            print("       (device_id, biometric_user_id) -> excluido por conflicto.")
            print("     * Marcaciones fuera del periodo comparado.")
            for fila in db.execute(select(Record.device_id, Record.biometric_user_id,
                                           Record.funcionario_id_external, Record.timestamp)
                                       .where(Record.record_id.in_(list(ids_raw_ci - ids_recuperados)[:20]))):
                print(f"       {fila[0]} | {fila[1]} | uuid={fila[2]} | {fila[3]}")

        _hr("10. COBERTURA")
        for device_id, status, count in db.execute(select(Coverage.device_id, Coverage.status,
                                                            func.count()).group_by(
                Coverage.device_id, Coverage.status)):
            print(f"  {device_id:<28} {status:<10} {count:>8}")
    print()
    print("Diagnostico finalizado. No se modifico informacion alguna.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
