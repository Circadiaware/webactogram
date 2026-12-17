# WebActogram digital actogram: simplified interactive design mockup

This directory contains a standalone, offline, synthetic simplified variant of the approved R1a digital actogram design. It is a design preview for discussion, not production code, a release, a validated analysis tool or a medical device. It does not modify or replace the archived R1a files.

## Files and offline use

- [index.html](index.html) — simplified personal preview. Opens directly on the graph with compact recording and sync status, accessible Pause/Resume, Refresh, Export, a Devices hub for setup, pairing and advanced recording, a keyboard-accessible View sheet for range and graph options, a contextual selected-bin inspector, sampling tape on demand, and optional collapsed personal research.
- [participant.html](participant.html) — separately built participant share preview. It keeps the graph, pairing, sampling tape, pause, refresh and observation exports while physically omitting personal research, illustrative models, screening text, overlays and first-use setup controls and code.

Save either file and open it directly by double-clicking or through File → Open in a modern browser. No server, installation, build step, extension or network connection is required. The files use only inline HTML, CSS, SVG and JavaScript.

## Short walkthrough

1. Open `index.html` at phone or desktop width. The chart begins near the top; the mini key names the primary device (upper solid lane) and peer (lower dotted lane), monitored quiet, unavailable hatching and indirect proxy rings. The visible range and active view summary sit above the chart; open **View** to change date range, display bin, 24/48-hour mode or visible sources.
2. Select any bin by click/tap or arrow keys. The contextual inspector shows precise local and UTC time, input versus monitored quiet versus unavailable coverage, sampling-window counts and the union caveat without changing the page position. On narrow screens it opens as a dismissible bottom panel. **Open sampling tape** reveals simulated polls and compressed runs on demand.
3. Use **Pause/Resume**, **Refresh** and **Export**. **Devices** contains device status and limits, first-use setup in the personal file, pairing with an inert QR code and URL plus code, and advanced recording controls. **Demo controls** keeps simulated input, offline peer, pairing, refresh and reset discoverable outside normal controls.
4. In the personal file, expand **Optional personal research** at the bottom to inspect the hand-set placeholder Model A and Model B lenses and illustrative graph bands. Confirm that cells, counts and exports remain unchanged.

## Interpretation boundaries

Each file generates the same deterministic synthetic activity series locally: 2–29 November 2026 with a simulated now of 29 November 2026 at 23:45 local time (UTC+01:00). Capture, platform permissions, pairing, QR scanning and synchronization are simulated. The preview does not collect device activity, request camera access or contact a network service. Export creates real local SVG, PNG, JSON and CSV files from the synthetic record.

The four observation states stay distinct: input, monitored quiet, unavailable coverage and indirect retrospective proxy. Gaps remain hatched and are never filled or bridged. Occupied bins are not continuous active minutes or observed sleep; coarse overlap in one bin is not proof of simultaneous use.

The finite demo dates and views are display examples only, never a recording retention cap. The design direction keeps all eligible history while recording is enabled; views, ranges, chunks and optional exports never truncate stored history.

Model B is the closer conceptual direction because it avoids assuming a regular 24-hour sleep template, but it is not validated. All research numbers and screening concepts are illustrative placeholders, not computed scores, diagnoses or clinical claims. The participant file is a separate static build with research and screening markup, text, styles and scripts removed, including from exports; this preview split is not a validated blinding or security boundary because readable client-side HTML can be inspected or modified.
