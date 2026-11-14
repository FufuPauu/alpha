"""In-memory calculation tracer for pipeline steps.

Keeps a chronological log so the CLI and dashboard can show what was computed
without depending on the heavy Loguru settings stack.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from utils.platform import utc_now


def _now_iso() -> str:
    return utc_now().isoformat()


@dataclass(slots=True)
class TraceStep:
    """One recorded calculation or pipeline step."""

    timestamp: str
    step: str
    message: str
    payload: dict[str, Any] = field(default_factory=dict)


class CalcTrace:
    """Collect and print calculation steps as they happen."""

    def __init__(self, *, verbose: bool = True) -> None:
        self.verbose = verbose
        self.steps: list[TraceStep] = []
        self._t0 = datetime.now(timezone.utc)

    def elapsed_ms(self) -> int:
        delta = datetime.now(timezone.utc) - self._t0
        return int(delta.total_seconds() * 1000)

    def record(self, step: str, message: str, **payload: Any) -> TraceStep:
        clean = {key: _jsonable(value) for key, value in payload.items()}
        entry = TraceStep(timestamp=_now_iso(), step=step, message=message, payload=clean)
        self.steps.append(entry)
        if self.verbose:
            extras = " | ".join(f"{key}={value}" for key, value in clean.items())
            suffix = f" | {extras}" if extras else ""
            print(f"[{entry.timestamp}] +{self.elapsed_ms():5d}ms  {step}: {message}{suffix}", flush=True)
        return entry

    def as_dicts(self) -> list[dict[str, Any]]:
        return [
            {
                "timestamp": item.timestamp,
                "step": item.step,
                "message": item.message,
                **item.payload,
            }
            for item in self.steps
        ]


def _jsonable(value: Any) -> Any:
    if hasattr(value, "item") and callable(value.item):
        try:
            return value.item()
        except Exception:
            pass
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            return None
        return round(value, 6)
    if isinstance(value, (int, str, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value[:20]]
    if isinstance(value, dict):
        return {str(key): _jsonable(val) for key, val in list(value.items())[:30]}
    return str(value)
