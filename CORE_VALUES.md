# WebActogram core values

WebActogram exists to let one person keep and understand a cross-device digital actogram built from timestamp-only evidence on their own devices, without turning that evidence into content surveillance, a forced sleep pattern or a clinical verdict. These values guide product, interface, architecture, analysis, study and verification choices over time. Examples illustrate intent; they are not an exhaustive checklist and do not claim that the current software already implements every behavior.

## 1. Serve one person using their own devices

**Intent:** Protect the person's ownership and control of their data, and keep the product honest about what a personal actogram can represent. Pooling activity from a shared or family device cannot be attributed to one person here, so such attribution would fabricate meaning and violate privacy.

**In practice:**
- Scope data and accounts to one person's personal, sole-user devices only. Do not merge shared or family device histories into that person's actogram or claim to attribute them. State this limit plainly in onboarding and user documentation as a product principle, not as a footnote.
- Require deliberate opt-in for each authorized source and device, let the person pause or stop collection at any time, and keep the default local-first: data stays on their devices unless they explicitly pair, sync or export. Make the stored actogram useful offline and accessible across platforms.
- A pause stops new collection without deleting existing history; collection resumes only when the person enables it again. When a device is shared or ownership is uncertain, exclude or decline attribution rather than guessing.

**How to check:** In a synthetic shared-device review, verify that the product refuses or clearly excludes shared and family attribution and that onboarding and user documentation state that limit. Pause a synthetic source and confirm that no new samples arrive while earlier history remains intact; reopen offline and verify that the stored graph remains usable.

## 2. Make cross-device continuity exact and transparent

**Intent:** One person should be able to use their own actogram across devices without restart rituals, duplicate counts, lost provenance or false claims that events happened simultaneously.

**In practice:**
- Keep onboarding concise and offer pairing by QR code or by URL plus code when both are present. A device refresh must pick up new data without restarting the app.
- Reconcile each observation exactly once across retries, offline periods and overlap. Preserve source and overlapping coverage in the stored record while avoiding double counting in views and totals. Two samples in one bin do not prove that the underlying events occurred simultaneously.
- When sync cannot confirm what happened, keep the discrepancy visible and recoverable instead of guessing. A sync batch, conflict or pairing flow must not truncate local history or block offline use.

**How to check:** Replay duplicate and overlapping synthetic sync batches; verify that each observation is counted once, that each source and coverage overlap remains inspectable, and that new samples appear after refresh without restart. Exercise pairing both with a QR code and with a URL plus code when both are present, and confirm that two samples in one bin are not labeled simultaneous without evidence.

## 3. Treat timestamps as the only evidence and exclude content everywhere

**Intent:** Timestamp-only evidence can support a useful actogram while limiting surveillance. A single leaked title, URL, key value, cursor position or application identity breaks that promise.

**In practice:**
- Capture only timestamps with minimal provenance: a pseudonymous device identifier, UTC timestamp, observed offset, cadence, observed or unknown status, and whether the evidence is direct or indirect. Do not collect page or media content, titles, URLs, search terms, key values, cursor positions or application identities.
- Exclude content at every boundary, including ingestion, storage, diagnostics and debug output, sync payloads and exports. Use field allowlists rather than attempting to scrub content after collection.
- Do not access or inspect real personal browser histories, device stores or exports during development, testing or review. Use synthetic fixtures with sentinel content markers so that leaks are detectable.

**How to check:** Feed synthetic records containing distinctive sentinel values in titles, URLs, keys, cursor positions, application names and page or media content; inspect stored records, debug output, sync payloads and exports and confirm that no sentinel value appears. Review test and review commands to confirm that they use only synthetic fixtures.

## 4. Keep all eligible history and never let views or pauses truncate it

**Intent:** Patterns across months and years are lost when acquisition or storage is capped to fit a view, batch or default window. The person's history must remain available for future questions.

**In practice:**
- Retrieve all eligible history that each authorized source can supply, back to its earliest available observation, and continue live collection while the person keeps it enabled and the capabilities exist. Impose no day cap, hard-coded start cutoff, rolling retention cutoff or deletion on pause.
- Treat on-screen views, processing chunks, optional range exports and sync batches as presentation or transport over the full store. None may truncate stored history or stop further acquisition. Keep full history accessible and exportable.
- Be honest about limits: never imply that every platform supplies all history or that background monitoring is uninterrupted. Show source, permission, coverage gaps and capability limits so missing data is not mistaken for absence of activity.

**How to check:** Seed a synthetic history spanning a year or more; view it through both 7-day and 28-day views, add new samples, pause and re-enable collection, process it in chunks, sync it in batches and run a narrow range export. Confirm that earlier events remain intact, retrievable and present in the full export, and that no imposed cap or cutoff exists. Separately exercise a source with limited retention or permission and confirm that the stated limits match what the source supplied.

## 5. Record what was observed and preserve every gap

**Intent:** An actogram is evidence about sampled input, not a complete transcript of attention, wakefulness or sleep. If gaps are filled or unlike states are merged, every later inference inherits a fiction.

