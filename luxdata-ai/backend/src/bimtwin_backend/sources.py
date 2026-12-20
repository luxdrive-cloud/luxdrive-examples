"""The boundary a real SCADA connection would plug into.

The user chose "simulator + adapter interface", so this separation has to be
real. Everything downstream - the alarm engine, the API, the viewer - consumes
`Reading` objects through `TelemetrySource` and never imports the simulator.
Swapping in OPC-UA means writing one class here, not touching the rest.

Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Reading:
    tag_id: str
    value: float
    #: OPC-UA style. `bad` means do not alarm on it - a stale or failed sensor
    #: must not masquerade as a process excursion.
    quality: str  # "good" | "uncertain" | "bad"
    timestamp: float


@runtime_checkable
class TelemetrySource(Protocol):
    """A thing that produces readings for known tags."""

    @property
    def name(self) -> str: ...

    def tag_ids(self) -> list[str]: ...

    def latest(self) -> dict[str, Reading]:
        """Most recent reading per tag. Cheap - called on every HTTP request."""
        ...

    def step(self, now: float) -> dict[str, Reading]:
        """Advance to `now` and return the readings that changed."""
        ...
