from __future__ import annotations


class PlutoError(Exception):
    """Base error for Pluto commands."""

    exit_code = 1

    def __init__(self, message: str, *, data: object | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.data = data


class ValidationError(PlutoError):
    """Raised when user input is invalid."""


class NotFoundError(PlutoError):
    """Raised when a file or record cannot be found."""


class StorageError(PlutoError):
    """Raised when persistent memory storage fails."""


class AIError(PlutoError):
    """Raised for AI command failures."""


class WorkflowError(PlutoError):
    """Raised when a workflow cannot be loaded or executed."""


class ConfirmationRequiredError(PlutoError):
    """Raised when a risky operation needs explicit confirmation."""
