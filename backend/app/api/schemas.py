from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.safety import normalize_diet

DietIn = Literal["veg", "jain", "eggetarian", "nonveg", "vegetarian", "non-vegetarian", "non-veg"]


class ProfileIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, min_length=2, max_length=80)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    diet: DietIn | None = None
    allergens: list[str] | None = Field(default=None, max_length=20)
    default_budget: int | None = Field(default=None, ge=50, le=100000)
    preferences: str | None = Field(default=None, max_length=1000)

    @field_validator("allergens")
    @classmethod
    def _a(cls, v):
        if v is not None:
            for a in v:
                if not isinstance(a, str) or len(a) > 40:
                    raise ValueError("each allergen must be a short string")
        return v


class SignupIn(ProfileIn):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    city: str = Field(min_length=2, max_length=80)
    diet: DietIn = "veg"


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EvalTokenIn(BaseModel):
    """Exact contract from the brief: {"diet","allergens","city","budget"}."""
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = Field(min_length=2, max_length=80)
    budget: int | None = Field(default=None, ge=1, le=100000, description="Optional; omitted = no budget limit")

    @field_validator("diet")
    @classmethod
    def _d(cls, v):
        return normalize_diet(v)


class CartItemIn(BaseModel):
    model_config = {"extra": "forbid"}
    dish_id: str = Field(min_length=1, max_length=60)
    quantity: int = Field(default=1, ge=0, le=20)
    mode: Literal["add", "set"] = "add"
    budget: int | None = Field(default=None, ge=1, le=100000)
    allow_over_budget: bool = False
    replace_cart: bool = False
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] | None = None
    exclude_allergens: list[str] | None = Field(default=None, max_length=10)


class PlaceIn(BaseModel):
    model_config = {"extra": "forbid"}
    confirmation_id: str = Field(min_length=8, max_length=64)
    high_value_ack: bool = False


class ApproveIn(BaseModel):
    high_value_ack: bool = False


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    stream: bool = True


class GroupCreateIn(BaseModel):
    model_config = {"extra": "forbid"}
    restaurant_id: str = Field(min_length=1, max_length=40)
    title: str | None = Field(default=None, max_length=120)


class GroupItemIn(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=1, max_length=40, description="Shown to the group")
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(default_factory=list, max_length=20)
    dish_id: str = Field(min_length=1, max_length=60)
    quantity: int = Field(default=1, ge=1, le=10)


class DemoIn(BaseModel):
    account: Literal["veg", "jain", "nonveg"] = "veg"
