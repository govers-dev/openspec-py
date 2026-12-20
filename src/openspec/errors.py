"""Shared CLI errors and JSON diagnostic helpers."""

from __future__ import annotations

from typing import Any


class OpenSpecError(Exception):
    """A command failure that can be rendered as a diagnostic."""

    def __init__(
        self,
        message: str,
        code: str = "command_error",
        *,
        target: str | None = None,
        fix: str | None = None,
        severity: str = "error",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.target = target
        self.fix = fix
        self.severity = severity

    def diagnostic(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.target:
            payload["target"] = self.target
        if self.fix:
            payload["fix"] = self.fix
        return payload


def diagnostic_from_error(error: BaseException, fallback_code: str = "command_error") -> dict[str, Any]:
    if isinstance(error, OpenSpecError):
        return error.diagnostic()
    return {
        "severity": "error",
        "code": fallback_code,
        "message": str(error),
    }
