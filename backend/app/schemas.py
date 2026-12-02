from pydantic import BaseModel, Field
from typing import Optional, List, Literal
from datetime import datetime

Category = Literal["Flood", "Medical", "Trapped", "Fire"]
StatusLiteral = Literal["pending", "acknowledged", "dispatched", "resolved"]

class SOSCreate(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    category: Category
    headcount: int = Field(default=1, ge=1, le=10000)
    contact: Optional[str] = None
    notes: Optional[str] = None
    region: Optional[str] = "default"

class SOSOut(BaseModel):
    id: str
    latitude: float
    longitude: float
    category: str
    headcount: int
    severity: str
    status: str
    contact: Optional[str] = None
    notes: Optional[str] = None
    region: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    model_config = {"from_attributes": True}

class SOSStatusUpdate(BaseModel):
    status: StatusLiteral
    actor: Optional[str] = "command"

class ShelterCreate(BaseModel):
    name: str
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    capacity: int = Field(default=100, ge=0)
    occupancy: int = Field(default=0, ge=0)
    resources: List[str] = []
    region: Optional[str] = "default"

class ShelterOut(ShelterCreate):
    id: str
    model_config = {"from_attributes": True}

class AlertCreate(BaseModel):
    title: str
    message: str
    category: Category = "Flood"
    severity: Literal["low","medium","high","critical"] = "high"
    region: Optional[str] = "default"
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_km: Optional[float] = Field(default=10.0, gt=0, le=1000)
    created_by: Optional[str] = "command"

class AlertOut(AlertCreate):
    id: str
    created_at: Optional[datetime] = None
    model_config = {"from_attributes": True}

class SurgeRequest(BaseModel):
    virtual_users: int = Field(default=100, ge=1, le=5000)
    duration_s: int = Field(default=5, ge=1, le=60)
