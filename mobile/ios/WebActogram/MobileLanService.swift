import Foundation
import Network
import Darwin

struct PairRecord: Codable {
    var pairId: String
    var peerDeviceId: String
    var peerBaseUrl: String
    var peerLabel: String
    var pairToken: String
    var createdUtcUs: Int64
    var lastSyncUtcUs: Int64?
    var lastSyncStatus: String?
    var lastImported: Int
    var lastExported: Int
}
struct InviteRecord: Codable { var codeHash: String; var expiresUtcUs: Int64; var used: Bool; var createdUtcUs: Int64 }
struct SeenRequestRecord: Codable { var pairId: String; var requestId: String; var seenUtcUs: Int64 }
struct LiveRunRecord: Codable {
    var deviceId: String; var sourceId: String; var state: String; var cadenceSeconds: Int64; var windowSeconds: Int64
    var observedOffsetMinutes: Int64?; var startUtcUs: Int64; var tickCount: Int64; var acquiredUtcUs: Int64
}

extension ObservationStore {
    var localDeviceId: String { accessLock.lock(); defer { accessLock.unlock() }; return data.deviceId }
    func isAttestedForLan() -> Bool { accessLock.lock(); defer { accessLock.unlock() }; return data.attestationVersion == ObservationStore.attestationVersion }
    func nowUs() -> Int64 { Int64(Date().timeIntervalSince1970 * 1_000_000.0) }

    func addInvite(codeHash: String, expiresUtcUs: Int64, createdUtcUs: Int64) throws {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        var list = data.invites ?? []
        list.removeAll { $0.expiresUtcUs < createdUtcUs - 86_400_000_000 }
        list.append(InviteRecord(codeHash: codeHash, expiresUtcUs: expiresUtcUs, used: false, createdUtcUs: createdUtcUs))
        data.invites = list
        do { try save() } catch { data = previous; throw error }
    }

    func activeInviteHashes(nowUs: Int64) -> [String] {
        accessLock.lock(); defer { accessLock.unlock() }
        (data.invites ?? []).filter { !$0.used && $0.expiresUtcUs >= nowUs }.map { $0.codeHash }
    }

    func consumeInvite(codeHash: String, nowUs: Int64) throws -> Bool {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        var list = data.invites ?? []
        guard let index = list.firstIndex(where: { $0.codeHash == codeHash && !$0.used && $0.expiresUtcUs >= nowUs }) else { return false }
        list[index].used = true
        data.invites = list
        do { try save() } catch { data = previous; throw error }
        return true
    }

    func addPair(_ pair: PairRecord) throws {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        var pairs = data.pairs ?? []
        if let index = pairs.firstIndex(where: { $0.pairId == pair.pairId }) {
            pairs[index].peerDeviceId = pair.peerDeviceId
            pairs[index].peerBaseUrl = pair.peerBaseUrl
            pairs[index].peerLabel = pair.peerLabel
            pairs[index].pairToken = pair.pairToken
        } else {
            pairs.append(pair)
        }
        data.pairs = pairs
        do { try save() } catch { data = previous; throw error }
    }

    func listPairs() -> [PairRecord] {
        accessLock.lock(); defer { accessLock.unlock() } data.pairs ?? [] }
    func getPair(_ pairId: String) -> PairRecord? {
        accessLock.lock(); defer { accessLock.unlock() } (data.pairs ?? []).first { $0.pairId == pairId } }

    func updatePairSync(pairId: String, status: String, imported: Int, exported: Int, atUs: Int64) throws {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        var pairs = data.pairs ?? []
        if let index = pairs.firstIndex(where: { $0.pairId == pairId }) {
            pairs[index].lastSyncUtcUs = atUs
            pairs[index].lastSyncStatus = status
            pairs[index].lastImported = imported
            pairs[index].lastExported = exported
        }
        data.pairs = pairs
        do { try save() } catch { data = previous; throw error }
    }

    func rememberRequest(pairId: String, requestId: String, nowUs: Int64) throws -> Bool {
        accessLock.lock(); defer { accessLock.unlock() }
        let previous = data
        var list = (data.seenRequests ?? []).filter { $0.seenUtcUs >= nowUs - 7_200_000_000 }
        if list.contains(where: { $0.pairId == pairId && $0.requestId == requestId }) { data.seenRequests = list; return false }
        list.append(SeenRequestRecord(pairId: pairId, requestId: requestId, seenUtcUs: nowUs))
        data.seenRequests = list
        do { try save() } catch { data = previous; throw error }
        return true
    }

    func localSyncTotals() -> [String: Int] {
        accessLock.lock(); defer { accessLock.unlock() }
        let obs = data.observations.filter { $0.deviceId == data.deviceId }.count
        let live = (data.liveRuns ?? []).filter { $0.deviceId == data.deviceId }.count
        return ["observations": obs, "live_runs": live]
    }

    func localSyncPage(obsOffset: Int, liveOffset: Int) -> [String: Any] {
        accessLock.lock(); defer { accessLock.unlock() }
        let localObs = data.observations.filter { $0.deviceId == data.deviceId }.sorted { $0.effectiveTimestampUtcUs < $1.effectiveTimestampUtcUs }
        let safeObsOffset = max(0, min(obsOffset, localObs.count))
        let pageObs = Array(localObs[safeObsOffset..<min(localObs.count, safeObsOffset + 1500)])
        let localLive = (data.liveRuns ?? []).filter { $0.deviceId == data.deviceId }.sorted { $0.startUtcUs < $1.startUtcUs }
        let safeLiveOffset = max(0, min(liveOffset, localLive.count))
        let pageLive = Array(localLive[safeLiveOffset..<min(localLive.count, safeLiveOffset + 1000)])
        let observations: [[String: Any]] = pageObs.map { o in
            ["device_id": o.deviceId, "source_id": o.sourceId, "evidence_kind": o.evidenceKind,
             "timestamp_utc_us": o.effectiveTimestampUtcUs, "observed_offset_minutes": o.observedOffsetMinutes ?? NSNull(),
             "cadence_seconds": o.cadenceSeconds ?? NSNull(), "acquired_utc_us": o.acquiredUtcMs * 1000]
        }
        let liveRuns: [[String: Any]] = pageLive.map { r in
            ["device_id": r.deviceId, "source_id": r.sourceId, "state": r.state, "cadence_seconds": r.cadenceSeconds,
             "window_seconds": r.windowSeconds, "observed_offset_minutes": r.observedOffsetMinutes ?? NSNull(),
             "start_utc_us": r.startUtcUs, "tick_count": r.tickCount, "acquired_utc_us": r.acquiredUtcUs]
        }
        return ["device_id": data.deviceId, "observations": observations, "live_runs": liveRuns,
                "page": ["obs_total": localObs.count, "live_total": localLive.count, "obs_offset": safeObsOffset, "live_offset": safeLiveOffset,
                         "obs_limit": 1500, "live_limit": 1000]]
    }

