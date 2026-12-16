"""Timestamp-only data contract for the digital actogram.

Only the fields listed in ``OBSERVATION_FIELDS`` may cross storage, sync, export or diagnostic boundaries. Source paths and raw history rows never enter the contract: acquisition adapters return UTC microseconds derived from a narrow timestamp projection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

# Evidence states are deliberately distinct. A historical browser visit is an indirect proxy, not monitored quiet, direct input or proof of attention. Unavailable and monitored_quiet require coverage records and are never inferred from missing timestamps.
EVIDENCE_INDIRECT_HISTORY = "indirect_history"
EVIDENCE_DIRECT_INPUT = "direct_input"
EVIDENCE_MONITORED_QUIET = "monitored_quiet"
EVIDENCE_UNAVAILABLE = "unavailable"
EVIDENCE_KINDS = (
    EVIDENCE_INDIRECT_HISTORY,
    EVIDENCE_DIRECT_INPUT,
    EVIDENCE_MONITORED_QUIET,
    EVIDENCE_UNAVAILABLE,
)

OBSERVATION_FIELDS = (
    "device_id",
    "source_id",
    "evidence_kind",
    "timestamp_utc_us",
    "observed_offset_minutes",
    "cadence_seconds",
    "acquired_utc_us",
)

US_PER_SECOND = 1_000_000
US_PER_MINUTE = 60 * US_PER_SECOND
US_PER_HOUR = 60 * US_PER_MINUTE
US_PER_DAY = 24 * US_PER_HOUR

# Browser epoch offsets, exact integer arithmetic only.
WEBKIT_EPOCH_DELTA_US = 11_644_473_600 * US_PER_SECOND  # 1601-01-01 -> 1970-01-01
SAFARI_EPOCH_DELTA_US = 978_307_200 * US_PER_SECOND  # 2001-01-01 -> 1970-01-01

CONSENT_STATES = ("off", "enabled", "paused")


@dataclass(frozen=True)
class SourceDescriptor:
    """Allowlisted source metadata persisted in the local store (never a path)."""

    source_id: str
    label: str
    family: str
    evidence_kind: str = EVIDENCE_INDIRECT_HISTORY
    cadence_seconds: Optional[int] = None
    capability_note: str = ""

    def __post_init__(self):
        if self.evidence_kind not in EVIDENCE_KINDS:
            raise ValueError("unsupported evidence kind")
        if self.cadence_seconds is not None and (
            isinstance(self.cadence_seconds, bool) or not isinstance(self.cadence_seconds, int) or self.cadence_seconds <= 0
        ):
            raise ValueError("cadence_seconds must be a positive integer or None")


@dataclass(frozen=True)
class BrowserSource:
    """In-memory acquisition descriptor. ``path`` is intentionally absent from persistence and exports."""

    descriptor: SourceDescriptor
    path: object
    query_family: str = ""


@dataclass
class AcquisitionResult:
    """Result of one narrow read-only acquisition attempt."""

    status: str = "ok"
    timestamps_utc_us: List[int] = field(default_factory=list)
    invalid_count: int = 0
    error_code: Optional[str] = None

    def __post_init__(self):
        if self.status == "ok" and self.error_code is not None:
            raise ValueError("ok acquisition cannot carry an error_code")
        if self.status != "ok" and self.error_code is None:
            self.error_code = self.status


def is_valid_timestamp_utc_us(value, now_utc_us, future_slack_us=US_PER_DAY):
    """Validate an integer UTC microsecond timestamp without imposing a past cutoff.

    Any positive timestamp since the Unix epoch is kept, regardless of age. Values that are not exact integers (``bool`` is rejected), non-positive, or implausibly far in the future are invalid.
    """

    if isinstance(value, bool) or not isinstance(value, int):
        return False
    if value <= 0:
        return False
    if value > now_utc_us + future_slack_us:
        return False
    return True


def validate_observed_offset(value):
    """Return an integer UTC offset in minutes or None. Never infer an offset from local time."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("observed_offset_minutes must be an integer or None")
    if value < -12 * 60 or value > 14 * 60:
        raise ValueError("observed_offset_minutes out of range")
    return value
