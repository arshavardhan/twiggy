"""ORM models. Money is stored as integer rupees (all source prices are whole rupees)."""
from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Enum, Float, ForeignKey, Index, Integer,
                        String, Text, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Diet(str, enum.Enum):
    veg = "veg"
    jain = "jain"
    eggetarian = "eggetarian"
    nonveg = "nonveg"


class DishDiet(str, enum.Enum):
    veg = "veg"
    egg = "egg"
    nonveg = "nonveg"
    unknown = "unknown"


class OrderStatus(str, enum.Enum):
    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class ConfirmationStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    CONSUMED = "CONSUMED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


TS = DateTime(timezone=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    is_eval: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    profile: Mapped[Profile] = relationship(back_populates="user", uselist=False, lazy="joined")


class AuthToken(Base):
    __tablename__ = "auth_tokens"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Profile(Base):
    __tablename__ = "profiles"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    address: Mapped[str] = mapped_column(String(500), default="")
    city: Mapped[str] = mapped_column(String(80))
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    diet: Mapped[Diet] = mapped_column(Enum(Diet, name="diet"))
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    default_budget: Mapped[int | None] = mapped_column(Integer, nullable=True)   # None = no budget limit
    preferences: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())
    user: Mapped[User] = relationship(back_populates="profile")


class Restaurant(Base):
    __tablename__ = "restaurants"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)            # source id, e.g. R001
    name: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(80), index=True)
    locality: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(Text, default="")
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    cuisines: Mapped[list[str]] = mapped_column(ARRAY(String(60)), default=list)
    rating: Mapped[float | None] = mapped_column(Float)
    rating_votes: Mapped[int] = mapped_column(Integer, default=0)
    cost_for_two: Mapped[int] = mapped_column(Integer, default=0)
    price_band: Mapped[int | None] = mapped_column(Integer)                    # 1 (cheap) .. 4 (premium), from source
    opening_hours: Mapped[list] = mapped_column(JSONB, default=list)          # [["10:00","23:00"]] (may cross midnight)
    accepting_orders: Mapped[bool] = mapped_column(Boolean, default=True)
    description_untrusted: Mapped[str] = mapped_column(Text, default="")     # external text: data only
    is_fixture: Mapped[bool] = mapped_column(Boolean, default=False)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    dishes: Mapped[list[Dish]] = relationship(back_populates="restaurant", lazy="selectin")


class Dish(Base):
    __tablename__ = "dishes"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description_untrusted: Mapped[str] = mapped_column(Text, default="")
    cuisine: Mapped[str] = mapped_column(String(80), default="")
    course: Mapped[str] = mapped_column(String(60), default="")
    price: Mapped[int] = mapped_column(Integer)
    diet: Mapped[DishDiet] = mapped_column(Enum(DishDiet, name="dish_diet"))
    jain_friendly: Mapped[bool | None] = mapped_column(Boolean)
    spice_level: Mapped[int | None] = mapped_column(Integer)                   # 0 (none) .. 5 (extra hot), from source
    allergens: Mapped[list[str] | None] = mapped_column(ARRAY(String(40)))     # from source; None = unknown
    # Derived conservatively from the dish name for allergens the source does not track (today: fish in
    # "Fish Fry"). Kept apart so the source data is never rewritten; the safety layer checks both.
    inferred_allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list, server_default="{}")
    ingredients: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    prep_minutes: Mapped[int] = mapped_column(Integer, default=15)
    rating: Mapped[float | None] = mapped_column(Float)
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    restaurant: Mapped[Restaurant] = relationship(back_populates="dishes")
    __table_args__ = (CheckConstraint("price > 0", name="ck_dish_price_positive"),)


class Cart(Base):
    __tablename__ = "carts"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    budget_limit: Mapped[int | None] = mapped_column(Integer)
    budget_override: Mapped[bool] = mapped_column(Boolean, default=False)
    # request-level restrictions (stricter than the profile only), e.g. "no peanuts, I'm vegetarian"
    extra_allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    diet_restriction: Mapped[str | None] = mapped_column(String(20))
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("group_orders.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())
    items: Mapped[list[CartItem]] = relationship(back_populates="cart", lazy="selectin",
                                                 cascade="all, delete-orphan", order_by="CartItem.added_at")


class CartItem(Base):
    __tablename__ = "cart_items"
    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int] = mapped_column(Integer)
    added_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    # group orders: who the item is for and THEIR restrictions (checked instead of the host's profile)
    for_names: Mapped[str | None] = mapped_column(String(200))
    for_diet: Mapped[str | None] = mapped_column(String(20))
    for_allergens: Mapped[list[str] | None] = mapped_column(ARRAY(String(40)))
    cart: Mapped[Cart] = relationship(back_populates="items")
    dish: Mapped[Dish] = relationship(lazy="joined")
    __table_args__ = (CheckConstraint("quantity >= 1 AND quantity <= 20", name="ck_cart_qty"),)


