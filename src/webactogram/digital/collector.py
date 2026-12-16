"""Foreground live collector loop for timestamp-only sampling.

This is an explicit foreground process: when it exits, is paused by the user, or the OS suspends it, no samples are produced and those periods remain gaps in the sampling tape. OS-supported background launch (for example Task Scheduler or a user systemd/launchd unit) can run this same command, but no autostart or service is installed automatically.
"""

from __future__ import annotations

import argparse
import sys
import time

from .service import DigitalActogramService
from .store import ActogramStore, default_data_dir


def run_foreground(service, sleep_seconds=1.0, max_iterations=None, sleep=time.sleep, stop_event=None):
    """Poll due live sources repeatedly; injected service/clock make tests deterministic."""

    iterations = 0
    events = []
    while max_iterations is None or iterations < max_iterations:
        if stop_event is not None and stop_event.is_set():
            break
        result = service.poll_live_once()
        recorded = [r for r in result["results"] if r.get("status") in ("appended", "extended")]
        events.append(recorded)
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break
        sleep(sleep_seconds)
    return events


def build_parser():
    parser = argparse.ArgumentParser(
        prog="webactogram-collect",
        description="Run the timestamp-only live collector in the foreground. Enabled and configured sources are sampled at their saved cadence; paused or stopped sources are not sampled. Closing this process or suspending the OS leaves gaps, never quiet.",
    )
    parser.add_argument("--data-dir", default=None, help="Local data directory shared with webactogram-gui.")
    parser.add_argument("--sleep", type=float, default=1.0, help="Scheduler wake interval in seconds; saved source cadence still controls actual ticks.")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    data_dir = args.data_dir or str(default_data_dir())
    store = ActogramStore(data_dir + "/actogram.sqlite3" if not str(data_dir).endswith("actogram.sqlite3") else data_dir)
    service = DigitalActogramService(store)
    print("WebActogram foreground live collector started. Samples are recorded only for enabled, configured sources while this process runs; Ctrl+C stops collection without deleting history.")
    try:
        run_foreground(service, sleep_seconds=max(0.1, args.sleep))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
