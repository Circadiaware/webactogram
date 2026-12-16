"""Local-first digital actogram implementation (R1a personal edition)."""

from __future__ import annotations

from .model import (
    EVIDENCE_KINDS,
    OBSERVATION_FIELDS,
    AcquisitionResult,
    BrowserSource,
    SourceDescriptor,
)
from .store import ActogramStore
from .service import DigitalActogramService
from .live import (
    LiveSample,
    classify_windows_recency,
    default_live_sources,
    linux_capability,
    parse_ioreg_hid_idle_ns,
)

__all__ = [
    "AcquisitionResult",
    "ActogramStore",
    "BrowserSource",
    "DigitalActogramService",
    "EVIDENCE_KINDS",
    "LiveSample",
    "OBSERVATION_FIELDS",
    "SourceDescriptor",
    "classify_windows_recency",
    "default_live_sources",
    "linux_capability",
    "parse_ioreg_hid_idle_ns",
]
