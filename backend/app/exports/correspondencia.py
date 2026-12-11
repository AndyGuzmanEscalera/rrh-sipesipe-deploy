"""Cliente Correspondencia para el export-worker (plan congelado al encolar)."""
from __future__ import annotations

import uuid
from typing import Any

from app.core.config import get_settings
from app.external.correspondencia.client import CorrespondenciaClient
from app.external.correspondencia.config import CorrespondenciaConfig
from app.external.correspondencia.errors import CorrespondenciaError
from app.external.correspondencia.schemas import Employee


def correspondencia_client_from_optional_token() -> CorrespondenciaClient | None:
    """Respaldo solo para scripts; el worker usa el plan congelado por defecto."""
    settings = get_settings()
    token = settings.correspondencia_api_token.get_secret_value()
    if not token:
        return None
    return CorrespondenciaClient(
        CorrespondenciaConfig(
            settings.correspondencia_api_url,
            token,
            settings.correspondencia_api_timeout,
        )
    )


class FrozenExportPlanClient:
    """Resuelve funcionarios desde employee_plan sin nueva delegación JWT."""

    def __init__(self, plan: list[dict[str, Any]], fallback: CorrespondenciaClient | None = None):
        self._plan = {str(row['employee_id']): row for row in plan}
        self._fallback = fallback

    def get_employee(self, employee_id: uuid.UUID) -> Employee:
        row = self._plan.get(str(employee_id))
        if row is not None:
            full_name = (row.get('full_name') or '').strip()
            first, _, last = full_name.partition(' ')
            if not first:
                first, last = 'Funcionario', ''
            return Employee(
                id=employee_id,
                first_name=first,
                last_name=last or '',
                document_number=row.get('document_number'),
                unit_name=row.get('unit_name'),
                position_name=row.get('position_name'),
                contract_type=row.get('contract_type'),
                is_active=True,
            )
        if self._fallback is not None:
            return self._fallback.get_employee(employee_id)
        raise CorrespondenciaError('employee_not_found', 404)


def correspondencia_client_for_export_job(plan: list[dict[str, Any]]):
    return FrozenExportPlanClient(plan, correspondencia_client_from_optional_token())