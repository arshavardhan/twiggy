"""Domain errors with stable machine-readable codes, shared by REST, MCP and the agent."""
from __future__ import annotations

from typing import Any


class DomainError(Exception):
    status = 400

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None, status: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        if status:
            self.status = status

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class NotFound(DomainError):
    status = 404


class Unauthorized(DomainError):
    status = 401


class Conflict(DomainError):
    status = 409


class SafetyViolation(DomainError):
    """Raised when the safety layer rejects an action. details['violations'] lists each rule hit."""
    status = 422