**In practice:**
- Treat input presence at sampling resolution as a real-interaction proxy, not continuous use or proof of human attention. Keep unattended devices or agents, passive reading and automation in view as limits of that proxy; do not present sampled presence as proof of active human engagement.
- Never make monitored quiet, unobserved time, sparse retrospective proxy and observed input interchangeable. Record which state applies together with its provenance and cadence.
- Losslessly compress only consecutive equal measured samples where the samples are truly equal. Never fill or interpolate across gaps. Changing chart scale or adopting a future cadence must not rewrite earlier observations or make them look denser, more regular or more continuous than recorded.

**How to check:** With a synthetic fixture containing each observation state, a gap, an isolated sample and a long equal run, decode after lossless compression and verify exact equality with the original samples. Confirm that gaps remain gaps in views and exports, and confirm that changing chart scale or appending a new cadence leaves earlier observations unchanged and retrievable.

## 6. Keep observations immutable and keep sleep inference uncertain and separate

**Intent:** An observation should not change because an analysis, display scale or experimental model changed. Estimating latent sleep timing and duration from sparse input is uncertain, fragmentation is weakly observable, and confident-looking output must not hide those limits.

**In practice:**
- Store observations immutably; analysis and visual transforms are derived views that never overwrite, back-propagate into or re-bin the raw record.
- Keep inference of latent, uncertain sleep timing and duration in a distinct experimental step from observed input. State uncertainty explicitly and acknowledge that fragmentation is weakly observable from timestamp-only input; do not present inferred sleep as an observed fact.
- Present no score or medical diagnosis as fact. Screening questions belong only to later stages. Validate any candidate method separately against independent records and clinician assessments. Neither the planned approach nor any placeholder is a validated algorithm, and documentation must not imply otherwise.

**How to check:** Run a synthetic dataset with sparse and ambiguous observations through a derived analysis. Verify that raw observations are unchanged, that timing and duration are labeled uncertain, and that the result does not claim to observe fragmentation directly. Review interface, exports and documentation for unqualified scores, diagnoses or validation claims, and for screening questions appearing outside the later stage.

## 7. Let each individual pattern define its own shape

**Intent:** A person's sleep-wake pattern may be regular or shifted, drifting, split, irregular or unclear from the available data. Forcing a regular-ish baseline would erase exactly the differences the actogram should reveal.

**In practice:**
- Follow the Model B direction: allow individual patterns and strongly reject a regular-ish baseline. Learn regularity only if it is present from within-person data; do not begin from an assumption of regular 24-hour sleep.
- Do not prescribe regular 24-hour sleep, population norms, fixed delays, required drift or irregularity, or a single nightly bout. Consistent but shifted schedules, drifting patterns, split or multiple episodes, and irregular or underdetermined alternatives must each remain possible and must not be forced into one shape.
- Avoid categorical clinical claims, including the claim that all sleep disorders are irregular by definition. Keep the presentation descriptive and uncertain where evidence is limited.

**How to check:** Compare synthetic within-person histories for a consistent shifted schedule, a drifting pattern, split or multiple episodes, an irregular pattern and an underdetermined sparse record. Verify that each case can remain distinct rather than being collapsed into one shape, and that the design does not bake in one nightly bout, a regular 24-hour prior, a population norm, fixed delays or a requirement for drift or irregularity. Review language and outputs for categorical clinical claims.

## 8. Protect study blinding by construction

**Intent:** A participant in a blinded study must not learn interpreted or screening-based answers from the tool they use to record data. Blinding that depends on a runtime switch or hidden route is brittle and can be defeated by inspection, updates or side channels.

**In practice:**
- In participant builds, omit interpretation and screening at build time. Do not implement them behind a runtime toggle, disabled configuration, hidden code, dormant route, notification or export field that could reveal answers.
- Preserve the graph, sync and participant-controlled local access to the graph in every edition, together with a machine-readable observation export carrying cadence, coverage and provenance. Do not strip these capabilities to enforce blinding.
- Never share data automatically. Any sync or export happens only through the participant's deliberate action.

**How to check:** Inspect a participant build and its manifest, routes, notification paths and export schema for any interpretation or screening payload, flag, dormant module or hidden answer channel, not merely a disabled switch. Confirm that the same build still exposes the graph, sync, participant-controlled local data and machine-readable observation export with cadence, coverage and provenance, and confirm that no automatic sharing occurs.

## Applying these values

Treat these values as requirements across the whole workflow: problem framing, design, implementation, review, verification and documentation. Evaluate a change by its effect on the complete user journey, not only the local code path. Concrete recurring failure modes and their checks live in [COMMON_PITFALLS.md](COMMON_PITFALLS.md); apply relevant entries before changing an affected workflow.

Non-negotiable boundaries are: no content collection or leakage, no attribution from shared or family devices to one person, deliberate opt-in with pause and stop, no truncation or deletion of eligible history, no rewrite of observations, no clinical diagnosis presented as fact, and no interpretation or screening in participant builds. Convenience, visual polish, compression, sync speed, wider deployment or a more confident-looking result never justify crossing them.

When values conflict, prefer the option that keeps the evidence honest, the person's control intact and the full history available. Make uncertainty and provenance visible rather than simplifying them away. If a consequential trade-off remains unresolved, or a proposal would change one of these boundaries, surface the concrete options, consequences and affected journeys to the project owner rather than deciding silently. These files record enduring intent, not released status; use project records for what is currently implemented.
