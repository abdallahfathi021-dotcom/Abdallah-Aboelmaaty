"""Request and response bodies for the API."""

from pydantic import BaseModel, ConfigDict


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DepartmentOut(ORMModel):
    id: int
    code: str
    name: str
    name_ar: str


class StageOut(ORMModel):
    id: int
    code: str
    sequence: int
    name: str
    name_ar: str
    department: DepartmentOut
    target_hours: int | None
    red_lane_only: bool