    private func integerValue(_ value: Any?) -> Int64? {
        guard let value = value, !(value is NSNull), !(value is Bool), let number = value as? NSNumber else { return nil }
        let d = number.doubleValue
        guard d.isFinite, d.rounded(.towardZero) == d, d >= Double(Int64.min), d <= Double(Int64.max) else { return nil }
        return Int64(d)
    }

    private func exactDictionaryArray(_ payload: [String: Any], _ key: String, errorCode: Int) throws -> [[String: Any]] {
        guard let raw = payload[key] else { return [] }
        guard !(raw is NSNull), let rows = raw as? [[String: Any]] else { throw NSError(domain: "WebActogram", code: errorCode, userInfo: [NSLocalizedDescriptionKey: "sync collections must be lists"]) }
        return rows
    }

    private func validateSyncPayload(_ payload: [String: Any], expectedPeerDeviceId: String?) throws {
        let allowedTop = Set(["device_id", "observations", "live_runs"])
        guard Set(payload.keys).isSubset(of: allowedTop), let deviceId = payload["device_id"] as? String,
              deviceId.count <= 64, deviceId.hasPrefix("dev_") else { throw NSError(domain: "WebActogram", code: 20, userInfo: [NSLocalizedDescriptionKey: "sync payload contains non-allowlisted fields"]) }
        if let expectedPeerDeviceId = expectedPeerDeviceId, expectedPeerDeviceId != deviceId { throw NSError(domain: "WebActogram", code: 21, userInfo: [NSLocalizedDescriptionKey: "sync device does not match paired peer"]) }
        let observations = try exactDictionaryArray(payload, "observations", errorCode: 22)
        let liveRuns = try exactDictionaryArray(payload, "live_runs", errorCode: 23)
        let now = nowUs()
        for item in observations {
            guard Set(item.keys) == Set(["device_id", "source_id", "evidence_kind", "timestamp_utc_us", "observed_offset_minutes", "cadence_seconds", "acquired_utc_us"]) else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "observation fields are not allowlisted"]) }
            guard item["device_id"] as? String == deviceId, let sourceId = item["source_id"] as? String, !sourceId.isEmpty, sourceId.count <= 128 else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "invalid observation provenance"]) }
            guard let kind = item["evidence_kind"] as? String, kind == "indirect_history" || kind == "direct_input" else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "invalid evidence kind"]) }
            guard let ts = integerValue(item["timestamp_utc_us"]), ts > 0, ts <= now + 86_400_000_000 else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "invalid observation timestamp"]) }
            if let offsetValue = item["observed_offset_minutes"], !(offsetValue is NSNull) { guard let offset = integerValue(offsetValue), (-720...840).contains(offset) else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "observed_offset_minutes out of range"]) } }
            if let cadenceValue = item["cadence_seconds"], !(cadenceValue is NSNull) { guard let cadence = integerValue(cadenceValue), (1...3600).contains(cadence) else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "invalid cadence"]) } }
            guard let acquired = integerValue(item["acquired_utc_us"]), acquired > 0 else { throw NSError(domain: "WebActogram", code: 22, userInfo: [NSLocalizedDescriptionKey: "invalid acquisition time"]) }
        }
        for run in liveRuns {
            guard Set(run.keys) == Set(["device_id", "source_id", "state", "cadence_seconds", "window_seconds", "observed_offset_minutes", "start_utc_us", "tick_count", "acquired_utc_us"]) else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "live run fields are not allowlisted"]) }
            guard run["device_id"] as? String == deviceId, let sourceId = run["source_id"] as? String, !sourceId.isEmpty, sourceId.count <= 128 else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "invalid live provenance"]) }
            guard let state = run["state"] as? String, ["direct_input", "monitored_quiet", "unavailable"].contains(state) else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "invalid live state"]) }
            guard let cadence = integerValue(run["cadence_seconds"]), (1...3600).contains(cadence), let window = integerValue(run["window_seconds"]), (1...3600).contains(window) else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "invalid live cadence/window"]) }
            if let offsetValue = run["observed_offset_minutes"], !(offsetValue is NSNull) { guard let offset = integerValue(offsetValue), (-720...840).contains(offset) else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "observed_offset_minutes out of range"]) } }
            guard let start = integerValue(run["start_utc_us"]), start > 0, start <= now + 86_400_000_000 else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "invalid live run start"]) }
            guard let ticks = integerValue(run["tick_count"]), (1...1_000_000).contains(ticks), let acquired = integerValue(run["acquired_utc_us"]), acquired > 0 else { throw NSError(domain: "WebActogram", code: 23, userInfo: [NSLocalizedDescriptionKey: "invalid live tick count"]) }
        }
    }

    private func ensureSyncedSource(_ sourceId: String, evidenceKind: String, family: String) {
        guard !data.sources.contains(where: { $0.sourceId == sourceId }) else { return }
        data.sources.append(Source(sourceId: sourceId, label: sourceId + " (synced)", family: family, evidenceKind: evidenceKind,
            capabilityNote: "Synced timestamp-only records from a paired device; per-device provenance and overlapping coverage remain inspectable and same-bin events are not labeled simultaneous. No content fields are present.",
            consent: "synced", status: "synced", errorCode: nil, lastQueriedMs: nil, lastInserted: 0, lastDuplicates: 0, coverageStartMs: nil, coverageEndMs: nil))
    }

    func importSyncPayload(_ payload: [String: Any], expectedPeerDeviceId: String) throws -> [String: Any] {
        accessLock.lock(); defer { accessLock.unlock() }
        try validateSyncPayload(payload, expectedPeerDeviceId: expectedPeerDeviceId)
        let previous = data
        let deviceId = payload["device_id"] as! String
        let observations = try exactDictionaryArray(payload, "observations", errorCode: 22)
        let liveRuns = try exactDictionaryArray(payload, "live_runs", errorCode: 23)
        var obsInserted = 0, obsDuplicates = 0, liveInserted = 0, liveDuplicates = 0, liveExtended = 0
        do {
            for item in observations {
                let sourceId = item["source_id"] as! String
                let kind = item["evidence_kind"] as! String
                ensureSyncedSource(sourceId, evidenceKind: kind, family: "synced_remote")
                let tsMs = integerValue(item["timestamp_utc_us"])! / 1000
                let acquiredMs = integerValue(item["acquired_utc_us"])! / 1000
                let offset = integerValue(item["observed_offset_minutes"]).map { Int($0) }
                let cadence = integerValue(item["cadence_seconds"]).map { Int($0) }
                if data.observations.contains(where: { $0.deviceId == deviceId && $0.sourceId == sourceId && $0.evidenceKind == kind && $0.effectiveTimestampUtcUs == integerValue(item["timestamp_utc_us"]) }) {
                    obsDuplicates += 1
                } else {
                    let tsUs = integerValue(item["timestamp_utc_us"])!
                    data.observations.append(Observation(deviceId: deviceId, sourceId: sourceId, evidenceKind: kind, timestampUtcMs: tsMs, observedOffsetMinutes: offset, cadenceSeconds: cadence, acquiredUtcMs: acquiredMs, timestampUtcUs: tsUs))
                    obsInserted += 1
                }
            }
            for run in liveRuns {
                let sourceId = run["source_id"] as! String
                let state = run["state"] as! String
                ensureSyncedSource(sourceId, evidenceKind: state == "direct_input" ? "direct_input" : "indirect_history", family: "synced_live")
                let record = LiveRunRecord(deviceId: run["device_id"] as! String, sourceId: sourceId, state: state,
                    cadenceSeconds: integerValue(run["cadence_seconds"])!, windowSeconds: integerValue(run["window_seconds"])!,
                    observedOffsetMinutes: integerValue(run["observed_offset_minutes"]), startUtcUs: integerValue(run["start_utc_us"])!,
                    tickCount: integerValue(run["tick_count"])!, acquiredUtcUs: integerValue(run["acquired_utc_us"])!)
                var list = data.liveRuns ?? []
                if let index = list.firstIndex(where: { $0.deviceId == record.deviceId && $0.sourceId == record.sourceId && $0.startUtcUs == record.startUtcUs }) {
                    let existing = list[index]
                    guard existing.state == record.state && existing.cadenceSeconds == record.cadenceSeconds && existing.windowSeconds == record.windowSeconds && existing.observedOffsetMinutes == record.observedOffsetMinutes else { throw NSError(domain: "WebActogram", code: 24, userInfo: [NSLocalizedDescriptionKey: "conflicting live run attributes for existing run start"]) }
                    if record.tickCount > existing.tickCount { list[index].tickCount = record.tickCount; liveExtended += 1 } else { liveDuplicates += 1 }
                } else { list.append(record); liveInserted += 1 }
                data.liveRuns = list
            }
            try save()
        } catch { data = previous; throw error }
        return ["device_id": deviceId, "observations_inserted": obsInserted, "observations_duplicates": obsDuplicates,
                "live_runs_inserted": liveInserted, "live_runs_duplicates": liveDuplicates, "live_runs_extended": liveExtended]
    }

    func deviceSummaries() -> [[String: Any]] {
        accessLock.lock(); defer { accessLock.unlock() }
        var ids: [String] = [data.deviceId]
        for pair in listPairs() where !ids.contains(pair.peerDeviceId) { ids.append(pair.peerDeviceId) }
        for o in data.observations where !ids.contains(o.deviceId) { ids.append(o.deviceId) }
        return ids.map { id in
            let rows = data.observations.filter { $0.deviceId == id }
            return ["device_id": id, "local": id == data.deviceId, "observation_count": rows.count,
                    "first_timestamp_utc_ms": rows.map { $0.timestampUtcMs }.min() ?? NSNull(),
                    "last_timestamp_utc_ms": rows.map { $0.timestampUtcMs }.max() ?? NSNull()]
        }
    }
}