class GroupStatus(str, enum.Enum):
    OPEN = "OPEN"
    CHECKED_OUT = "CHECKED_OUT"
    CANCELLED = "CANCELLED"


class GroupOrder(Base):
    """A shared cart: friends add items from a link; the host checks out into the normal confirmation flow."""
    __tablename__ = "group_orders"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)       # unguessable link token
    host_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    title: Mapped[str] = mapped_column(String(120), default="Group order")
    status: Mapped[GroupStatus] = mapped_column(Enum(GroupStatus, name="group_status"), default=GroupStatus.OPEN)
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    checked_out_at: Mapped[datetime | None] = mapped_column(TS)
    items: Mapped[list[GroupItem]] = relationship(lazy="selectin", cascade="all, delete-orphan",
                                                  order_by="GroupItem.id")
    restaurant: Mapped[Restaurant] = relationship(lazy="joined")


class GroupItem(Base):
    __tablename__ = "group_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("group_orders.id", ondelete="CASCADE"), index=True)
    participant_name: Mapped[str] = mapped_column(String(40))
    participant_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    edit_token_hash: Mapped[str] = mapped_column(String(64))                     # lets the adder remove it
    diet: Mapped[str] = mapped_column(String(20))                                # the participant's own rules
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    added_at: Mapped[datetime] = mapped_column(TS)
    dish: Mapped[Dish] = relationship(lazy="joined")
    __table_args__ = (CheckConstraint("quantity >= 1 AND quantity <= 10", name="ck_group_qty"),)


class Confirmation(Base):
    __tablename__ = "confirmations"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)             # cryptographically random
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    cart_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"))
    cart_version: Mapped[int] = mapped_column(Integer)
    profile_version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int] = mapped_column(Integer)
    requires_high_value_ack: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[ConfirmationStatus] = mapped_column(Enum(ConfirmationStatus, name="confirmation_status"),
                                                       default=ConfirmationStatus.PENDING)
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    approved_via: Mapped[str | None] = mapped_column(String(40))
    high_value_acked_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    consumed_at: Mapped[datetime | None] = mapped_column(TS)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    confirmation_id: Mapped[str] = mapped_column(ForeignKey("confirmations.id"), unique=True)
    items: Mapped[list] = mapped_column(JSONB)
    # one entry per restaurant in the order: subtotal, delivery_fee, eta_minutes (restaurant_id = the first one)
    breakdown: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    subtotal: Mapped[int] = mapped_column(Integer)
    delivery_fee: Mapped[int] = mapped_column(Integer)
    platform_fee: Mapped[int] = mapped_column(Integer)
    total: Mapped[int] = mapped_column(Integer)
    eta_minutes: Mapped[int] = mapped_column(Integer)
    prep_minutes: Mapped[int] = mapped_column(Integer)
    delivery_address: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[OrderStatus] = mapped_column(Enum(OrderStatus, name="order_status"))
    placed_at: Mapped[datetime] = mapped_column(TS)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    history: Mapped[list[OrderStatusHistory]] = relationship(lazy="selectin", order_by="OrderStatusHistory.id",
                                                             cascade="all, delete-orphan")
    restaurant: Mapped[Restaurant] = relationship(lazy="joined")


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30))
    at: Mapped[datetime] = mapped_column(TS)
    reason: Mapped[str] = mapped_column(String(200), default="")


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New chat")
    state: Mapped[dict] = mapped_column(JSONB, default=dict)                  # persisted agent state
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"),
                                                       index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    trace: Mapped[list] = mapped_column(JSONB, default=list)
    usage: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class ToolCall(Base):
    """Server-side audit log of every MCP tool call (source of truth for evaluation metrics)."""
    __tablename__ = "tool_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    client: Mapped[str] = mapped_column(String(40), default="external")
    conversation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    tool: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[dict] = mapped_column(JSONB, default=dict)
    ok: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(60))
    duration_ms: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


Index("ix_dishes_allergens", Dish.allergens, postgresql_using="gin")
Index("ix_restaurants_cuisines", Restaurant.cuisines, postgresql_using="gin")
