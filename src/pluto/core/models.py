from __future__ import annotations

from dataclasses import dataclass, asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any


class Status(str, Enum):
    OK = "ok"
    ERROR = "error"


@dataclass(slots=True)
class JSONResponse:
    status: Status
    message: str
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "message": self.message,
            "data": _serialize(self.data),
        }


def ok(data: Any = None, message: str = "ok") -> JSONResponse:
    return JSONResponse(status=Status.OK, message=message, data=data)


def error(message: str, data: Any = None) -> JSONResponse:
    return JSONResponse(status=Status.ERROR, message=message, data=data)


def _serialize(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_serialize(item) for item in value]
    if is_dataclass(value):
        return {key: _serialize(item) for key, item in asdict(value).items()}
    if hasattr(value, "__dict__"):
        return {
            key: _serialize(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    return str(value)