/// Explicit session-only encrypted LAN pairing and bounded sync source for iOS. Uncompiled/unverified on this Windows host.
final class MobileLanService {
    private let store: ObservationStore
    private let queue = DispatchQueue(label: "org.webactogram.lan", qos: .userInitiated)
    private let lock = NSRecursiveLock()
    private let connectionQueue = DispatchQueue(label: "org.webactogram.lan.connections", attributes: .concurrent)
    private var activeConnections: [ObjectIdentifier: NWConnection] = [:]
    private var expiryGeneration = 0
    private var listener: NWListener?
    private var listenerHost = ""
    private var listenerPort: UInt16 = 0
    private var listenerBaseUrl: String?
    private var listenerExpiresUs: Int64 = 0
    private var listenerStartedUs: Int64 = 0
    private var listenerTtl = 1800
    private let security = "X25519 ephemeral handshake authenticated by invite verifier or pair token; ChaCha20 + HMAC-SHA256 encrypted frames; no plaintext LAN transport"
    init(store: ObservationStore) { self.store = store }
    private func cancelListenerLocked() {
        expiryGeneration += 1
        listener?.cancel(); listener = nil; listenerBaseUrl = nil; listenerExpiresUs = 0
        for (_, connection) in activeConnections { connection.cancel() }
        activeConnections.removeAll()
    }
    func shutdown() { lock.lock(); cancelListenerLocked(); lock.unlock() }

