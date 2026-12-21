from app.attendance.evaluation_models import ShiftRoleDayInfo
from app.shift_roles.resolution import ResolvedShiftRoleDay


def shift_role_info(row: ResolvedShiftRoleDay | None) -> ShiftRoleDayInfo | None:
    if row is None:
        return None
    if row.kind == 'unplanned':
        return None
    campaign_id = row.campaign_id if row.campaign_id.int != 0 else None
    return ShiftRoleDayInfo(
        campaign_id=campaign_id,
        campaign_name=row.campaign_name,
        slot_id=row.slot_id,
        slot_label=row.slot_label,
        kind=row.kind,
    )