# Digital actogram implementation plan and queue

Status: approved implementation direction under the owner-authorized R1a redesign (personal edition first, participant edition as a build-time exclusion). R1a remains the visual and interaction authority: `design/digital-actogram-redesign-1226/index-r1a.html` and `participant-r1a.html` are read-only references. The existing CLI (`webactogram`) stays unchanged unless a change is explicitly tested against its documented options.

## Value anchor

One person keeps a cross-device digital actogram built only from timestamps on their own personal, sole-user devices. Collection is deliberate opt-in, pauseable/stopable, offline-first and never content surveillance. Views, exports, screenshots and pauses never truncate stored history. Every value in the operator-approved project documents on branch `docs/digital-actogram-principles` applies; recurring pitfalls there are checked with synthetic fixtures and sentinel content only.

## Milestones and first checkpoint

| Milestone | User-visible outcome | Evidence gate |
| --- | --- | --- |
| M1a (this block) | Real retrospective timestamp-only browser acquisition writes immutable local observations; Refresh reads back a persisted actogram in a graphical local app; JSON/CSV export; opt-in onboarding and source pause/resume. | Synthetic Chromium/Edge/Firefox/Safari-format SQLite fixtures with sentinel content; no sentinel in database bytes, API, logs or exports; duplicate refresh is idempotent; year-long history read-back; CLI baseline still passes. |
| M1b | Live polling adapter, sampling tape with monitored quiet vs unavailable vs direct input, OS capability adapters (Windows last-input/idle, Linux compositor-dependent), consent storage and background collection while enabled where the OS permits. | Synthetic clock/input fixtures, pause stops new samples while history remains, interrupted polling yields gaps not zeros. |
| M1c | Multi-device pairing (QR + URL and short code), isolated two-instance sync with offline/overlap dedup, overlap preserved per device while union bin counts once. | Two isolated local stores, duplicate/out-of-order/overlapping batches, reconnect; no real network outside loopback. |
| M1d | Full R1a interaction completion: complete toolbar, per-source lanes, 24/48 h, bin details, sampling tape, date filters, exports SVG/PNG/JSON/CSV, standalone packaging path. | Offline browser checks on installed Chromium; participant build omits inference/screening code at build time and keeps graph/sync/export. |
| M2 later | Uncertain within-person Model B direction research, separate opt-in derivation layer; never validated by default. | Owner-supplied method; observations immutable and distinct. |
| M3 later | Separate research/screening stage; no placeholder claims or scores. | Owner approval and independent validation. |

## Portable contracts and interfaces

### Desktop/mobile acquisition adapter contract

Each platform adapter implements one operation: `read_timestamps(source) -> AcquisitionResult`. It accepts a source descriptor and returns only timestamps in UTC microseconds plus allowlisted provenance. It never returns titles, URLs, application names, window titles, media names, keystrokes or cursor positions; it never copies a rich profile database. Raw source rows are not retained after projection.

Fields accepted at every boundary (allowlist):

- `timestamp_utc_us`: integer microseconds since Unix epoch UTC.
- `observed_offset_minutes`: integer minutes east of UTC observed at source, or `null` when unknown (never fabricated).
- `source_id`: stable logical source label, for example `browser:chromium:chrome`; no user paths or profile paths persisted.
- `evidence_kind`: one of `indirect_history`, `direct_input`, `monitored_quiet`, `unavailable`.
- `cadence_seconds`: integer polling cadence or `null` for irregular historical events.
- `device_id`: pseudonymous `dev_` identifier generated locally per store.

Platform responsibilities and honest limits:

- Desktop browsers: retrospective narrow SQLite projections only (`SELECT` one timestamp column, read-only URI, no copy). Chromium family epoch conversion from WebKit microseconds, Firefox Unix microseconds, Safari WebKit seconds. Access denied, locked, corrupt or absent sources are reported as categorical source status without paths.
- Windows live: timestamp-only last-input cursor via installed OS APIs; no key logging or hooks. Collection only while enabled and process running; limitations shown in UI.
- Linux live: capability depends on display server/compositor; unavailable is surfaced, never manufactured as quiet.
- Android: special Usage Access for indirect app/event history where available; no content or notifications. Report extension sandbox on iOS has no demonstrated raw history export, so no claim of full native coverage.
- iOS/Android pairing: explicit opt-in to ongoing reconciliation; stand-alone local store remains usable without pairing.

### Local store contract

SQLite database in a per-user data directory (override with `WEBACTOGRAM_DATA_DIR` or `--data-dir`), offline, no network. Tables: `meta` (schema version, pseudonymous device id), `sources` (consent enabled/paused, status, error category, cadence/evidence metadata, last acquisition time), `observations` (immutable allowlisted timestamp rows with unique natural key per device/source/evidence/timestamp), `coverage` (source coverage intervals by evidence state), `audit_events` (categorical acquisition summaries only). SQLite triggers reject update/delete of observations. All eligible timestamps are retained with no retention cap or view-driven deletion.

Manual imports accept UTC ISO-8601 timestamp-only JSON/CSV fixtures/files; any extra columns are ignored structurally, and sentinel content tests verify no leak.

### GUI contract

A local-only HTTP server on `127.0.0.1` with an ephemeral port and per-run token serves an R1a-styled single-page app (same palette, typography, layout, lanes, toolbar and dialog structure). No external assets or network requests. Endpoints:

- `GET /api/state` returns device metadata, sources with capability/consent/status, history bounds and counts.
- `POST /api/consent` enables/pauses/stops a source (opt-in required before first acquisition).
- `POST /api/refresh` runs retrospective acquisition for enabled sources, records coverage/status, and returns inserted/duplicate counts.
- `GET /api/view?start=&end=&bin=&offset=` returns binned day rows per source for display only; full history remains stored.
- `GET /api/export?format=json|csv&scope=all` returns allowlisted observations/provenance; default is full history.

## Active queue and budget

P1 budget is 165 active minutes total, checkpoint at first meaningful proof or 24 active minutes. Current block plans: docs/plan commit, store and acquisition adapter with synthetic fixture tests, local GUI vertical slice with real read-back/export, verification and checkpoint report. No production push, merge, release, tag, dependency install, real profile access or physical device operation.

Parked with return trigger: pairing/sync (after store/adapter contract and isolated two-instance test harness), live OS polling (after M1a store/UI verified), full 48 h/tape/R1a parity (next P block), packaging entry points (after GUI vertical slice), participant build exclusion (before any packaging/release claim).
