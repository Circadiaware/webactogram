# WebActogram native mobile clients (Android and iOS)

Status: Android source compiles offline to signed debug APKs using the installed JDK 21 and Android SDK build-tools 35.0.0 / platform android-35 (no Gradle, downloads or external dependencies). iOS Swift/WKWebView source is present and statically checked only; no Xcode/Swift toolchain is available on this Windows host, so the iOS target is **uncompiled and unverified at runtime**.

## Architecture choice

Both native apps use one shared offline WebView UI (`mobile/shared/web`) with the R1a visual language (`r1a.css` from the reviewed design plus mobile-specific `mobile.css`) and a small, versioned native bridge (`WebActogramNative`). Android implements the bridge in framework-only Java (`WebView`, `SQLiteOpenHelper`, `UsageStatsManager`, `AppOpsManager`, `org.json`); iOS implements the same contract in Swift (`WKWebView`, `WKScriptMessageHandler`, Foundation JSON store). This avoids Gradle/AndroidX/Compose or Swift package dependencies, avoids requiring Python on the device, keeps all storage and acquisition native, and lets both clients share one graph/inspection/export UI and one build-time personal/participant asset generator. The mobile app is standalone offline: the Android manifest requests no `INTERNET` permission, WebView only serves bundled assets from a synthetic local origin via `shouldInterceptRequest`, and CSP disables connections.

## Android capabilities and honest limits

