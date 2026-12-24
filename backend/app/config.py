"""Application settings. Every value can be set with an environment variable (prefix TWIGGY_
for app settings; GEMINI_API_KEY / GOOGLE_API_KEY for the LLM)."""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TWIGGY_", env_file=("../.env", ".env"), extra="ignore")

    env: str = "development"
    # TWIGGY_DATABASE_URL, or the DATABASE_URL / POSTGRES_URL that Vercel's Neon integration injects
    database_url: str = Field(default="postgresql+asyncpg://postgres:postgres@localhost:5432/twiggy",
                              validation_alias=AliasChoices("TWIGGY_DATABASE_URL", "DATABASE_URL", "POSTGRES_URL"))
    # Vercel sets VERCEL=1; serverless defaults (stateless MCP, no background ticker, in-process MCP) follow from it
    on_vercel: bool = Field(default=False, validation_alias=AliasChoices("TWIGGY_SERVERLESS", "VERCEL"))
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    public_base_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:5173"

    # auth
    token_ttl_hours: int = 24 * 7
    eval_token_ttl_hours: int = 24
    assistant_token_ttl_hours: int = 24 * 30    # connection tokens for Claude Desktop / Cursor / your own code
    assistant_token_rate_per_minute: int = 5
    eval_token_enabled: bool = True          # brief F12: disable in production
    eval_token_rate_per_minute: int = 120
    login_rate_per_minute: int = 10           # per account (password guessing)
    login_ip_rate_per_minute: int = 30        # per IP, across accounts
    signup_rate_per_minute: int = 10          # per IP

    # clock: fixed start instant (ISO, Asia/Kolkata if no offset) that then advances in real time.
    clock_start: str | None = None
    timezone: str = "Asia/Kolkata"

    # commerce rules (business assumptions, documented in ARCHITECTURE.md)
    road_factor: float = 1.3
    rider_speed_kmph: float = 20.0
    include_fixtures: bool = False            # tests only: make the fictional security fixtures visible
    handover_minutes: int = 0                 # dataset rule: ETA = prep_minutes + travel time (no extra buffer)
    delivery_base_fee: int = 25
    delivery_per_km_fee: int = 6
    delivery_fee_cap: int = 60                # the dataset defines no fees; these are the app's own, kept realistic
    delivery_free_km: float = 3.0
    free_delivery_above: int = 499
    platform_fee: int = 5
    high_value_threshold: int = 2000
    max_item_quantity: int = 20
    max_cart_items: int = 50
    confirmation_ttl_seconds: int = 600

    # MCP approval policy for external clients: elicit_if_supported | strict | trust_client
    mcp_approval_mode: str = "elicit_if_supported"
    # DNS-rebinding protection for /mcp (bearer auth is required regardless). "*" disables the host check.
    mcp_allowed_hosts: Annotated[list[str], NoDecode] = ["127.0.0.1:*", "localhost:*", "[::1]:*", "backend:*", "host.docker.internal:*"]
    mcp_allowed_origins: Annotated[list[str], NoDecode] = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]

    # suggestions: weather from Open-Meteo (no key). Override e.g. "rainy,24" for demos/tests.
    weather_enabled: bool = True
    weather_timeout_seconds: float = 2.5
    weather_override: str | None = None

    # order simulator
    sim_speed: float = 1.0                    # 10 = ten times faster than real time
    sim_tick_seconds: float = 2.0
    sim_enabled: bool | None = None           # default: on locally, off on serverless (status advances lazily)
    mcp_stateless: bool | None = None         # default: off locally (enables elicitation), on serverless

    # agent / LLM
    llm_provider: str = "auto"                # auto | gemini | heuristic
    gemini_model: str = "gemini-3.5-flash-lite"
    llm_timeout_seconds: float = 12.0          # the heuristic fallback is instant, so never wait long
    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    google_api_key: str | None = Field(default=None, validation_alias="GOOGLE_API_KEY")
    # USD per 1M tokens: {"model": [input, output]}; used only with provider-reported token usage
    # Introductory paid-tier prices through 2026-12-31 for 3.6/3.7 Flash; update when Google's prices change.
    # A model missing here is reported as "price unknown" (never guessed).
    llm_pricing_json: str = '{"gemini-3.5-flash-lite": [0.30, 2.50], ' \
                            '"gemini-3.6-flash": [0.75, 3.75], "gemini-3.7-flash": [0.75, 3.75], ' \
                            '"gemini-2.5-flash": [0.30, 2.50], "gemini-2.5-flash-lite": [0.10, 0.40]}'
    # "asgi" = call our own /mcp in-process (default on serverless, no network hop); otherwise an http(s) URL
    mcp_internal_url: str | None = None

    @field_validator("cors_origins", "mcp_allowed_hosts", "mcp_allowed_origins", mode="before")
    @classmethod
    def _split(cls, v):
        """Accept both "a,b" and '["a","b"]' (env files and docker-compose use either)."""
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                return json.loads(v)
            return [x.strip() for x in v.split(",") if x.strip()]
        return v

    @field_validator("gemini_api_key", "google_api_key", mode="before")
    @classmethod
    def _strip_key(cls, v):
        # a stray space or quotes around the key in .env silently breaks authentication
        if isinstance(v, str):
            v = v.strip().strip('"').strip("'").strip()
            return v or None
        return v

    @property
    def sim_active(self) -> bool:
        return self.sim_enabled if self.sim_enabled is not None else not self.on_vercel

    @property
    def mcp_is_stateless(self) -> bool:
        return self.mcp_stateless if self.mcp_stateless is not None else self.on_vercel

    @property
    def mcp_target(self) -> str:
        if self.mcp_internal_url:
            return self.mcp_internal_url
        return "asgi" if self.on_vercel else "http://127.0.0.1:8000/mcp/"

    @field_validator("on_vercel", mode="before")
    @classmethod
    def _bool_env(cls, v):
        return str(v).strip().lower() in ("1", "true", "yes") if v is not None else False

    @property
    def llm_key(self) -> str | None:
        return self.gemini_api_key or self.google_api_key

    @property
    def llm_pricing(self) -> dict[str, list[float]]:
        return json.loads(self.llm_pricing_json)


@lru_cache
def get_settings() -> Settings:
    return Settings()
