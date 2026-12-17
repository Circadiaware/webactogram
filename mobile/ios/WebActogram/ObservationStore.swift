import Foundation

/// Native on-device timestamp-only store for the iOS WKWebView client.
/// Writes one allowlisted JSON file atomically in Application Support; no content or app identities are persisted.
final class ObservationStore {
    struct Source: Codable {
        var sourceId: String
        var label: String
        var family: String
        var evidenceKind: String
        var capabilityNote: String
        var consent: String
        var status: String
        var errorCode: String?
        var lastQueriedMs: Int64?
        var lastInserted: Int
        var lastDuplicates: Int
        var coverageStartMs: Int64?
        var coverageEndMs: Int64?
    }
    struct Observation: Codable {
        var deviceId: String
        var sourceId: String
        var evidenceKind: String
        var timestampUtcMs: Int64
        var timestampUtcUs: Int64? = nil
        var effectiveTimestampUtcUs: Int64 { timestampUtcUs ?? timestampUtcMs * 1000 }
        var observedOffsetMinutes: Int?
        var cadenceSeconds: Int?
        var acquiredUtcMs: Int64
    }
    struct StoreData: Codable {
        var deviceId: String
        var attestationVersion: String?
        var attestedAtUtcMs: Int64?
        var sources: [Source]
        var observations: [Observation]
        var pairs: [PairRecord]? = nil
        var invites: [InviteRecord]? = nil
        var seenRequests: [SeenRequestRecord]? = nil
        var liveRuns: [LiveRunRecord]? = nil
    }

    static let androidUsageSource = "android:usage:user_interaction"
    static let inAppSource = "ios:in_app:foreground"
    static let attestationVersion = "sole_user_v1"
    private let fileURL: URL
    private let exportDir: URL
    var data: StoreData
    let accessLock = NSRecursiveLock()
    func withAccessLock<T>(_ body: () throws -> T) rethrows -> T { accessLock.lock(); defer { accessLock.unlock() }; return try body() }
    private(set) var storageError: String?

    init() {
        let fm = FileManager.default
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        let dir = base.appendingPathComponent("WebActogram", isDirectory: true)
        try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
        self.fileURL = dir.appendingPathComponent("actogram.json")
        let docs = fm.urls(for: .documentDirectory, in: .userDomainMask).first!
        self.exportDir = docs.appendingPathComponent("WebActogram", isDirectory: true)
        let device = "dev_" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(16)
        let empty = StoreData(deviceId: String(device), attestationVersion: nil, attestedAtUtcMs: nil, sources: [], observations: [])
        if fm.fileExists(atPath: fileURL.path) {
            do {
                let raw = try Data(contentsOf: fileURL)
                self.data = try JSONDecoder().decode(StoreData.self, from: raw)
            } catch {
                // Fail closed: quarantine the unreadable store without overwriting it and block writes until explicit recovery.
                let quarantine = dir.appendingPathComponent("actogram.unreadable-\(Int(Date().timeIntervalSince1970)).json")
                do {
                    if fm.fileExists(atPath: quarantine.path) { try fm.removeItem(at: quarantine) }
                    try fm.moveItem(at: fileURL, to: quarantine)
                    self.data = empty
                    self.storageError = "Stored data could not be read; original was preserved as \(quarantine.lastPathComponent). Restore or remove it explicitly before new collection; writes are blocked."
                } catch {
                    self.data = empty
                    self.storageError = "Stored data could not be read and quarantine failed (\(error.localizedDescription)); writes are blocked to avoid overwriting data."
                }
                return
            }
        } else {
            self.data = empty
        }
        seedSource()
        do { try save() } catch {
            self.storageError = "Initial local store could not be saved: \(error.localizedDescription)"
        }
    }

