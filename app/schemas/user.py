from pydantic import BaseModel, EmailStr
from typing import Literal, Optional
from datetime import datetime


class UserOut(BaseModel):
    id: str
    first_name: str
    last_name: str
    name: str = ""
    email: str
    role: str
    avatar_url: Optional[str] = None
    business_name: Optional[str] = None
    business_logo_url: Optional[str] = None
    receipt_template: Optional[str] = None
    is_kyc_verified: bool
    is_active: bool
    is_email_verified: bool
    is_admin: bool = False
    admin_role: Optional[str] = None
    is_agent: bool = False
    phone: Optional[str] = None
    location: Optional[str] = None
    website: Optional[str] = None
    bio: Optional[str] = None
    country_code: Optional[str] = None
    completion_percentage: int = 60
    # Reputation
    rating: float = 0.0
    rating_count: float = 0.0
    completion_rate: float = 0.0
    dispute_rate: float = 0.0
    total_volume: float = 0.0
    badges: list = []
    # Risk flags (visible to own user & admin)
    wallet_frozen: bool = False
    withdrawals_blocked: bool = False
    created_at: datetime

    model_config = {"from_attributes": True}

    def model_post_init(self, __context):
        self.name = f"{self.first_name} {self.last_name}"


class UserPublic(BaseModel):
    id: str
    name: str = ""
    first_name: str
    last_name: str
    email: str
    role: str
    avatar_url: Optional[str] = None
    is_kyc_verified: bool
    created_at: datetime

    model_config = {"from_attributes": True}

    def model_post_init(self, __context):
        self.name = f"{self.first_name} {self.last_name}"


class UpdateProfileRequest(BaseModel):
    # Default role for new deals. Every account can buy and sell; the role is chosen again on each deal.
    role: Optional[Literal["buyer", "seller"]] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    website: Optional[str] = None
    bio: Optional[str] = None


class UserSettingsOut(BaseModel):
    dark_mode: str
    email_notifications: bool
    push_notifications: bool
    sms_notifications: bool
    transaction_notifications: bool
    marketing_notifications: bool
    security_notifications: bool
    default_currency: str
    interface_language: str = "en"
    two_factor_enabled: bool

    model_config = {"from_attributes": True}


class UpdateSettingsRequest(BaseModel):
    dark_mode: Optional[str] = None
    email_notifications: Optional[bool] = None
    push_notifications: Optional[bool] = None
    sms_notifications: Optional[bool] = None
    transaction_notifications: Optional[bool] = None
    marketing_notifications: Optional[bool] = None
    security_notifications: Optional[bool] = None
    default_currency: Optional[str] = None
    interface_language: Optional[str] = None
    two_factor_enabled: Optional[bool] = None
