# Common pitfalls

This file records concrete, recurring ways WebActogram work can violate its core values. All entries below are anticipated design pitfalls derived from the owner-approved direction as of 2026-12-16; none is presented as an observed incident in released software. Apply the pertinent value in [CORE_VALUES.md](CORE_VALUES.md), prevent the failure at the affected boundary, and verify with synthetic fixtures only. Do not inspect real personal data during checks.

## 1. Shared-device attribution (anticipated)

**Status.** Anticipated from the sole-user scope; not observed in released software.
**Failure and mechanism.** Onboarding, user documentation or data merging implies that activity from a shared or family device belongs to one person, or pools such devices into a personal actogram. Careful wording is lost when the product still acts as if profiles on a shared device identify an individual.
**Remedy.** Restrict inputs to one person's personal sole-user devices and state in onboarding and user documentation that attribution from shared or family devices is not possible here. Exclude or refuse non-attributable shared-device data rather than guessing, and preserve deliberate opt-in, pause and stop.
**Observable test.** With a synthetic shared-device fixture, verify that the workflow does not attribute its events to the person, and check that onboarding and user documentation explicitly state the sole-user limit. Pause collection and verify that new samples stop while earlier history remains intact.
**Pertinent value.** [Serve one person using their own devices](CORE_VALUES.md#1-serve-one-person-using-their-own-devices)

## 2. Content escaping through debug, sync or export (anticipated)

**Status.** Anticipated from the timestamp-only boundary; not observed in released software.
**Failure and mechanism.** Titles, URLs, search terms, key values, cursor positions, application identities or page and media content enter a stored record, diagnostic log, sync payload or export. A boundary that serializes raw source rows or attaches debug context later leaks content even if the main view shows only timestamps.
**Remedy.** Allowlist timestamps and the minimal provenance fields at every boundary, including ingestion, storage, diagnostics and debug output, sync and export. Exclude content structurally rather than filtering it after the fact, and use only synthetic fixtures.
**Observable test.** Feed synthetic records with distinctive sentinel values in every excluded content field; inspect stored records, debug output, sync payloads and exports and confirm that no sentinel appears. Review test commands and artifacts to confirm that no real personal data was opened.
**Pertinent value.** [Treat timestamps as the only evidence and exclude content everywhere](CORE_VALUES.md#3-treat-timestamps-as-the-only-evidence-and-exclude-content-everywhere)

## 3. Capping, rolling off or deleting history (anticipated)

**Status.** Anticipated from the full-history requirement; not observed in released software.
**Failure and mechanism.** An imposed day cap, hard-coded start date, rolling retention cutoff or deletion on pause drops older samples. An on-screen view, processing chunk, optional range export or sync batch becomes the storage limit as a side effect of streaming or reshaping data.
**Remedy.** Retrieve all eligible history that each authorized source can supply back to its earliest available observation, and continue live collection while enabled and capable. Treat on-screen views, chunks, range exports and sync batches as presentation or transport over the full store; never let them truncate storage or further acquisition. Pause stops new collection without deleting existing history.
**Observable test.** Seed synthetic history spanning a year or more; inspect it through 7-day and 28-day views, add new samples, pause and re-enable collection, process in chunks, sync in batches and run a narrow range export. Confirm that earlier events remain intact, retrievable and present in the full export, and that no hard-coded start cutoff, day cap or rolling deletion exists.
**Pertinent value.** [Keep all eligible history and never let views or pauses truncate it](CORE_VALUES.md#4-keep-all-eligible-history-and-never-let-views-or-pauses-truncate-it)

## 4. Overstating source completeness or background capture (anticipated)

**Status.** Anticipated from platform and permission limits; not observed in released software.
**Failure and mechanism.** Wording or interface states imply that every platform supplies all history or that background monitoring is uninterrupted. A source with limited retention, permission scope or availability is displayed as if its missing periods were monitored quiet.
**Remedy.** Describe coverage as all eligible history that each authorized source can supply back to its earliest available observation, with permission and capability limits shown honestly. Continue collection only while enabled and while capabilities exist, and display source, permission and coverage gaps so missing data is not mistaken for inactivity.
**Observable test.** Exercise a synthetic source with limited retention or permission and verify that the shown source, permission and coverage limits match what it supplied and that unsupplied periods are not labeled monitored quiet. Review onboarding, interface and user documentation for universal-history or uninterrupted-background claims.
**Pertinent value.** [Keep all eligible history and never let views or pauses truncate it](CORE_VALUES.md#4-keep-all-eligible-history-and-never-let-views-or-pauses-truncate-it)

## 5. Conflating observation states and sampled presence (anticipated)

**Status.** Anticipated from measurement semantics; not observed in released software.
**Failure and mechanism.** Monitored quiet, unobserved time, sparse retrospective proxy and observed input are rendered or exported interchangeably. Input presence at sampling resolution is described as continuous use or attention, unattended devices or agents, passive reading and automation are treated as real interaction, or two sources in one bin are called simultaneous.
**Remedy.** Keep the four observation states distinct with their provenance and cadence. Label sampled input as a real-interaction proxy with explicit blind spots, never as continuous use or proof of attention, and preserve source and overlap without claiming simultaneity from a shared bin.
**Observable test.** Use synthetic fixtures containing each observation state, a sparse retrospective proxy, an unattended or passive-reading or automation case and two sources in one bin. Verify that each state remains distinguishable in views and exports, that no fixture is described as continuous use or simultaneous without evidence, and that source and overlap survive reconciliation.
**Pertinent values.** [Record what was observed and preserve every gap](CORE_VALUES.md#5-record-what-was-observed-and-preserve-every-gap) and [Make cross-device continuity exact and transparent](CORE_VALUES.md#2-make-cross-device-continuity-exact-and-transparent)

## 6. Filling, interpolating or lossy compression (anticipated)

**Status.** Anticipated from gap and storage rules; not observed in released software.
**Failure and mechanism.** Visual smoothing, carry-forward or interpolation fills unknown gaps. Compression touches non-consecutive or unequal samples, drops timestamps, cadence, state or provenance, or decodes to different evidence, turning unknown periods into apparent activity or quiet.
**Remedy.** Losslessly compress only consecutive equal measured samples and preserve everything needed for exact reconstruction. Never fill or interpolate across gaps; keep gaps explicit in stored data, views and exports.
**Observable test.** With a synthetic fixture containing known gaps, an isolated sample and a long equal run, round-trip through compression and verify exact equality with the original samples. Confirm that views and exports leave gaps unfilled and that no synthetic sample exists where none was measured.
**Pertinent value.** [Record what was observed and preserve every gap](CORE_VALUES.md#5-record-what-was-observed-and-preserve-every-gap)

## 7. Rewriting old data after cadence or scale changes (anticipated)

**Status.** Anticipated from immutable-observation rules; not observed in released software.
**Failure and mechanism.** Changing chart scale or view re-bins or resamples earlier observations, or adopting a future cadence rewrites prior records or applies the new cadence retroactively. Derived presentation state is stored back into the raw record.
**Remedy.** Keep raw observations immutable with their original cadence and provenance. Apply chart scale and view transforms only to derived presentation, and append future cadence changes for new samples rather than rewriting earlier data.
**Observable test.** Snapshot earlier stored records, change chart scale and switch between 7-day and 28-day views, then append samples under a new cadence. Verify that earlier records and exports are unchanged and retrievable, and that the new cadence applies only from its activation forward.
**Pertinent values.** [Record what was observed and preserve every gap](CORE_VALUES.md#5-record-what-was-observed-and-preserve-every-gap) and [Keep observations immutable and keep sleep inference uncertain and separate](CORE_VALUES.md#6-keep-observations-immutable-and-keep-sleep-inference-uncertain-and-separate)

## 8. Assuming a regular-ish sleep shape (anticipated)

**Status.** Anticipated from the Model B direction; not observed in released software.
**Failure and mechanism.** An approach or placeholder assumes a regular-ish or regular 24-hour baseline, a population norm, a fixed delay, required drift or irregularity, or one nightly bout. It then collapses consistent shifted schedules, drifting patterns, split or multiple episodes, irregular patterns or underdetermined records into a single shape, or learns regularity from anything other than the person's own data.
**Remedy.** Follow Model B: allow individual patterns and strongly reject a regular-ish baseline. Learn regularity only if it is present from within-person data, and keep shifted, drifting, split or multiple, irregular and underdetermined alternatives representable without prejudice.
**Observable test.** Compare synthetic within-person histories for a consistent shifted schedule, a drifting pattern, split or multiple episodes, an irregular pattern and an underdetermined sparse record. Verify that none is forced into a single shape, that no regular 24-hour prior, population norm, fixed delay, single nightly bout or required drift or irregularity is baked in, and that underdetermined cases can remain unresolved.
**Pertinent value.** [Let each individual pattern define its own shape](CORE_VALUES.md#7-let-each-individual-pattern-define-its-own-shape)

## 9. Presenting uncertain inference as diagnosis or validated fact (anticipated)

**Status.** Anticipated from uncertainty and validation boundaries; not observed in released software.
**Failure and mechanism.** An inferred sleep timing or duration is presented as an observed fact, fragmentation is treated as strongly observable, or output is framed as a score, medical diagnosis or categorical clinical claim such as saying all sleep disorders are irregular by definition. Screening questions appear early, or an approach or placeholder is described as validated without independent records and clinician assessments.
**Remedy.** Keep inference in a distinct experimental step with explicit uncertainty, recognizing that sleep timing and duration are latent and uncertain and fragmentation is weakly observable. Present no score or medical diagnosis as fact and no categorical clinical claim. Keep screening questions for later stages and validate separately against independent records and clinician assessments; treat neither the approach nor a placeholder as validated.
**Observable test.** Run a synthetic sparse or ambiguous record through derived analysis and verify that raw observations are unchanged, uncertainty is explicit and no diagnosis or score is asserted. Review interface, exports and documentation for categorical clinical claims, premature screening questions or validation claims that lack independent records and clinician assessments.
**Pertinent values.** [Keep observations immutable and keep sleep inference uncertain and separate](CORE_VALUES.md#6-keep-observations-immutable-and-keep-sleep-inference-uncertain-and-separate) and [Let each individual pattern define its own shape](CORE_VALUES.md#7-let-each-individual-pattern-define-its-own-shape)

## 10. Interpretation leaking into participant builds (anticipated)

**Status.** Anticipated from the study-blinding requirement; not observed in released software.
**Failure and mechanism.** A participant edition contains interpretation or screening behind a runtime toggle, hidden code, dormant route, notification or export field that gives answers. Alternatively, blinding work strips away the graph, sync or export that participants need.
**Remedy.** Omit interpretation and screening at build time in participant builds, not behind a runtime flag. Preserve the graph, sync, participant-controlled local graph access and a machine-readable observation export with cadence, coverage and provenance in every edition, and never enable automatic sharing.
**Observable test.** Inspect the participant build, manifest, routes, notification paths and export schema for interpretation or screening modules, payloads, dormant code or hidden answer channels, not merely a disabled switch. Confirm that the same build retains the graph, sync, participant-controlled local data and full provenance-bearing observation export, and that no sharing starts without deliberate participant action.
**Pertinent value.** [Protect study blinding by construction](CORE_VALUES.md#8-protect-study-blinding-by-construction)

## 11. Sync duplicates, lost provenance or restart-only refresh (anticipated)

**Status.** Anticipated from cross-device sync rules; not observed in released software.
**Failure and mechanism.** Retried, overlapping or out-of-order sync batches create double counts, or deduplication erases source and overlap. Pairing is missing a QR code or URL plus code when both are present, or new data appears only after an app restart.
**Remedy.** Reconcile each observation exactly once across retries and overlap while preserving source and overlapping coverage. Provide concise pairing by QR code or URL plus code when both are present, refresh data without restart, and keep sync batches from truncating history.
**Observable test.** Replay duplicate, overlapping and out-of-order synthetic batches and verify one count per observation with source and overlap still inspectable. Append a new sample and confirm refresh picks it up without restart; exercise both pairing paths when present; verify that same-bin events are not labeled simultaneous without evidence.
**Pertinent values.** [Make cross-device continuity exact and transparent](CORE_VALUES.md#2-make-cross-device-continuity-exact-and-transparent) and [Keep all eligible history and never let views or pauses truncate it](CORE_VALUES.md#4-keep-all-eligible-history-and-never-let-views-or-pauses-truncate-it)

## 12. Using real personal data for development or checks (anticipated)

**Status.** Anticipated from the no-real-data rule; not observed in released software.
**Failure and mechanism.** A contributor or agent opens a real browser history, personal device store, account export or real profile while implementing or verifying. Content or personal activity then enters logs, fixtures, screenshots or commits, and the privacy boundary cannot be verified.
**Remedy.** Do not access real personal data during development, testing or review. Build all examples, fixtures and verification flows from synthetic data with clearly synthetic values and sentinel content markers.
**Observable test.** Review commands, configuration, fixture inputs and artifacts to confirm that only synthetic data is used, and inspect logs, screenshots and commit diffs for personal data or machine-specific paths. Exercise the content-leak test with sentinels rather than a live profile.
**Pertinent value.** [Treat timestamps as the only evidence and exclude content everywhere](CORE_VALUES.md#3-treat-timestamps-as-the-only-evidence-and-exclude-content-everywhere)

## 13. Treating principles as a feature checklist or skipping non-code work (anticipated)

**Status.** Anticipated from the role of these documents; not observed in released software.
**Failure and mechanism.** A contributor reads the values as proof that features are already shipped, turns illustrative examples into an exhaustive feature inventory, or ignores the documents during planning, documentation, review or a small change because no code is being edited. Unresolved trade-offs are then settled silently by default.
**Remedy.** Apply both documents across the whole workflow as enduring intent, not a status report. Use project records for current capabilities, keep examples illustrative, and surface consequential unresolved trade-offs to the project owner instead of silently choosing.
**Observable test.** Review the plan, change description or review notes for explicit use of the pertinent values and pitfalls across planning, implementation, review and verification. Compare any claim about current capabilities with project records rather than with the examples in these documents, and verify that consequential unresolved trade-offs are recorded for the owner.
**Pertinent value.** [Applying these values](CORE_VALUES.md#applying-these-values)
