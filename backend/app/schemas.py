from pydantic import BaseModel, Field
from typing import Optional, List, Literal
from datetime import datetime

Category = Literal["Flood", "Medical", "Trapped", "Fire"]
StatusLiteral = Literal["pending", "acknowledged", "dispatched", "resolved", "false_alarm"]
SeverityLiteral = Literal["low", "medium", "high", "critical"]
NeedLiteral = Literal["medical", "food", "power"]
RoleLiteral = Literal["CITIZEN", "RESPONDER", "ADMIN"]


class SOSCreate(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    category: Category
    headcount: int = Field(default=1, ge=1, le=10000)
    contact: Optional[str] = Field(default=None, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=2000)
    region: Optional[str] = Field(default="default", max_length=100)
    required_needs: List[NeedLiteral] = Field(default_factory=list, max_length=3)


class SOSPublicOut(BaseModel):
    id: str
    latitude: float
    longitude: float
    category: str
    headcount: int
    severity: str
    status: str
    region: Optional[str] = None
    parent_incident_id: Optional[str] = None
    duplicate_count: int = 0
    is_duplicate: bool = False
    assigned_unit: Optional[str] = None
    required_needs: List[str] = []
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class SOSResponderOut(SOSPublicOut):
    contact: Optional[str] = None
    notes: Optional[str] = None
    citizen_id: Optional[str] = None


class SOSStatusUpdate(BaseModel):
    status: StatusLiteral
    actor: Optional[str] = Field(default="command", max_length=100)
    reason: Optional[str] = Field(default=None, max_length=500)
    assigned_unit: Optional[str] = Field(default=None, max_length=100)


class SOSAssign(BaseModel):
    assigned_unit: str = Field(..., min_length=1, max_length=100)
    actor: Optional[str] = Field(default="command", max_length=100)


class ShelterRecommendation(BaseModel):
    shelter_id: str
    name: str
    distance_km: float
    eta_minutes: float
    available_capacity: int
    needs_supported: List[str] = []


class ShelterCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    capacity: int = Field(default=100, ge=0, le=1000000)
    occupancy: int = Field(default=0, ge=0, le=1000000)
    resources: List[str] = Field(default_factory=list, max_length=50)
    needs_supported: List[NeedLiteral] = Field(default_factory=list, max_length=3)
    region: Optional[str] = Field(default="default", max_length=100)


class ShelterOut(ShelterCreate):
    id: str
    model_config = {"from_attributes": True}


class OccupancyUpdate(BaseModel):
    delta: int = Field(..., ge=-100000, le=100000)


class AlertCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    message: str = Field(..., min_length=1, max_length=5000)
    category: Category = "Flood"
    severity: Literal["low", "medium", "high", "critical"] = "high"
    region: Optional[str] = Field(default="default", max_length=100)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius_km: Optional[float] = Field(default=10.0, gt=0, le=1000)
    created_by: Optional[str] = Field(default="command", max_length=100)


class AlertOut(AlertCreate):
    id: str
    created_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class SurgeRequest(BaseModel):
    virtual_users: int = Field(default=100, ge=1, le=5000)
    duration_s: int = Field(default=5, ge=1, le=60)


# --- Auth ---

class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(..., min_length=8, max_length=200)
    name: Optional[str] = Field(default=None, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=200)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = Field(default=None, min_length=10)


class UserOut(BaseModel):
    id: str
    email: str
    name: Optional[str] = None
    role: str
    is_active: bool = True
    created_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class AuditLogOut(BaseModel):
    id: str
    actor: str
    action: str
    entity: str
    entity_id: Optional[str] = None
    detail: Optional[str] = None
    actor_id: Optional[str] = None
    previous_status: Optional[str] = None
    new_status: Optional[str] = None
    reason: Optional[str] = None
    request_id: Optional[str] = None
    created_at: Optional[datetime] = None
    model_config = {"from_attributes": True}
