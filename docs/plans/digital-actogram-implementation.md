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

### Refined mobile capability notes (relayed read-only tooling check, 2026-12-16)

These are interface assumptions to verify again when implementing mobile adapters; they are not shipped capabilities in M1a.

- Android `UsageEvents.Event.USER_INTERACTION` + timestamp is a sparse indirect interaction event; no coverage is implied. `ACTIVITY_RESUMED` is foreground only, not human input. `queryEvents` uses inclusive start and exclusive end; OS retention is only a few days; locked or API R sources need care; `PACKAGE_USAGE_STATS` is granted through Settings. Never query or log package names, class names, event extras or app identities. Android framework-only Java is feasible with installed JDK/SDK tools; offline Gradle caches are uncertain and not a first-slice dependency.
- iOS 26.4+ `DeviceActivityData.activityData(filteredBy:using:)` is a direct route separate from the report extension sandbox; customer installations are limited to EU device location and EU Apple Account with the Family Controls entitlement and `approvedWithDataAccess` (which can displace another app and requires a warning before opt-in). Coarse `totalActivityDuration` segments are screen-on, not input and must not be promoted to input. Check documented `ActivitySegment.firstPickup` as a possible narrow proxy later without accessing app/domain identities. No Xcode/Swift toolchain is available in this environment; iOS implementation must ship native source plus offline contract/simulator test instructions with an explicit build gap.
- In-app-only telemetry is not device-wide. Prefer a shared production UI offline with a versioned adapter contract across desktop and native Android WebView/iOS WKWebView when viable; the local HTTP server and bundled static assets remain the desktop delivery path for M1a. Never infer general OS impossibility from an unavailable method; record concrete restrictions.

### GUI contract

A local-only HTTP server on `127.0.0.1` with an ephemeral port and per-run token serves an R1a-styled single-page app (same palette, typography, layout, lanes, toolbar and dialog structure). No external assets or network requests. Endpoints:

- `GET /api/state` returns device metadata, sources with capability/consent/status, history bounds and counts.
- `POST /api/consent` enables/pauses/stops a source (opt-in required before first acquisition).
- `POST /api/refresh` runs retrospective acquisition for enabled sources, records coverage/status, and returns inserted/duplicate counts.
- `GET /api/view?start=&end=&bin=&offset=` returns binned day rows per source for display only; full history remains stored.
- `GET /api/export?format=json|csv&scope=all` returns allowlisted observations/provenance; default is full history.

## Checkpoint P1a evidence (2026-12-16)

- Baseline before changes: master `8e59c9709e1d7129e24b4509b40d595e1d8e1e9f`, origin HEAD same, existing suite 97 passed.
- Commits on `feat/digital-actogram`: plan `b65973d`; functional vertical slice `26f150e` with chronological SemVer 0.5.2 -> 0.6.0.
- Verified on Python 3.13.12, pytest 9.2.0, pandas 3.1.2: full suite 102 passed (97 existing + 5 new synthetic-fixture tests). New tests generate Chromium/Edge-format, Firefox and Safari-format SQLite under pytest tmp paths with sentinel content markers; no real browser profile, device history or non-loopback network was accessed. `node --check` passed for `app.js`; `webactogram-gui --help` exited 0.
- Evidence covers opt-in/skip, enable/refresh, idempotent duplicate refresh, immutable observation triggers, exact UTC epoch conversion across DST, 400-day history retention through views and pause/resume, source error categories without paths, sentinel absence from SQLite bytes/JSON/CSV, loopback token/Host enforcement and full-history exports.
- Browser visual/interaction check was not completed in this block: the installed Chromium headless command did not exit promptly in this environment; no screenshot or browser-runtime interaction is claimed. API, static asset serving, JS syntax and synthetic data path are verified instead.

## Checkpoint P1b evidence (2026-12-16)

- Commits on `feat/digital-actogram`: P1b functional increment at chronological SemVer 0.6.0 -> 0.7.0 (server-side sole-user attestation, verified/hardened R1a GUI and live timestamp-only sampling engine/tape) and a documentation checkpoint update.
- Automated suite: 107 passed (97 legacy baseline + 6 P1a digital tests + 4 new live sampling tests), including lossless run expansion equality, gap/pause/resume/multi-day/cadence/offset preservation, injected probe exceptions as unavailable rather than quiet, and HTTP live endpoints. Node syntax check passed. No real input probe was invoked by tests: pure capability/recency parser tests and injected probe/clock only.
- Playwright Chromium 1243 real-browser checks on isolated synthetic profiles: 48 browser journey checks at 1440x1000 and 390x844 (onboarding sole-user vs shared refusal, attestation, consent enable/pause/stop/reload/restart, refresh, 24/48 h, bin/date/source filters, keyboard inspection, JSON/CSV downloads, zero external requests/console errors) plus 12 live tape/control checks (four distinct lane/tape states, gaps, cadence save, manual sample, mobile overflow, no errors). Screenshots were captured and inspected by the agent; they are temporary QA artifacts outside the repository, not committed evidence.
- Fixed during P1b: favicon 404 console error; mobile page-level horizontal overflow and compact mobile toolbar/legend so the graph begins above the fold; server-side persisted attestation required for enable via API and surviving restart (schema version 3).
- Live capability limits: Windows GetLastInputInfo recency is implemented and syntactically exercised through injected probes only (not exercised against real host input during development); Linux returns concrete unavailable capability codes; macOS ioreg fallback parses documented HIDIdleTime with pure tests but is unverified on real macOS. Foreground `webactogram-collect` loop exists; no autostart, service installation, background daemon or OS-suspended capture is claimed. Pairing/sync, mobile adapters, participant build split, SVG/PNG exports, research layers and packaging remain open.

## Active queue and budget

P1 budget is 165 active minutes total, checkpoint at first meaningful proof or 24 active minutes. Checkpoint P1a reached the first meaningful proof and is handed back. Remaining budget will be charged by the lead from cumulative P1 usage; no self-renewal. No production push, merge, release, tag, dependency install, real profile access or physical device operation.

Parked with return trigger: pairing/sync (after store/adapter contract and isolated two-instance test harness), live OS polling (after M1a store/UI verified), full 48 h/tape/R1a parity (next P block), packaging entry points (after GUI vertical slice), participant build exclusion (before any packaging/release claim).
