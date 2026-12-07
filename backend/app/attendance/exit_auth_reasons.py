"""Motivos institucionales de papeleta de salida (GAM Sipe Sipe)."""

EXIT_AUTH_REASONS: dict[str, str] = {
    'medical_leave': 'Baja médica',
    'medical_care': 'Atención médica',
    'work_commission': 'Comisión de trabajo',
    'personal_unpaid': 'Asunto particular (sin goce de haberes)',
    'studies': 'Docencia, estudios universitarios y/o postgrado',
    'marriage': 'Matrimonio',
    'child_birth': 'Nacimiento de hijo(a)',
    'birthday': 'Onomástico/cumpleaños',
    'bereavement': 'Fallecimiento de padres, cónyuge, hermanos o hijos',
    'missed_punch': 'Omisión de marcado de entrada/salida',
    'hour_compensation': 'Compensación de horas trabajadas',
    'other': 'Otros',
}

EXIT_AUTH_DETAIL_REQUIRED = frozenset({'work_commission', 'hour_compensation', 'other'})

MODALITY_HOURS = 'hours'
MODALITY_DAYS = 'days'


def reason_label(code: str | None, fallback: str | None = None) -> str:
    if code and code in EXIT_AUTH_REASONS:
        return EXIT_AUTH_REASONS[code]
    if fallback:
        return fallback.strip()
    return 'Permiso autorizado'