    private func canonicalPrivateIpv4(_ host: String) -> String? {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        var octets: [Int] = []
        for part in parts {
            guard !part.isEmpty, part.count <= 3 else { return nil }
            if part.count > 1 && part.first == "0" { return nil }
            for scalar in part.unicodeScalars { guard scalar.value >= 48 && scalar.value <= 57 else { return nil } }
            guard let value = Int(part), value >= 0, value <= 255 else { return nil }
            octets.append(value)
        }
        let isPrivate = octets[0] == 10 || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31) || (octets[0] == 192 && octets[1] == 168) || (octets[0] == 169 && octets[1] == 254)
        guard isPrivate else { return nil }
        return "\(octets[0]).\(octets[1]).\(octets[2]).\(octets[3])"
    }

    func discoverHosts() -> [String] {
        var hosts: [String] = []
        var ifaddr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddr) == 0, let first = ifaddr else { return hosts }
        defer { freeifaddrs(ifaddr) }
        var pointer: UnsafeMutablePointer<ifaddrs>? = first
        while let current = pointer {
            let interface = current.pointee
            if let address = interface.ifa_addr, address.pointee.sa_family == UInt8(AF_INET) {
                var hostname = [CChar](repeating: 0, count: Int(NI_MAXHOST))
                if getnameinfo(address, socklen_t(address.pointee.sa_len), &hostname, socklen_t(hostname.count), nil, 0, NI_NUMERICHOST) == 0 {
                    let host = String(cString: hostname)
                    if let canonical = canonicalPrivateIpv4(host), !hosts.contains(canonical) { hosts.append(canonical) }
                }
            }
            pointer = interface.ifa_next
        }
        return hosts.sorted()
    }

    func normalizeLanBaseUrl(_ value: String) throws -> String {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count <= 200, trimmed.hasPrefix("wa-lan://") else { throw NSError(domain: "WebActogram", code: 30, userInfo: [NSLocalizedDescriptionKey: "local-network URL must use wa-lan://"]) }
        var rest = String(trimmed.dropFirst(9))
        if rest.hasSuffix("/") { rest.removeLast() }
        guard !rest.contains("/"), !rest.contains("?"), !rest.contains("#"), !rest.contains("@") else { throw NSError(domain: "WebActogram", code: 30, userInfo: [NSLocalizedDescriptionKey: "local-network URL must be wa-lan://IP:PORT"]) }
        let parts = rest.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2, let canonicalHost = canonicalPrivateIpv4(String(parts[0])), let port = Int(parts[1]), (1...65535).contains(port) else { throw NSError(domain: "WebActogram", code: 30, userInfo: [NSLocalizedDescriptionKey: "local-network URL must be wa-lan://IP:PORT"]) }
        return "wa-lan://\(canonicalHost):\(port)"
    }

    func status() -> [String: Any] {
        lock.lock(); defer { lock.unlock() }
        let now = store.nowUs()
        if listener != nil && now >= listenerExpiresUs { cancelListenerLocked() }
        guard listener != nil, let baseUrl = listenerBaseUrl else {
            return ["active": false, "hosts": discoverHosts(), "loopback_only": true, "security": "LAN sharing off; no LAN listener is active", "scope": "no network listener; explicit opt-in required"]
        }
        return ["active": true, "host": listenerHost, "port": Int(listenerPort), "base_url": baseUrl, "urls": [baseUrl], "hosts": discoverHosts(),
                "started_utc_us": listenerStartedUs, "expires_utc_us": listenerExpiresUs, "ttl_seconds": listenerTtl,
                "remaining_seconds": max(0, (listenerExpiresUs - now) / 1_000_000), "loopback_only": false, "security": security,
                "firewall_guidance": "If the OS local-network privacy prompt asks, allow WebActogram only on private/local networks. WebActogram never changes firewall rules; stop sharing before leaving a trusted network.",
                "scope": "session-only explicit opt-in; closes on expiry, Stop sharing or application exit"]
    }

    private func requireAttested() throws {
        if !store.isAttestedForLan() { throw NSError(domain: "WebActogram", code: 31, userInfo: [NSLocalizedDescriptionKey: "sole-user attestation required before LAN sharing, pairing or sync"]) }
    }

    func enableLanShare(host: String?, ttlSeconds: String?) throws -> [String: Any] {
        try requireAttested()
        let ttl = Int(ttlSeconds ?? "") ?? 1800
        guard (1...3600).contains(ttl) else { throw NSError(domain: "WebActogram", code: 32, userInfo: [NSLocalizedDescriptionKey: "ttl_seconds must be an integer between 1 and 3600"]) }
        let hosts = discoverHosts()
        guard !hosts.isEmpty else { throw NSError(domain: "WebActogram", code: 33, userInfo: [NSLocalizedDescriptionKey: "no private local-network interface is available on this device"]) }
        let chosen = (host?.isEmpty == false ? host! : hosts[0])
        guard hosts.contains(chosen) else { throw NSError(domain: "WebActogram", code: 33, userInfo: [NSLocalizedDescriptionKey: "requested host is not a discovered private local-network interface"]) }
        lock.lock(); defer { lock.unlock() }
        if listener != nil && store.nowUs() < listenerExpiresUs { return status() }
        cancelListenerLocked()
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(host: NWEndpoint.Host(chosen), port: .any)
        let created = try NWListener(using: parameters, on: .any)
        let ready = DispatchSemaphore(value: 0)
        created.stateUpdateHandler = { state in if case .ready = state { ready.signal() } }
        created.newConnectionHandler = { [weak self] connection in DispatchQueue.global(qos: .userInitiated).async { self?.handleConnection(connection) } }
        created.start(queue: queue)
        _ = ready.wait(timeout: .now() + 5)
        guard let boundPort = created.port?.rawValue, boundPort > 0 else { created.cancel(); throw NSError(domain: "WebActogram", code: 33, userInfo: [NSLocalizedDescriptionKey: "LAN listener could not bind"]) }
        let now = store.nowUs()
        expiryGeneration += 1
        let generation = expiryGeneration
        listener = created; listenerHost = chosen; listenerPort = boundPort; listenerBaseUrl = "wa-lan://\(chosen):\(boundPort)"
        listenerStartedUs = now; listenerExpiresUs = now + Int64(ttl) * 1_000_000; listenerTtl = ttl
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + Double(ttl)) { [weak self] in
            guard let self = self else { return }
            self.lock.lock()
            let expired = self.expiryGeneration == generation && self.listener != nil && self.store.nowUs() >= self.listenerExpiresUs
            if expired { self.cancelListenerLocked() }
            self.lock.unlock()
        }
        return status()
    }

    func disableLanShare() -> [String: Any] {
        lock.lock(); cancelListenerLocked(); lock.unlock()
        return status()
    }

    private func activeBaseUrl() -> String? {
        lock.lock(); defer { lock.unlock() }
        if listener != nil && store.nowUs() >= listenerExpiresUs { cancelListenerLocked() }
        return listenerBaseUrl
    }

    func createInvite() throws -> [String: Any] {
        try requireAttested()
        guard let baseUrl = activeBaseUrl() else { throw NSError(domain: "WebActogram", code: 34, userInfo: [NSLocalizedDescriptionKey: "enable local-network sharing for this session first"]) }
        let code = LanCrypto.randomPairCode()
        let codeHash = LanCrypto.hex(LanCrypto.sha256(Data(code.utf8)))
        let now = store.nowUs(); let expires = now + 300_000_000
        try store.addInvite(codeHash: codeHash, expiresUtcUs: expires, createdUtcUs: now)
        let payload = baseUrl + "/" + code
        return ["url": baseUrl, "transport": "lan", "security": "authenticated X25519 + ChaCha20/HMAC encrypted LAN transport",
                "code": code, "expires_utc_us": expires, "ttl_seconds": 300, "payload": payload, "qr_svg": "<svg xmlns=\"http://www.w3.org/2000/svg\" role=\"img\" aria-label=\"Local pairing QR code\"></svg>"]
    }

    private func acceptPairing(codeHash: String, joinerDeviceId: String, joinerBaseUrl: String) throws -> [String: Any] {
        let normalizedPeer = try normalizeLanBaseUrl(joinerBaseUrl)
        guard joinerDeviceId.count <= 64, joinerDeviceId.hasPrefix("dev_") else { throw NSError(domain: "WebActogram", code: 35, userInfo: [NSLocalizedDescriptionKey: "invalid peer device identifier"]) }
        if joinerDeviceId == store.localDeviceId { throw NSError(domain: "WebActogram", code: 35, userInfo: [NSLocalizedDescriptionKey: "cannot pair a device with itself"]) }
        let now = store.nowUs()
        guard try store.consumeInvite(codeHash: codeHash, nowUs: now) else { throw NSError(domain: "WebActogram", code: 35, userInfo: [NSLocalizedDescriptionKey: "invalid, expired or used pairing code"]) }
        let pairId = "pair_" + LanCrypto.hex(LanCrypto.randomBytes(8))
        let token = LanCrypto.base64UrlNoPadding(LanCrypto.randomBytes(32))
        let suffix = String(joinerDeviceId.suffix(4))
        let label = "Paired device " + suffix
        try store.addPair(PairRecord(pairId: pairId, peerDeviceId: joinerDeviceId, peerBaseUrl: normalizedPeer, peerLabel: label, pairToken: token, createdUtcUs: now, lastSyncUtcUs: nil, lastSyncStatus: nil, lastImported: 0, lastExported: 0))
        return ["pair_id": pairId, "pair_token": token, "peer_device_id": store.localDeviceId, "peer_label": label]
    }

    private func listenerIsActive() -> Bool {
        lock.lock(); defer { lock.unlock() }
        return listener != nil && store.nowUs() < listenerExpiresUs
    }

    private func strictNonNegativeInt(_ value: Any?) throws -> Int {
        guard let value = value else { return 0 }
        if value is Bool { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
        guard let number = value as? NSNumber else { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
        let d = number.doubleValue
        guard d.isFinite, d.rounded(.towardZero) == d, d >= 0, d <= Double(Int.max) else { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
        return Int(d)
    }

    private func receiveSyncPush(pairId: String, pairToken: String, requestId: String, timestampUs: Int64, payload: [String: Any], pullObs: Int, pullLive: Int) throws -> [String: Any] {
        guard let pair = store.getPair(pairId), LanCrypto.constantTimeEquals(Data(pair.pairToken.utf8), Data(pairToken.utf8)) else { throw NSError(domain: "WebActogram", code: 36, userInfo: [NSLocalizedDescriptionKey: "unauthorized"]) }
        guard requestId.count >= 16, requestId.count <= 64, requestId.allSatisfy({ $0.isHexDigit }) else { throw NSError(domain: "WebActogram", code: 36, userInfo: [NSLocalizedDescriptionKey: "invalid request identifier"]) }
        let now = store.nowUs()
        guard timestampUs >= now - 300_000_000 && timestampUs <= now + 300_000_000, pullObs >= 0, pullLive >= 0 else { throw NSError(domain: "WebActogram", code: 36, userInfo: [NSLocalizedDescriptionKey: "unauthorized"]) }
        guard try store.rememberRequest(pairId: pairId, requestId: requestId, nowUs: now) else { throw NSError(domain: "WebActogram", code: 37, userInfo: [NSLocalizedDescriptionKey: "replayed"]) }
        guard listenerIsActive() else { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
        let imported = try store.importSyncPayload(payload, expectedPeerDeviceId: pair.peerDeviceId)
        let localPage = store.localSyncPage(obsOffset: pullObs, liveOffset: pullLive)
        let observations = localPage["observations"] as? [[String: Any]] ?? []
        let liveRuns = localPage["live_runs"] as? [[String: Any]] ?? []
        let pagePayload: [String: Any] = ["device_id": store.localDeviceId, "observations": observations, "live_runs": liveRuns]
        let importedDelta = (imported["observations_inserted"] as? Int ?? 0) + (imported["live_runs_inserted"] as? Int ?? 0) + (imported["live_runs_extended"] as? Int ?? 0)
        try store.updatePairSync(pairId: pairId, status: "ok", imported: importedDelta, exported: observations.count + liveRuns.count, atUs: now)
        return ["device_id": store.localDeviceId, "imported": imported, "payload": pagePayload, "page": localPage["page"] ?? [:]]
    }

    private func sendBytes(_ data: Data, connection: NWConnection, timeout: TimeInterval) throws {
        let semaphore = DispatchSemaphore(value: 0); var failure: Error?
        connection.send(content: data, completion: .contentProcessed { error in failure = error; semaphore.signal() })
        if semaphore.wait(timeout: .now() + timeout) == .timedOut { throw NSError(domain: "WebActogram", code: 38, userInfo: [NSLocalizedDescriptionKey: "send timed out"]) }
        if let failure = failure { throw failure }
    }

    private func sendJSON(_ dictionary: [String: Any], connection: NWConnection, timeout: TimeInterval) throws {
        try sendBytes(try JSONSerialization.data(withJSONObject: dictionary, options: []), connection: connection, timeout: timeout)
    }

    private func receiveExact(_ count: Int, connection: NWConnection, timeout: TimeInterval) throws -> Data {
        var output = Data()
        while output.count < count {
            let semaphore = DispatchSemaphore(value: 0); var chunk: Data?; var failure: Error?; var finished = false
            connection.receive(minimumIncompleteLength: 1, maximumLength: count - output.count) { data, _, isComplete, error in
                chunk = data; failure = error; finished = isComplete; semaphore.signal()
            }
            if semaphore.wait(timeout: .now() + timeout) == .timedOut { throw NSError(domain: "WebActogram", code: 38, userInfo: [NSLocalizedDescriptionKey: "receive timed out"]) }
            if let failure = failure { throw failure }
            if let chunk = chunk { output.append(chunk) }
            if finished && output.count < count { throw NSError(domain: "WebActogram", code: 38, userInfo: [NSLocalizedDescriptionKey: "unexpected connection close"]) }
        }
        return output
    }

    private func receiveFrame(connection: NWConnection, timeout: TimeInterval) throws -> Data {
        let header = try receiveExact(4, connection: connection, timeout: timeout)
        let length = (Int(header[0]) << 24) | (Int(header[1]) << 16) | (Int(header[2]) << 8) | Int(header[3])
        guard length >= 0, length <= LanCrypto.maxFrameBytes else { throw NSError(domain: "WebActogram", code: 39, userInfo: [NSLocalizedDescriptionKey: "frame too large"]) }
        return header + (try receiveExact(12 + 32 + length, connection: connection, timeout: timeout))
    }

    private func openConnection(host: String, port: UInt16, timeout: TimeInterval) throws -> NWConnection {
        let connection = NWConnection(host: NWEndpoint.Host(host), port: NWEndpoint.Port(rawValue: port)!, using: .tcp)
        let semaphore = DispatchSemaphore(value: 0); var failure: Error?
        connection.stateUpdateHandler = { state in
            switch state { case .ready: semaphore.signal(); case .failed(let error): failure = error; semaphore.signal(); default: break }
        }
        connection.start(queue: connectionQueue)
        if semaphore.wait(timeout: .now() + timeout) == .timedOut { connection.cancel(); throw NSError(domain: "WebActogram", code: 38, userInfo: [NSLocalizedDescriptionKey: "connection timed out"]) }
        if let failure = failure { throw failure }
        return connection
    }

    private func lanExchange(_ baseUrl: String, authKey: Data, purpose: Int, credentialId: String, request: [String: Any], timeout: TimeInterval) throws -> [String: Any] {
        let normalized = try normalizeLanBaseUrl(baseUrl)
        let rest = String(normalized.dropFirst(9))
        let parts = rest.split(separator: ":")
        let connection = try openConnection(host: String(parts[0]), port: UInt16(parts[1])!, timeout: timeout)
        defer { connection.cancel() }
        let clientPrivate = LanCrypto.randomBytes(32)
        let clientPublic = try LanCrypto.x25519Public(clientPrivate)
        let clientNonce = LanCrypto.randomBytes(16)
        let hello = LanCrypto.clientHello(purpose: purpose, credentialId: credentialId, clientPub: clientPublic, clientNonce: clientNonce, authKey: authKey)
        try sendBytes(hello, connection: connection, timeout: timeout)
        let serverHelloBytes = try receiveExact(86, connection: connection, timeout: timeout)
        let parsed = try LanCrypto.parseServerHello(serverHelloBytes, purpose: purpose, credentialId: credentialId, clientPub: clientPublic, clientNonce: clientNonce, authKey: authKey)
        let shared = try LanCrypto.x25519Shared(clientPrivate, parsed.serverPublic)
        let keys = LanCrypto.deriveSessionKeys(sharedSecret: shared, transcript: parsed.transcript)
        let requestData = try JSONSerialization.data(withJSONObject: request, options: [])
        try sendBytes(LanCrypto.sealFrame(encKey: keys.encKey, macKey: keys.macKey, label: Data("req".utf8), plaintext: requestData), connection: connection, timeout: timeout)
        let responseFrame = try receiveFrame(connection: connection, timeout: timeout)
        let responsePlain = try LanCrypto.openFrame(encKey: keys.encKey, macKey: keys.macKey, label: Data("resp".utf8), frame: responseFrame)
        guard let response = try JSONSerialization.jsonObject(with: responsePlain) as? [String: Any] else { throw NSError(domain: "WebActogram", code: 39, userInfo: [NSLocalizedDescriptionKey: "invalid response"]) }
        if response["ok"] as? Bool != true { throw NSError(domain: "WebActogram", code: 40, userInfo: [NSLocalizedDescriptionKey: (response["error"] as? String) ?? "rejected"]) }
        return response["result"] as? [String: Any] ?? [:]
    }

    private func handleConnection(_ connection: NWConnection) {
        let key = ObjectIdentifier(connection)
        lock.lock(); activeConnections[key] = connection; lock.unlock()
        connection.start(queue: connectionQueue)
        defer { lock.lock(); activeConnections.removeValue(forKey: key); lock.unlock(); connection.cancel() }
        do {
            guard listenerIsActive() else { return }
            let head = try receiveExact(8, connection: connection, timeout: 15)
            guard head.count == 8, Array(head.prefix(6)) == Array("WALAN1".utf8) else { return }
            let purpose = Int(head[6]); let idLength = Int(head[7])
            guard idLength <= 200, purpose == LanCrypto.purposePairClaim || purpose == LanCrypto.purposeSyncPush else { return }
            let rest = try receiveExact(idLength + 32 + 16, connection: connection, timeout: 15)
            let clientMac = try receiveExact(32, connection: connection, timeout: 15)
            let hello = try LanCrypto.parseClientHello(head + rest + clientMac)
            guard hello.purpose == UInt8(purpose) else { return }
            var authKey: Data?; var credentialHash: String?; var pair: PairRecord?
            if purpose == LanCrypto.purposeSyncPush {
                if let candidate = store.getPair(hello.credentialId) {
                    let key = LanCrypto.syncAuthKey(candidate.pairToken)
                    if LanCrypto.constantTimeEquals(LanCrypto.hmacSha256(key: key, data: Data("client".utf8) + hello.prefix), hello.mac) { authKey = key; pair = candidate }
                }
            } else {
                for hash in store.activeInviteHashes(nowUs: store.nowUs()) {
                    guard let key = LanCrypto.hexToData(hash) else { continue }
                    if LanCrypto.constantTimeEquals(LanCrypto.hmacSha256(key: key, data: Data("client".utf8) + hello.prefix), hello.mac) { authKey = key; credentialHash = hash; break }
                }
            }
            guard let resolvedKey = authKey else { return }
            let serverPrivate = LanCrypto.randomBytes(32); let serverPublic = try LanCrypto.x25519Public(serverPrivate); let serverNonce = LanCrypto.randomBytes(16)
            let serverHello = LanCrypto.serverHello(purpose: purpose, credentialId: hello.credentialId, clientPub: hello.clientPublic, clientNonce: hello.clientNonce, serverPub: serverPublic, serverNonce: serverNonce, authKey: resolvedKey)
            guard listenerIsActive() else { return }
            try sendBytes(serverHello, connection: connection, timeout: 15)
            let shared = try LanCrypto.x25519Shared(serverPrivate, hello.clientPublic)
            let transcript = LanCrypto.handshakeTranscript(purpose: purpose, credentialId: hello.credentialId, clientPub: hello.clientPublic, clientNonce: hello.clientNonce, serverPub: serverPublic, serverNonce: serverNonce)
            let keys = LanCrypto.deriveSessionKeys(sharedSecret: shared, transcript: transcript)
            let requestFrame = try receiveFrame(connection: connection, timeout: 15)
            let requestPlain = try LanCrypto.openFrame(encKey: keys.encKey, macKey: keys.macKey, label: Data("req".utf8), frame: requestFrame)
            guard let request = try JSONSerialization.jsonObject(with: requestPlain) as? [String: Any] else { return }
            var response: [String: Any]
            do {
                guard listenerIsActive() else { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
                let result: [String: Any]
                if purpose == LanCrypto.purposePairClaim {
                    guard Set(request.keys) == Set(["device_id", "base_url"]), let deviceId = request["device_id"] as? String, let baseUrl = request["base_url"] as? String, let hash = credentialHash else { throw NSError(domain: "WebActogram", code: 41, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
                    result = try acceptPairing(codeHash: hash, joinerDeviceId: deviceId, joinerBaseUrl: baseUrl)
                } else {
                    let allowed = Set(["request_id", "timestamp", "payload", "pull_obs_offset", "pull_live_offset"])
                    guard let pair = pair, Set(request.keys).isSubset(of: allowed), let requestId = request["request_id"] as? String, let payload = request["payload"] as? [String: Any] else { throw NSError(domain: "WebActogram", code: 41, userInfo: [NSLocalizedDescriptionKey: "rejected"]) }
                    let timestampText = request["timestamp"].map { String(describing: $0) } ?? ""
                    let timestampUs = Int64(timestampText) ?? 0
                    let pullObs = try strictNonNegativeInt(request["pull_obs_offset"])
                    let pullLive = try strictNonNegativeInt(request["pull_live_offset"])
                    result = try receiveSyncPush(pairId: pair.pairId, pairToken: pair.pairToken, requestId: requestId, timestampUs: timestampUs, payload: payload, pullObs: pullObs, pullLive: pullLive)
                }
                response = ["ok": true, "result": result]
            } catch {
                let message = error.localizedDescription
                response = ["ok": false, "error": message == "replayed" ? "replayed" : (message == "unauthorized" ? "unauthorized" : "rejected")]
            }
            try sendBytes(LanCrypto.sealFrame(encKey: keys.encKey, macKey: keys.macKey, label: Data("resp".utf8), plaintext: try JSONSerialization.data(withJSONObject: response, options: [])), connection: connection, timeout: 15)
        } catch {
            // Fail closed: no plaintext response for malformed/unauthenticated connections.
        }
    }

    func joinInvite(inviterUrl: String, code: String) throws -> [String: Any] {
        try requireAttested()
        let normalizedInviter = try normalizeLanBaseUrl(inviterUrl)
        let normalizedCode = code.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard (4...32).contains(normalizedCode.count) else { throw NSError(domain: "WebActogram", code: 42, userInfo: [NSLocalizedDescriptionKey: "pairing URL and short code are required"]) }
        guard let ownBase = activeBaseUrl() else { throw NSError(domain: "WebActogram", code: 43, userInfo: [NSLocalizedDescriptionKey: "enable local-network sharing on this device too before joining a LAN invite"]) }
        let request: [String: Any] = ["device_id": store.localDeviceId, "base_url": ownBase]
        let data = try lanExchange(normalizedInviter, authKey: LanCrypto.pairAuthKey(normalizedCode), purpose: LanCrypto.purposePairClaim, credentialId: "", request: request, timeout: 5)
        guard let pairId = data["pair_id"] as? String, let token = data["pair_token"] as? String, let peerDeviceId = data["peer_device_id"] as? String, !pairId.isEmpty, !token.isEmpty, !peerDeviceId.isEmpty else { throw NSError(domain: "WebActogram", code: 44, userInfo: [NSLocalizedDescriptionKey: "malformed pairing response"]) }
        try store.addPair(PairRecord(pairId: pairId, peerDeviceId: peerDeviceId, peerBaseUrl: normalizedInviter, peerLabel: "Paired device " + String(peerDeviceId.suffix(4)), pairToken: token, createdUtcUs: store.nowUs(), lastSyncUtcUs: nil, lastSyncStatus: nil, lastImported: 0, lastExported: 0))
        return ["pair_id": pairId, "sync": try syncPeer(pairId: pairId)]
    }

    func syncPeer(pairId: String = "") throws -> [String: Any] {
        try requireAttested()
        let pairs = pairId.isEmpty ? store.listPairs() : (store.getPair(pairId).map { [$0] } ?? [])
        var results: [[String: Any]] = []
        for pair in pairs {
            let totals = store.localSyncTotals()
            var sendObs = 0, sendLive = 0, recvObs = 0, recvLive = 0
            var remoteObsTotal = -1, remoteLiveTotal = -1, importedCount = 0, exportedCount = 0
            var obsIns = 0, obsDup = 0, liveIns = 0, liveDup = 0, liveExt = 0
            var finalStatus = "ok"
            while true {
                let localPage: [String: Any]
                let reply: [String: Any]
                do {
                    localPage = store.localSyncPage(obsOffset: sendObs, liveOffset: sendLive)
                    let payload: [String: Any] = ["device_id": localPage["device_id"] ?? "", "observations": localPage["observations"] ?? [], "live_runs": localPage["live_runs"] ?? []]
                    var request: [String: Any] = ["request_id": LanCrypto.hex(LanCrypto.randomBytes(12)), "timestamp": String(store.nowUs()), "payload": payload]
                    if recvObs != 0 { request["pull_obs_offset"] = recvObs }
                    if recvLive != 0 { request["pull_live_offset"] = recvLive }
                    reply = try lanExchange(pair.peerBaseUrl, authKey: LanCrypto.syncAuthKey(pair.pairToken), purpose: LanCrypto.purposeSyncPush, credentialId: pair.pairId, request: request, timeout: 20)
                } catch {
                    let message = error.localizedDescription
                    finalStatus = message == "replayed" ? "replay_rejected" : (message == "unauthorized" ? "auth_rejected" : (message == "rejected" ? "peer_rejected" : "offline"))
                    break
                }
                guard let remotePayload = reply["payload"] as? [String: Any], remotePayload["device_id"] as? String == pair.peerDeviceId else { finalStatus = "peer_mismatch"; break }
                let imported: [String: Any]
                do { imported = try store.importSyncPayload(remotePayload, expectedPeerDeviceId: pair.peerDeviceId) } catch { finalStatus = "peer_rejected"; break }
                obsIns += imported["observations_inserted"] as? Int ?? 0; obsDup += imported["observations_duplicates"] as? Int ?? 0
                liveIns += imported["live_runs_inserted"] as? Int ?? 0; liveDup += imported["live_runs_duplicates"] as? Int ?? 0; liveExt += imported["live_runs_extended"] as? Int ?? 0
                importedCount += (imported["observations_inserted"] as? Int ?? 0) + (imported["live_runs_inserted"] as? Int ?? 0) + (imported["live_runs_extended"] as? Int ?? 0)
                let sentObs = (localPage["observations"] as? [[String: Any]] ?? []).count
                let sentLive = (localPage["live_runs"] as? [[String: Any]] ?? []).count
                let gotObs = (remotePayload["observations"] as? [[String: Any]] ?? []).count
                let gotLive = (remotePayload["live_runs"] as? [[String: Any]] ?? []).count
                sendObs += sentObs; sendLive += sentLive; recvObs += gotObs; recvLive += gotLive; exportedCount += sentObs + sentLive
                if let page = reply["page"] as? [String: Any] {
                    remoteObsTotal = page["obs_total"] as? Int ?? recvObs; remoteLiveTotal = page["live_total"] as? Int ?? recvLive
                } else {
                    remoteObsTotal = gotObs == 0 ? recvObs : max(max(remoteObsTotal, 0), recvObs)
                    remoteLiveTotal = gotLive == 0 ? recvLive : max(max(remoteLiveTotal, 0), recvLive)
                }
                let localDone = sendObs >= totals["observations"]! && sendLive >= totals["live_runs"]!
                let remoteDone = recvObs >= remoteObsTotal && recvLive >= remoteLiveTotal
                if localDone && remoteDone { break }
                if sentObs == 0 && sentLive == 0 && gotObs == 0 && gotLive == 0 { break }
            }
            try store.updatePairSync(pairId: pair.pairId, status: finalStatus, imported: importedCount, exported: exportedCount, atUs: store.nowUs())
            results.append(["pair_id": pair.pairId, "peer_label": pair.peerLabel, "status": finalStatus,
                            "error_code": finalStatus == "ok" ? NSNull() : finalStatus, "imported": importedCount, "exported": exportedCount,
                            "details": ["observations_inserted": obsIns, "observations_duplicates": obsDup, "live_runs_inserted": liveIns, "live_runs_duplicates": liveDup, "live_runs_extended": liveExt]])
        }
        return ["results": results, "pairs": publicPairs(), "paired_devices": store.deviceSummaries()]
    }

    func syncNow(pairId: String) throws -> [String: Any] { try syncPeer(pairId: pairId) }

    func publicPairs() -> [[String: Any]] {
        store.listPairs().map { pair in
            ["pair_id": pair.pairId, "peer_label": pair.peerLabel, "peer_device_id": pair.peerDeviceId, "peer_base_url": pair.peerBaseUrl,
             "last_sync_utc_ms": pair.lastSyncUtcUs.map { $0 / 1000 } ?? NSNull(), "last_sync_status": pair.lastSyncStatus ?? NSNull(),
             "last_imported": pair.lastImported, "last_exported": pair.lastExported]
        }
    }

    func augmentState(_ state: [String: Any]) -> [String: Any] {
        var root = state
        let lan = status()
        root["lan_share"] = lan; root["pairs"] = publicPairs(); root["paired_devices"] = store.deviceSummaries()
        let active = lan["active"] as? Bool ?? false
        root["pairing"] = ["loopback_only": !active, "lan_exposure": active, "transport_security": active ? security : "LAN sharing off; no plaintext mobile transport", "invite_ttl_seconds": 300, "lan_share": lan]
        var caps = root["capabilities"] as? [String: Any] ?? [:]; caps["lanSync"] = true; root["capabilities"] = caps
        return root
    }
}
