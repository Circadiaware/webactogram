"""Timestamp-only live sampling adapters and capability probes.

The live loop samples a boolean/three-state observation at explicit polling ticks: ``direct_input`` when a source's last-input recency falls inside the configured sampling window, ``monitored_quiet`` when the probe is available and no such input occurred, and ``unavailable`` when the probe cannot supply evidence. It never captures keys, content, application names or titles, and a probe failure is never converted into quiet.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional

from .model import EVIDENCE_DIRECT_INPUT, SourceDescriptor

WINDOWS_SOURCE_ID = "live:windows:input"
LINUX_SOURCE_ID = "live:linux:input"
MACOS_SOURCE_ID = "live:macos:input"


@dataclass(frozen=True)
class LiveSample:
    state: str
    observed_offset_minutes: Optional[int]
    capability_code: Optional[str] = None


def classify_windows_recency(last_input_tick_ms, now_tick_ms, window_seconds):
    """Pure classification of GetLastInputInfo recency with 32-bit tick wrap handling."""

    if isinstance(last_input_tick_ms, bool) or isinstance(now_tick_ms, bool):
        raise ValueError("tick values must be integers")
    if not isinstance(last_input_tick_ms, int) or not isinstance(now_tick_ms, int):
        raise ValueError("tick values must be integers")
    if not isinstance(window_seconds, int) or window_seconds < 1:
        raise ValueError("window_seconds must be a positive integer")
    idle_ms = (now_tick_ms - last_input_tick_ms) & 0xFFFFFFFF
    return "direct_input" if idle_ms <= window_seconds * 1000 else "monitored_quiet"


def parse_ioreg_hid_idle_ns(output):
    """Parse only HIDIdleTime nanoseconds from documented ioreg output; return None otherwise."""

    if not isinstance(output, str):
        return None
    match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', output)
    if match is None:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def classify_idle_seconds(idle_seconds, window_seconds):
    if idle_seconds is None or idle_seconds < 0:
        return "unavailable"
    return "direct_input" if idle_seconds <= window_seconds else "monitored_quiet"


def linux_capability(env=None):
    """Report concrete Linux session restrictions instead of pretending recency is available."""

    env = os.environ if env is None else env
    session = (env.get("XDG_SESSION_TYPE") or "").lower()
    has_display = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
    if not has_display and session not in ("x11", "wayland"):
        return {"available": False, "adapter": "linux_input_recency", "code": "no_display_session"}
    return {
        "available": False,
        "adapter": "linux_input_recency",
        "code": "linux_compositor_no_portable_input_recency_api",
    }


def macos_capability(which=None):
    which = shutil.which if which is None else which
    if which("ioreg"):
        return {"available": True, "adapter": "macos_ioreg_hididletime", "code": "ioreg_available"}
    return {"available": False, "adapter": "macos_ioreg_hididletime", "code": "ioreg_not_found"}


def windows_capability(platform_name=None):
    platform_name = sys.platform if platform_name is None else platform_name
    if platform_name == "win32":
        return {"available": True, "adapter": "windows_getlastinputinfo", "code": "getlastinputinfo_available"}
    return {"available": False, "adapter": "windows_getlastinputinfo", "code": "not_windows"}


def _local_offset_minutes():
    """Read the current OS UTC offset for the sampling instant; never used for historical browser timestamps."""

    import datetime as _dt

    offset = _dt.datetime.now().astimezone().utcoffset()
    return None if offset is None else int(offset.total_seconds() // 60)


class WindowsInputProbe:
    """Real Windows GetLastInputInfo recency probe (no hooks, no key content)."""

    capability = staticmethod(windows_capability)

    def sample(self, now_utc_us, window_seconds):
        if sys.platform != "win32":
            return LiveSample("unavailable", None, "not_windows")
        try:
            import ctypes

            class LastInputInfo(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LastInputInfo()
            info.cbSize = ctypes.sizeof(LastInputInfo)
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            if not user32.GetLastInputInfo(ctypes.byref(info)):
                return LiveSample("unavailable", _local_offset_minutes(), "getlastinputinfo_failed")
            now_tick = int(kernel32.GetTickCount64()) & 0xFFFFFFFF
            state = classify_windows_recency(int(info.dwTime), now_tick, int(window_seconds))
            return LiveSample(state, _local_offset_minutes())
        except Exception:
            return LiveSample("unavailable", _local_offset_minutes(), "windows_probe_error")


class LinuxInputProbe:
    """Capability-qualified Linux probe: reports real unavailability for unsupported sessions."""

    capability = staticmethod(linux_capability)

    def sample(self, now_utc_us, window_seconds):
        capability = linux_capability()
        return LiveSample("unavailable", _local_offset_minutes(), capability["code"])


class MacOSInputProbe:
    """Documented ioreg HIDIdleTime fallback; unverified on a real macOS host in this environment."""

    capability = staticmethod(macos_capability)

    def sample(self, now_utc_us, window_seconds):
        if sys.platform != "darwin":
            return LiveSample("unavailable", None, "not_darwin")
        capability = macos_capability()
        if not capability["available"]:
            return LiveSample("unavailable", _local_offset_minutes(), capability["code"])
        try:
            result = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem", "-d", "1"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            idle_ns = parse_ioreg_hid_idle_ns(result.stdout)
            if idle_ns is None:
                return LiveSample("unavailable", _local_offset_minutes(), "ioreg_hididletime_missing")
            state = classify_idle_seconds(idle_ns / 1_000_000_000.0, window_seconds)
            return LiveSample(state, _local_offset_minutes(), "ioreg_hididletime")
        except Exception:
            return LiveSample("unavailable", _local_offset_minutes(), "ioreg_probe_error")


def default_live_sources(platform_name=None):
    """Return one honest live source descriptor for the current platform."""

    platform_name = sys.platform if platform_name is None else platform_name
    if platform_name == "win32":
        return [
            SourceDescriptor(
                source_id=WINDOWS_SOURCE_ID,
                label="This Windows device - last-input recency",
                family="windows_live",
                evidence_kind=EVIDENCE_DIRECT_INPUT,
                capability_note=(
                    "Live timestamp-only sampling uses Windows GetLastInputInfo recency, never hooks or key content. "
                    "A tick is direct_input when last input falls inside the selected sampling window, monitored_quiet when it does not, and unavailable if the probe fails. Sampling stops when paused, stopped, the page/collector is closed or the OS suspends the process; no sample is invented for those periods."
                ),
            )
        ]
    if platform_name == "darwin":
        return [
            SourceDescriptor(
                source_id=MACOS_SOURCE_ID,
                label="This Mac - HID idle time (ioreg)",
                family="macos_live",
                evidence_kind=EVIDENCE_DIRECT_INPUT,
                capability_note=(
                    "Live timestamp-only sampling attempts the documented ioreg HIDIdleTime fallback when ioreg is installed. "
                    "This adapter path has not been verified on a real macOS host; failures are recorded as unavailable, never monitored_quiet. Sampling stops when paused, closed or suspended."
                ),
            )
        ]
    capability = linux_capability()
    return [
        SourceDescriptor(
            source_id=LINUX_SOURCE_ID,
            label="This Linux session - input recency probe",
            family="linux_live",
            evidence_kind=EVIDENCE_DIRECT_INPUT,
            capability_note=(
                "Linux input recency depends on session/compositor support ({code}). "
                "This adapter reports unavailable rather than manufacturing monitored_quiet; sampling stops when paused, closed or suspended."
            ).format(code=capability["code"]),
        )
    ]


def probe_for_source(source_id, platform_name=None):
    """Return the live probe for a logical live source identifier."""

    if source_id == WINDOWS_SOURCE_ID:
        return WindowsInputProbe()
    if source_id == MACOS_SOURCE_ID:
        return MacOSInputProbe()
    if source_id == LINUX_SOURCE_ID:
        return LinuxInputProbe()
    raise KeyError("unknown live source")
