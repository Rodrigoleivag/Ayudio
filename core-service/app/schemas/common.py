import uuid
from datetime import datetime, time

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TimeRange(BaseModel):
    weekday: int = Field(ge=0, le=6, description="0=lunes ... 6=domingo")
    start: time
    end: time

    @field_validator("end")
    @classmethod
    def _order(cls, v: time, info):
        start = info.data.get("start")
        if start is not None and v <= start:
            raise ValueError("end must be after start")
        return v


class Page(BaseModel):
    items: list
    total: int


class SlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime
    local_date: str
    local_time: str
    label: str
    professional_id: uuid.UUID
    professional_name: str
    branch_id: uuid.UUID
    branch_name: str