    private func seedSource() {
        if data.sources.contains(where: { $0.sourceId == Self.inAppSource }) { return }
        data.sources.append(Source(
            sourceId: Self.inAppSource,
            label: "In-app tap timestamp (foreground only)",
            family: "ios_foreground_tap",
            evidenceKind: "direct_input",
            capabilityNote: "Explicit user tap in this app only; foreground-only, not device-wide input coverage. No HealthKit, Family Controls, DeviceActivityData or background monitoring is claimed or implemented; gaps are unavailable, never quiet.",
            consent: "off",
            status: "not_collected",
            errorCode: nil,
            lastQueriedMs: nil,
            lastInserted: 0,
            lastDuplicates: 0,
            coverageStartMs: nil,
            coverageEndMs: nil
        ))
    }

    func save() throws {
        accessLock.lock(); defer { accessLock.unlock() }
        if let storageError = storageError {
            throw NSError(domain: "WebActogram", code: 10, userInfo: [NSLocalizedDescriptionKey: storageError])
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let raw = try encoder.encode(data)
        try raw.write(to: fileURL, options: [.atomic, .completeFileProtection])
    }

    private func isoUtc(_ ms: Int64) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: Date(timeIntervalSince1970: Double(ms) / 1000.0))
    }

    private func orNull<T>(_ value: T?) -> Any {
        if let present = value { return present }
        return NSNull()
    }

    private func jsonString(_ object: Any) -> String {
        if JSONSerialization.isValidJSONObject(object),
           let raw = try? JSONSerialization.data(withJSONObject: object, options: []),
           let text = String(data: raw, encoding: .utf8) {
            return text
        }
        return "{}"
    }

    private func isValidTimestamp(_ ms: Int64, nowMs: Int64) -> Bool {
        return ms > 0 && ms <= nowMs + 86_400_000
    }

    func attestSoleUser() throws {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        data.attestationVersion = Self.attestationVersion
        data.attestedAtUtcMs = Int64(Date().timeIntervalSince1970 * 1000.0)
        do { try save() } catch { data = previous; throw error }
    }

    func setConsent(sourceId: String, action: String) throws {
        accessLock.lock(); defer { accessLock.unlock() }
        let mapped: String
        switch action {
        case "enable", "enabled": mapped = "enabled"
        case "pause", "paused": mapped = "paused"
        case "stop", "off": mapped = "off"
        default: throw NSError(domain: "WebActogram", code: 1, userInfo: [NSLocalizedDescriptionKey: "unsupported consent action"])
        }
        guard let index = data.sources.firstIndex(where: { $0.sourceId == sourceId }) else {
            throw NSError(domain: "WebActogram", code: 2, userInfo: [NSLocalizedDescriptionKey: "unknown source"])
        }
        if data.sources[index].consent == "synced" { throw NSError(domain: "WebActogram", code: 4, userInfo: [NSLocalizedDescriptionKey: "synced source is read-only"]) }
        if mapped == "enabled" && data.attestationVersion != Self.attestationVersion {
            throw NSError(domain: "WebActogram", code: 3, userInfo: [NSLocalizedDescriptionKey: "sole-user attestation required before enabling a source"])
        }
        let previous = data
        data.sources[index].consent = mapped
        do { try save() } catch { data = previous; throw error }
    }

    func recordInAppTimestamp() throws -> [String: Any] {
        accessLock.lock(); defer { accessLock.unlock() }
        guard let index = data.sources.firstIndex(where: { $0.sourceId == Self.inAppSource }) else {
            return ["status": "source_unavailable"]
        }
        guard data.attestationVersion == Self.attestationVersion else { return ["status": "attestation_required"] }
        guard data.sources[index].consent == "enabled" else { return ["status": "consent_required"] }
        let now = Int64(Date().timeIntervalSince1970 * 1000.0)
        if data.observations.contains(where: { $0.sourceId == Self.inAppSource && $0.timestampUtcMs == now }) {
            data.sources[index].lastDuplicates += 1
            do { try save() } catch { data.sources[index].lastDuplicates -= 1; throw error }
            return ["status": "duplicate"]
        }
        let offset = TimeZone.current.secondsFromGMT() / 60
        let previous = data
        data.observations.append(Observation(
            deviceId: data.deviceId,
            sourceId: Self.inAppSource,
            evidenceKind: "direct_input",
            timestampUtcMs: now,
            observedOffsetMinutes: offset,
            cadenceSeconds: nil,
            acquiredUtcMs: now
        ))
        data.sources[index].status = "ok"
        data.sources[index].errorCode = nil
        data.sources[index].lastQueriedMs = now
        data.sources[index].lastInserted += 1
        data.sources[index].coverageStartMs = now
        data.sources[index].coverageEndMs = now
        do { try save() } catch { data = previous; throw error }
        return ["status": "ok", "inserted": 1, "duplicates": 0, "invalid": 0]
    }

    func refreshSource(_ sourceId: String) -> [String: Any] {
        accessLock.lock(); defer { accessLock.unlock() }
        guard sourceId == Self.inAppSource else { return ["status": "unsupported"] }
        guard let index = data.sources.firstIndex(where: { $0.sourceId == sourceId }) else { return ["status": "source_unavailable"] }
        if data.sources[index].consent != "enabled" { return ["status": "consent_required"] }
        return [
            "status": "ok", "inserted": 0, "duplicates": 0, "invalid": 0,
            "coverage_note": "Foreground-only iOS client: no device-wide history capture; use Record in-app timestamp."
        ]
    }

    func uiSourceKey(deviceId: String, sourceId: String) -> String {
        accessLock.lock(); defer { accessLock.unlock() }
        return deviceId == data.deviceId ? sourceId : "synced:\(sourceId)@\(deviceId)"
    }

    func stateJson(edition: String) -> String {
        accessLock.lock(); defer { accessLock.unlock() }
        var sourcesOut: [[String: Any]] = []
        var remoteGroups: [String: (deviceId: String, sourceId: String)] = [:]
        let localDevice = data.deviceId
        for source in data.sources where source.consent != "synced" {
            let matching = data.observations.filter { $0.deviceId == localDevice && $0.sourceId == source.sourceId }
            let first = matching.map { $0.timestampUtcMs }.min()
            let last = matching.map { $0.timestampUtcMs }.max()
            sourcesOut.append([
                "source_id": source.sourceId,
                "label": source.label,
                "family": source.family,
                "evidence_kind": source.evidenceKind,
                "capability_note": source.capabilityNote,
                "consent": source.consent,
                "status": source.status,
                "error_code": orNull(source.errorCode),
                "last_queried_utc_ms": orNull(source.lastQueriedMs),
                "coverage_start_utc_ms": orNull(source.coverageStartMs),
                "coverage_end_utc_ms": orNull(source.coverageEndMs),
                "observation_count": matching.count,
                "first_timestamp_utc_ms": orNull(first),
                "last_timestamp_utc_ms": orNull(last)
            ])
        }
        for o in data.observations where o.deviceId != localDevice {
            let key = uiSourceKey(deviceId: o.deviceId, sourceId: o.sourceId)
            if remoteGroups[key] == nil { remoteGroups[key] = (o.deviceId, o.sourceId) }
        }
        for r in (data.liveRuns ?? []) where r.deviceId != localDevice {
            let key = uiSourceKey(deviceId: r.deviceId, sourceId: r.sourceId)
            if remoteGroups[key] == nil { remoteGroups[key] = (r.deviceId, r.sourceId) }
        }
        for key in remoteGroups.keys.sorted() {
            guard let group = remoteGroups[key] else { continue }
            let matching = data.observations.filter { $0.deviceId == group.deviceId && $0.sourceId == group.sourceId }
            var kind = "indirect_history"
            if let firstObs = matching.first {
                kind = firstObs.evidenceKind
            } else if let run = (data.liveRuns ?? []).first(where: { $0.deviceId == group.deviceId && $0.sourceId == group.sourceId }) {
                kind = run.state == "direct_input" ? "direct_input" : "indirect_history"
            }
            let first = matching.map { $0.timestampUtcMs }.min()
            let last = matching.map { $0.timestampUtcMs }.max()
            sourcesOut.append([
                "source_id": key,
                "label": "\(group.sourceId) (synced \(group.deviceId))",
                "family": matching.isEmpty ? "synced_live" : "synced_remote",
                "evidence_kind": kind,
                "capability_note": "Synced timestamp-only observations from paired device \(group.deviceId); per-device provenance and overlapping coverage remain inspectable and same-bin events are not labeled simultaneous. No content fields are present.",
                "consent": "synced",
                "status": "synced",
                "error_code": NSNull(),
                "last_queried_utc_ms": NSNull(),
                "coverage_start_utc_ms": NSNull(),
                "coverage_end_utc_ms": NSNull(),
                "observation_count": matching.count,
                "first_timestamp_utc_ms": orNull(first),
                "last_timestamp_utc_ms": orNull(last)
            ])
        }
        let timestamps = data.observations.map { $0.timestampUtcMs }
        let root: [String: Any] = [
            "platform": "ios",
            "edition": edition,
            "storage_error": storageError ?? NSNull(),
            "write_blocked": storageError != nil,
            "device_id": data.deviceId,
            "server_time_utc_ms": Int64(Date().timeIntervalSince1970 * 1000.0),
            "attestation": [
                "attested": data.attestationVersion == Self.attestationVersion,
                "version": orNull(data.attestationVersion),
                "attested_at_utc_ms": orNull(data.attestedAtUtcMs)
            ],
            "sources": sourcesOut,
            "history": [
                "observation_count": data.observations.count,
                "first_timestamp_utc_ms": orNull(timestamps.min()),
                "last_timestamp_utc_ms": orNull(timestamps.max())
            ],
            "usageAccess": ["granted": false, "source_id": Self.inAppSource],
            "capabilities": [
                "deviceWideHistory": "unavailable_not_implemented",
                "foregroundInAppCapture": true,
                "backgroundCollection": false,
                "monitoredQuiet": false,
                "lanSync": true,
                "familyControls": false
            ]
        ]
        return jsonString(root)
    }

    func observationsBetween(startMs: Int64, endMs: Int64) -> String {
        accessLock.lock(); defer { accessLock.unlock() }
        let rows: [[String: Any]] = data.observations
            .filter { $0.effectiveTimestampUtcUs >= startMs * 1000 && $0.effectiveTimestampUtcUs < endMs * 1000 }
            .sorted { $0.timestampUtcMs < $1.timestampUtcMs }
            .map { o in
                [
                    "device_id": o.deviceId,
                    "source_id": uiSourceKey(deviceId: o.deviceId, sourceId: o.sourceId),
                    "origin_source_id": o.sourceId,
                    "evidence_kind": o.evidenceKind,
                    "timestamp_utc_ms": o.timestampUtcMs,
                    "timestamp_utc_us": o.effectiveTimestampUtcUs,
                    "observed_offset_minutes": orNull(o.observedOffsetMinutes),
                    "cadence_seconds": orNull(o.cadenceSeconds),
                    "acquired_utc_ms": o.acquiredUtcMs
                ]
            }
        return jsonString(rows)
    }

    func exportJson(edition: String) -> String {
        accessLock.lock(); defer { accessLock.unlock() }
        let observations: [[String: Any]] = data.observations
            .sorted { $0.timestampUtcMs < $1.timestampUtcMs }
            .map { o in
                [
                    "device_id": o.deviceId,
                    "source_id": o.sourceId,
                    "evidence_kind": o.evidenceKind,
                    "timestamp_utc_ms": o.timestampUtcMs,
                    "timestamp_utc_us": o.effectiveTimestampUtcUs,
                    "timestamp_utc": isoUtc(o.timestampUtcMs),
                    "observed_offset_minutes": orNull(o.observedOffsetMinutes),
                    "cadence_seconds": orNull(o.cadenceSeconds),
                    "acquired_utc_ms": o.acquiredUtcMs
                ]
            }
        let sources: [[String: Any]] = data.sources.map { s in
            [
                "source_id": s.sourceId, "label": s.label, "family": s.family,
                "evidence_kind": s.evidenceKind, "consent": s.consent,
                "coverage_start_utc_ms": orNull(s.coverageStartMs),
                "coverage_end_utc_ms": orNull(s.coverageEndMs),
                "last_queried_utc_ms": orNull(s.lastQueriedMs)
            ]
        }
        let liveRuns: [[String: Any]] = (data.liveRuns ?? []).map { r in
            ["device_id": r.deviceId, "source_id": r.sourceId, "state": r.state, "cadence_seconds": r.cadenceSeconds,
             "window_seconds": r.windowSeconds, "observed_offset_minutes": orNull(r.observedOffsetMinutes),
             "start_utc_us": r.startUtcUs, "tick_count": r.tickCount, "acquired_utc_us": r.acquiredUtcUs]
        }
        let root: [String: Any] = [
            "schema": "webactogram.digital.observations.v1",
            "schema_version": "mobile-1",
            "generated_at_utc_ms": Int64(Date().timeIntervalSince1970 * 1000.0),
            "device_id": data.deviceId,
            "platform": "ios",
            "edition": edition,
            "scope": "all_stored_observations",
            "sources": sources,
            "live_runs": liveRuns,
            "observations": observations
        ]
        return jsonString(root)
    }

    func exportCsv() -> String {
        accessLock.lock(); defer { accessLock.unlock() }
        var lines = ["record_type,device_id,source_id,kind_or_state,start_utc_us,start_utc,observed_offset_minutes,cadence_seconds,window_seconds,tick_count,acquired_utc_us"]
        for o in data.observations.sorted(by: { $0.effectiveTimestampUtcUs < $1.effectiveTimestampUtcUs }) {
            let offset = o.observedOffsetMinutes.map { String($0) } ?? ""
            let cadence = o.cadenceSeconds.map { String($0) } ?? ""
            lines.append(["observation", o.deviceId, o.sourceId, o.evidenceKind, String(o.effectiveTimestampUtcUs), isoUtc(o.timestampUtcMs), offset, cadence, "", "", String(o.acquiredUtcMs * 1000)].joined(separator: ","))
        }
        for r in (data.liveRuns ?? []).sorted(by: { $0.startUtcUs < $1.startUtcUs }) {
            let offset = r.observedOffsetMinutes.map { String($0) } ?? ""
            lines.append(["live_run", r.deviceId, r.sourceId, r.state, String(r.startUtcUs), "", offset, String(r.cadenceSeconds), String(r.windowSeconds), String(r.tickCount), String(r.acquiredUtcUs)].joined(separator: ","))
        }
        return lines.joined(separator: "\n") + "\n"
    }

    func saveExport(filename: String, content: String, base64: Bool) -> [String: Any] {
        accessLock.lock(); defer { accessLock.unlock() }
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
        let lower = filename.lowercased()
        guard !filename.isEmpty, filename.count <= 96, !filename.contains(".."), filename.unicodeScalars.allSatisfy({ allowed.contains($0) }),
              lower.hasSuffix(".json") || lower.hasSuffix(".csv") || lower.hasSuffix(".svg") || lower.hasSuffix(".png") else {
            return ["error": "invalid export filename"]
        }
        let bytes: Data?
        if base64 {
            bytes = Data(base64Encoded: content)
        } else {
            bytes = content.data(using: .utf8)
        }
        guard let payload = bytes, payload.count <= 50 * 1024 * 1024 else { return ["error": "invalid export content"] }
        do {
            try FileManager.default.createDirectory(at: exportDir, withIntermediateDirectories: true)
            let target = exportDir.appendingPathComponent(filename)
            try payload.write(to: target, options: .atomic)
            return ["saved": true, "filename": filename, "location": "Documents/WebActogram", "bytes": payload.count]
        } catch {
            return ["error": "export could not be saved"]
        }
    }
}
