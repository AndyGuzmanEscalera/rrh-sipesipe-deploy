"""PDF individual de asistencia (estructura similar a attendance_pdf.dart)."""
from datetime import date, timedelta
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.attendance.evaluation_models import DailyEvaluation, IndividualReport
from app.exports.service import INSTITUTION_NAME


INK = colors.HexColor('#172B3B')
ACCENT = colors.HexColor('#17635C')
MUTED = colors.HexColor('#4C6270')
LINE = colors.HexColor('#D8E2E6')
PAPER = colors.HexColor('#F3F7F8')


def _fmt_time(stamp, day: date) -> str:
    if stamp is None:
        return '-'
    if stamp.date() == day:
        return stamp.strftime('%H:%M')
    return stamp.strftime('%d/%m %H:%M')


def _observation(day: DailyEvaluation) -> str:
    parts = []
    if day.justification_observation:
        parts.append(day.justification_observation)
    if day.mark_justification_observation:
        parts.append(day.mark_justification_observation)
    return '\n'.join(parts)


def _visible_days(report: IndividualReport) -> list[DailyEvaluation]:
    days = []
    for day in report.days:
        excluded = set(day.excluded_record_ids)
        active_marks = [mark for mark in day.original_records if mark.record_id not in excluded]
        has_exit = bool(day.exit_authorizations) or bool(day.justification_observation)
        if active_marks or has_exit:
            days.append(day)
    return sorted(days, key=lambda item: item.date)


def build_attendance_pdf(report: IndividualReport, shift_name: str, shift_hours: str) -> bytes:
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=letter,
        leftMargin=26, rightMargin=26, topMargin=22, bottomMargin=24,
        title='Informe individual de asistencia',
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle('Title', parent=styles['Normal'], fontSize=11, textColor=ACCENT,
                                 spaceAfter=2, leading=13)
    subtitle_style = ParagraphStyle('Subtitle', parent=styles['Normal'], fontSize=10.5,
                                      textColor=INK, leading=12)
    label_style = ParagraphStyle('Label', parent=styles['Normal'], fontSize=6.8, textColor=MUTED,
                                 spaceAfter=1)
    value_style = ParagraphStyle('Value', parent=styles['Normal'], fontSize=8, textColor=INK,
                                 leading=10)
    cell_style = ParagraphStyle('Cell', parent=styles['Normal'], fontSize=6.5, textColor=INK)
    elements = [
        Paragraph(INSTITUTION_NAME.upper(), title_style),
        Paragraph('Informe individual de asistencia', subtitle_style),
        Spacer(1, 8),
    ]
    employee = report.employee
    header_rows = [
        ['Funcionario', employee.full_name],
        ['CI', employee.document_number or '-'],
        ['Periodo', _period_label(report)],
        ['Cargo', employee.position_name or '-'],
        ['Unidad', employee.unit_name or '-'],
        ['Turno asignado', f'{shift_name}  |  {shift_hours}'],
    ]
    header_table = Table(header_rows, colWidths=[1.1 * inch, 5.6 * inch])
    header_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), PAPER),
        ('BOX', (0, 0), (-1, -1), 0.5, LINE),
        ('TEXTCOLOR', (0, 0), (0, -1), MUTED),
        ('TEXTCOLOR', (1, 0), (1, -1), INK),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    elements.extend([header_table, Spacer(1, 8)])

    days = _visible_days(report)
    single_shift = report.single_shift
    if days:
        headers = _table_headers(single_shift)
        data = [headers]
        for day in days:
            data.append(_row_cells(day, single_shift, cell_style))
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), INK),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTSIZE', (0, 0), (-1, -1), 6.5),
            ('GRID', (0, 0), (-1, -1), 0.25, LINE),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, PAPER]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ]))
        elements.append(table)
    else:
        elements.append(Paragraph('No hay fechas con marcaciones activas en el periodo.',
                                  ParagraphStyle('Muted', parent=styles['Normal'],
                                                 fontSize=8, textColor=MUTED)))

    if report.summary is not None:
        elements.extend([
            Spacer(1, 8),
            Paragraph('Totales del periodo', value_style),
            Paragraph(
                f"Atraso (min): {_minutes(report.summary.total_late_minutes)} | "
                f"Salida anticipada (min): {_minutes(report.summary.total_early_exit_minutes)} | "
                f"Horas extra (min): {_minutes(report.summary.total_overtime_minutes)}",
                cell_style,
            ),
        ])
    doc.build(elements)
    return buffer.getvalue()


def _period_label(report: IndividualReport) -> str:
    if report.period is None:
        return '-'
    end = report.period.end_exclusive - timedelta(days=1)
    return f'{report.period.start_date.strftime("%d/%m/%Y")} al {end.strftime("%d/%m/%Y")}'


def _minutes(value) -> str:
    if value is None:
        return '-'
    return str(int(value))


def _table_headers(single_shift: bool) -> list[str]:
    if single_shift:
        return ['Fecha', 'Entrada', 'Salida', 'Atraso', 'Sal. ant.', 'H. extra',
                'Marc.', 'Estado', 'Observaciones']
    return ['Fecha', 'Ent. 1', 'Sal. 1', 'Ent. 2', 'Sal. 2', 'Atraso', 'Sal. ant.',
            'H. extra', 'Marc.', 'Estado', 'Observaciones']


def _row_cells(day: DailyEvaluation, single_shift: bool, style: ParagraphStyle) -> list:
    if single_shift:
        times = [
            _fmt_time(day.morning_entry or day.afternoon_entry, day.date),
            _fmt_time(day.final_exit or day.morning_exit, day.date),
        ]
    else:
        times = [
            _fmt_time(day.morning_entry, day.date),
            _fmt_time(day.morning_exit, day.date),
            _fmt_time(day.afternoon_entry, day.date),
            _fmt_time(day.final_exit, day.date),
        ]
    excluded = set(day.excluded_record_ids)
    mark_count = sum(1 for mark in day.original_records if mark.record_id not in excluded)
    return [
        day.date.strftime('%d/%m/%Y'),
        *times,
        _minutes(day.late_minutes),
        _minutes(day.early_exit_minutes),
        _minutes(day.overtime_minutes),
        str(mark_count),
        day.status.value,
        Paragraph(_observation(day).replace(' | ', '<br/>'), style),
    ]