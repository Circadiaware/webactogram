# WebActogram digital actogram redesign: interactive mockup R1a

This directory archives the reviewed R1a interactive design mockup for future reference. It is a standalone, offline, synthetic design preview for discussion and review, not an implementation, release, validated analysis tool, or medical device.

## Files and offline use

- [index-r1a.html](index-r1a.html) — personal preview with first-use setup, pairing simulation, sampling tape, local export, and optional illustrative research lenses.
- [participant-r1a.html](participant-r1a.html) — participant share preview with the same observation, pairing, sampling-tape, and local export workflows, but without setup controls or optional analysis and screening lenses.

Download either or both files from this directory on the default branch and open a file directly by double-clicking it or using File → Open in a modern browser. No server, installation, browser extension, build step, or network connection is required. The filenames identify the R1a correction set; some reviewed in-page labels still say "R1" or "preview R1".

## Short walkthrough

1. Open the personal file. The synthetic record covers 2–29 November 2026 with a simulated "now" of 29 November 2026 at 23:45 local time (UTC+01:00). Inspect a cell and switch date ranges, bin sizes, 24-hour or 48-hour plot, and source visibility. Quiet means observed with no input, hatched means unavailable rather than zero, and rings mark indirect retrospective proxies rather than coverage.
2. Use "First-use setup" to see the shared-device refusal, single-user opt-in, and platform limits. Use "Invite device" to test the simulated pairing panel: the QR code is inert, and the manual path accepts the inert address and short code after trying a wrong code first.
3. Use the recording panel to simulate input, offline peer cases, reconnection, Refresh, pause, and resume. Refresh merges queued local and peer runs without duplicates. The "Sampling tape" shows per-window polls and compressed input runs rather than continuous active minutes.
4. Use "Export" to preview fields and download local SVG, PNG, JSON, and CSV artifacts. In the personal file, the optional research section demonstrates placeholder Model A and Model B lenses plus screening concepts; toggling hypothesis bands does not alter cells, counts, or exports.
5. Repeat the observation, pairing, sampling-tape, and export checks in `participant-r1a.html`; setup and analysis or screening controls are absent there.

## Interpretation boundaries

All visible events are deterministic synthetic data generated locally by each HTML file. Capture, platform permissions, pairing, QR scanning, network synchronization, and exports are simulated in the page: no real input is collected, no camera is used, no network request is made, and no real pairing or clinical processing occurs. The platform names and capability notes are illustrative UI copy, not verified operating-system behavior.

The mockup displays a finite synthetic date range and fixed example views, but those display limits are not recording rules. The accepted design direction is that views and examples never limit recording: recording retains the earliest eligible history and continues prospectively while enabled. Model B represents the closer conceptual direction: within-person observations without assuming regular sleep, forcing drift, or applying a fixed population schedule. Both models, all hypothesis numbers, and the screening section are illustrative and unvalidated; they are not computed clinical outputs, scores, diagnoses, or validated clinical claims.

The participant file is physically separated from the personal file and omits participant-facing setup and analysis or screening markup and controls while exporting observations only. This is a preview file split, not a validated blinding protocol or security boundary: the HTML source is readable and can be inspected or modified, and no randomization, allocation concealment, or study blinding validation is provided. A real study would need a separately validated participant workflow.

## Integrity

These are the exact reviewed standalone R1a bytes, not R1 or the earlier preview build:

- `index-r1a.html`: SHA-256 `0370871d0b19b884723eab3847ef8d1d7d1ad3838b5ffeeeebfcf5cf138c4cd5`
- `participant-r1a.html`: SHA-256 `d7f0fd542120332c1c66776fe5dbf386d4f1b0ab76eb32f92aad8adddcfde6b0`

Existing QA for these exact standalone bytes recorded 21/21 focused offline checks passing, including offline loading, local interactions, zero external requests, consistent sampling-window wording, and participant analysis-token absence. That evidence was reused unchanged; no new UI tests were run for this archive.