- Real launchable framework-only Java Activity + WebView loading only bundled local assets.
- Persistent on-device SQLite store (`actogram-mobile.db`) with immutable observation triggers; allowlisted fields only: `device_id`, `source_id`, `evidence_kind`, `timestamp_utc_ms`, `observed_offset_minutes`, `cadence_seconds`, `acquired_utc_ms`.
- First-run sole-user attestation persisted natively (`sole_user_v1`); enable without attestation fails; shared/family device choice refuses enablement; pause/stop never deletes stored timestamps and survives restart.
- Optional Android Usage Access: `PACKAGE_USAGE_STATS` declared; the user must explicitly open device Usage Access settings from the source card. Query uses `UsageStatsManager.queryEvents(0, now)` to ask for all history the OS retains without any 28-day recording cutoff; only `UsageEvents.Event.USER_INTERACTION` timestamps are extracted. `getPackageName()` / class / extras / app identities are never read from events, logged, stored, passed to JavaScript or exported. `USER_INTERACTION` is sparse indirect evidence, never monitored quiet and not guaranteed human input; OS retention is typically only a few days and is exposed as coverage metadata. Refresh appends idempotently with dedupe by source/evidence/timestamp.
- No background service or foreground polling is implemented; acquisition happens only on explicit Refresh while the app is open. No monitored quiet state is produced by this client; gaps are unavailable.
- Graph lanes/day/time, 24/48-hour double plot, date/bin/source controls, bin inspection with observed-offset provenance (unknown for historical UsageEvents), evidence legend, local JSON/CSV full-history observation exports and current-view SVG/PNG graph exports saved through the native bridge to the app documents area.
- Personal and participant builds are separate generated APKs (`WebActogram-personal-debug.apk`, `WebActogram-participant-debug.apk`) with different application IDs and generated asset folders; participant generation physically removes personal-only research/screening text and research CSS and fails the build if forbidden tokens remain. There is no runtime edition switch.
- **Not implemented yet**: Android encrypted LAN pairing/sync transport, QR scanning, background collection, iOS/Android native mobile pairing, and any cloud/sync transport. Android requests no network permission and exposes no observations over any network; mobile LAN sync must port the existing desktop `wa-lan://` authenticated-encryption protocol and receive its own security review before enabling network permission. No insecure fallback exists.
- **Runtime verification (P1f)**: On a fresh isolated Android 14 emulator/AVD created from the preinstalled SDK system image (no downloads, no other project's AVD touched), both debug APKs installed and launched. Real WebView onboarding/shared refusal/sole-user opt-in + `/api/attest`-free native attestation persisted in native SQLite across force-stop/reopen; Usage Access settings button opened the real Android Settings activity; native `UsageEvents` Refresh executed with status ok and coverage note but the emulator produced 0 `USER_INTERACTION` events from synthetic `adb input tap` actions (actual OS event ingestion remains unverified); four synthetic timestamps imported into the isolated app database rendered graph lanes/counts, bin inspection and real native JSON/CSV/SVG/PNG exports written to app documents; participant APK installed/launched and rendered token-free participant UI/setup. A manifest activity-name mismatch was found by runtime launch and fixed (activity now fully qualified), and debug APKs are marked `debuggable=true` with debug-only WebView inspection (`BuildConfig.DEBUG`); release builds must remove debuggable and set DEBUG=false. Emulator was shut down and owned temp AVD remains under the temp QA directory. No physical device, cross-device LAN or real Usage Access history was used.

## Android build (offline, installed tools only)

From the repository root with an installed JDK 21 and Android SDK platform/build-tools available (the build script discovers them from `JAVA_HOME`/`ANDROID_HOME`, `java.home`, or standard per-platform SDK locations; `--jdk` and `--sdk` optionally override):

```powershell
python mobile\tools\build_android.py
```

The script discovers JDK/SDK from environment/standard locations (or `--jdk` / `--sdk`), generates personal/participant assets into `build/mobile/android/<edition>/assets/web`, compiles Java with `javac` (source/target 8), dexes with `d8.bat --release`, links resources/assets with `aapt2 link`, adds `classes.dex`, aligns with `zipalign`, generates an ephemeral debug keystore in `build/` with `keytool` (not committed), signs with `apksigner sign`, and verifies with `apksigner verify --verbose --print-certs`. Outputs go to `build/mobile/android/personal/WebActogram-personal-debug.apk` and `build/mobile/android/participant/WebActogram-participant-debug.apk`, with hashes in `build/mobile/android/build-info.json`.

Inspect with the SDK build-tools directory (`<ANDROID_SDK>/build-tools/35.0.0/`):
```powershell
apksigner.bat verify --verbose --print-certs build\mobile\android\personal\WebActogram-personal-debug.apk
aapt2.exe dump permissions build\mobile\android\personal\WebActogram-personal-debug.apk
aapt2.exe dump badging build\mobile\android\participant\WebActogram-participant-debug.apk
```

Install on an Android 9+ (API 28) device or an isolated emulator: `adb install -r <apk>`, launch **WebActogram**, complete First-use setup, then optionally open **Open Usage Access settings** and grant Usage Access to the app explicitly. No emulator/device runtime test was performed: pre-existing AVDs belong to other work and provisioning was out of scope.

Pure JVM contract tests (no Android framework/device):
```powershell
python mobile\tools\run_android_tests.py
```
The pure-JVM contract suite is also collected under `mobile/tests/test_mobile_contract.py` (`pytest mobile/tests`), separate from the desktop `tests/` suite.

## iOS capabilities and honest limits

Source project spec: `mobile/ios/project.yml` (XcodeGen) defines **two separate targets and shared schemes**, `WebActogramPersonal` and `WebActogramParticipant`, with distinct generated asset folders `WebActogram/PersonalWeb` and `WebActogram/ParticipantWeb`, distinct `Info.plist` / `InfoParticipant.plist`, and per-target pre-build script `mobile/tools/verify_ios_edition.py` that fails the build when assets/plist edition mismatch or when participant assets retain forbidden personal-only tokens. No runtime edition toggle exists; the legacy single-target `.pbxproj` was removed so XcodeGen must generate the project. Source files under `mobile/ios/WebActogram/`: `AppDelegate.swift`, `ViewController.swift`, `NativeBridge.swift`, `ObservationStore.swift`, `Info.plist`, `InfoParticipant.plist`. Build/run on macOS with Xcode 15+ and XcodeGen (unverified here):

1. Generate both edition asset folders from the repository root (python3 stdlib only):
   `python3 mobile/tools/build_mobile_editions.py --out mobile/ios/WebActogram` then move/keep outputs as `PersonalWeb` and `ParticipantWeb`, or run the two `--edition` builds into those folders (for example `python3 mobile/tools/build_mobile_editions.py --edition personal --out mobile/ios/WebActogram/PersonalWeb` and the matching participant command), then generate `xcodeproj` with `xcodegen generate --spec mobile/ios/project.yml`.
2. Select scheme `WebActogramPersonal` or `WebActogramParticipant`, set signing team/bundle identifier, build for simulator/device, run, complete First-use setup, export JSON/CSV/SVG/PNG via app Documents area.

Implemented source behavior: WKWebView loads only the edition-specific bundled local folder (`PersonalWeb` or `ParticipantWeb`) resolved from plist values verified against the edition, and cancels external navigation; no network APIs or Info.plist network/health/family-controls entitlements; the Swift bridge implements the shared contract over local Application Support JSON with atomic writes (`.atomic` + complete file protection) and Documents/WebActogram exports; unreadable/corrupt stores are quarantined as `actogram.unreadable-<timestamp>.json` instead of being overwritten, writes fail closed with `storage_error`/`write_blocked` exposed to the UI and save/attestation/consent/capture errors propagate rather than being swallowed; sole-user attestation persisted; explicit source opt-in and pause/stop preserving history; only user-triggered **foreground in-app timestamps** with observed UTC offset stored as `direct_input` (explicitly labeled foreground-only, not device-wide capture). No HealthKit, Family Controls, DeviceActivityData, report-extension history, background collection or LAN sync is implemented or claimed; device-wide iOS history is unavailable in this client. Static checks only; no Swift compiler or iOS simulator was available to compile or run this source.

## Shared capability table

| Capability | Android | iOS |
| --- | --- | --- |
| Offline R1a graph + bin inspection + evidence states | Implemented, compiled in APK; UI source tested with synthetic bridge only | Source implemented, uncompiled |
| Native persistent timestamp-only store | SQLite (compiled) | JSON file durable store in Application Support (uncompiled) |
| Sole-user attestation + consent paused/stop preserving history | Implemented (compiled) | Implemented in source (uncompiled) |
| Device-wide OS history | Optional Usage Access `USER_INTERACTION` sparse indirect, foreground Refresh only | Not available/implemented; no claim |
| Explicit foreground in-app timestamp | Not exposed | Implemented in source; user tap only |
| Background collection / monitored quiet | Not implemented; labeled unavailable | Not implemented; labeled unavailable |
| Local JSON/CSV/SVG/PNG exports | Implemented (compiled; bridge save) | Implemented in source (Documents) |
| Personal/participant build-time artifacts | Separate signed debug APKs generated | Separate generated `Web` asset builds; source edition Info.plist |
| Encrypted `wa-lan://` pairing/sync | Not implemented; no network permission, no insecure fallback | Not implemented; no network code |
| Real device/emulator runtime verification | Not performed | Not possible on Windows host |

## Missing verification and next steps

- Android: install/run signed debug APK on a fresh isolated Android 9+ emulator/device; exercise WebView asset loading, setup/attestation/consent restart persistence, `openUsageAccessSettings` intent, synthetic/isolated Usage Access grant and `queryEvents` projection, Refresh dedupe/coverage display, exports file creation, process death/restart. Do not run against personal usage data.
- Android native test automation for `AndroidStore`/`NativeBridge`/`UsageAccessReader` (instrumentation or JVM stubs) is not included; pure `ObservationContract` has 17 JVM checks.
- Release signing requires an operator-approved release keystore (debug keystore is build-local only; APK is debug-signed, console-labeled debug, not a release artifact).
- Mobile LAN sync: port the desktop `wa-lan://` X25519 + HMAC handshake + ChaCha20/HMAC frames and QR/short-code pairing into Java and Swift behind explicit per-session user action; add network-only-when-enabled threat review before adding any network permission. Until then mobile stays strictly standalone offline.
- iOS: compile in Xcode, fix any Swift/Xcode project issues, add simulator tests, verify WKWebView local file loading and message bridge, verify Info.plist/Files export behaviour. No signing profile or device build verified.
