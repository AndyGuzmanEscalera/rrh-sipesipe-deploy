import uuid
from datetime import date

from pydantic import BaseModel, Field


class MemberExceptionInput(BaseModel):
    date: date
    is_rest: bool = False
    is_unplanned: bool = False
    target_slot_id: uuid.UUID | None = None


class DuplicateShiftRoleInput(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    valid_from: date | None = None
    valid_to: date | None = None


class MemberInput(BaseModel):
    employee_id_external: uuid.UUID
    valid_from: date | None = None
    valid_to: date | None = None
    exceptions: list[MemberExceptionInput] = Field(default_factory=list)


class SlotInput(BaseModel):
    client_key: str | None = None
    work_shift_id: uuid.UUID
    label: str | None = Field(default=None, max_length=120)
    working_weekdays: int = Field(default=0, ge=0, le=127)
    rest_weekdays: int = Field(default=0, ge=0, le=127)
    members: list[MemberInput] = Field(default_factory=list)


class ShiftRoleSaveInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    valid_from: date
    valid_to: date
    organizational_unit_id_external: uuid.UUID | None = None
    rotator_pool: bool = False
    slots: list[SlotInput]


class ShiftRoleAmendInput(ShiftRoleSaveInput):
    modification_reason: str = Field(min_length=5, max_length=2000)


class ShiftRoleValidateResult(BaseModel):
    valid: bool
    errors: list[dict] = Field(default_factory=list)
    warnings: list[dict] = Field(default_factory=list)
    summary: dict = Field(default_factory=dict)