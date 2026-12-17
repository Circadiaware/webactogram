package org.webactogram.mobile;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.Semaphore;

/** Explicit session-only encrypted LAN pairing and bounded paginated sync for mobile clients. */
public final class MobileLanService {
    private static final int DEFAULT_TTL_SECONDS = 1800;
    private static final long PAIR_INVITE_TTL_US = 300L * 1_000_000L;
    private static final String PAIR_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    private static final String SECURITY = "X25519 ephemeral handshake authenticated by invite verifier or pair token; ChaCha20 + HMAC-SHA256 encrypted frames; no plaintext LAN transport";
    private static final String SCOPE = "session-only explicit opt-in; closes on expiry, Stop sharing or application exit";
    private final AndroidStore store;
    private final SecureRandom random = new SecureRandom();
    private final Object lock = new Object();
    private LanListener listener;

    public static final class LanRejectedException extends Exception {
        public LanRejectedException(String message) { super(message); }
    }
    private static final class LanAuthException extends Exception {
        LanAuthException(String message) { super(message); }
    }
    private static final class LanReplayException extends Exception {
        LanReplayException(String message) { super(message); }
    }

    public MobileLanService(AndroidStore store) {
        this.store = store;
    }

    private final class LanListener {
        final String host;
        final int port;
        final String baseUrl;
        final long startedUtcUs;
        final long expiresUtcUs;
        final int ttlSeconds;
        final ServerSocket serverSocket;
        final Set<Socket> connections = Collections.synchronizedSet(new HashSet<Socket>());
        final Thread thread;
        final Semaphore connectionSlots = new Semaphore(SyncRules.MAX_PREAUTH_CONNECTIONS);
        volatile boolean closed = false;

        LanListener(String host, int port, long startedUtcUs, long expiresUtcUs, int ttlSeconds, ServerSocket serverSocket) throws IOException {
            this.host = host;
            this.port = serverSocket.getLocalPort();
            this.baseUrl = "wa-lan://" + host + ":" + this.port;
            this.startedUtcUs = startedUtcUs;
            this.expiresUtcUs = expiresUtcUs;
            this.ttlSeconds = ttlSeconds;
            this.serverSocket = serverSocket;
            this.thread = new Thread(new Runnable() {
                public void run() { acceptLoop(); }
            }, "WebActogramLanListener");
            this.thread.setDaemon(true);
        }

        void start() { thread.start(); }

        void closeConnections() {
            List<Socket> active;
            synchronized (connections) { active = new ArrayList<>(connections); connections.clear(); }
            for (Socket socket : active) {
                try { socket.close(); } catch (IOException ignored) { }
            }
        }

        void close() {
            closed = true;
            try { serverSocket.close(); } catch (IOException ignored) { }
            closeConnections();
            try { thread.join(2000); } catch (InterruptedException exc) { Thread.currentThread().interrupt(); }
        }

        void acceptLoop() {
            while (!closed && store.nowUs() < expiresUtcUs) {
                Socket conn;
                try {
                    conn = serverSocket.accept();
                } catch (java.net.SocketTimeoutException exc) {
                    continue;
                } catch (IOException exc) {
                    break;
                }
                if (closed || store.nowUs() >= expiresUtcUs) {
                    try { conn.close(); } catch (IOException ignored) { }
                    break;
                }
                if (!connectionSlots.tryAcquire()) {
                    try { conn.close(); } catch (IOException ignored) { }
                    continue;
                }
                connections.add(conn);
                final Socket accepted = conn;
                Thread worker = new Thread(new Runnable() {
                    public void run() {
                        try { handleServerConnection(accepted); }
                        finally {
                            connections.remove(accepted);
                            try { accepted.close(); } catch (IOException ignored) { }
                            connectionSlots.release();
                        }
                    }
                }, "WebActogramLanConnection");
                worker.setDaemon(true);
                worker.start();
            }
            try { serverSocket.close(); } catch (IOException ignored) { }
            closeConnections();
        }
    }

    public static List<String> discoverLanHosts() {
        List<String> out = new ArrayList<>();
        try {
            Enumeration<NetworkInterface> ifaces = NetworkInterface.getNetworkInterfaces();
            if (ifaces == null) return out;
            while (ifaces.hasMoreElements()) {
                NetworkInterface iface = ifaces.nextElement();
                if (iface == null || !iface.isUp()) continue;
                Enumeration<InetAddress> addresses = iface.getInetAddresses();
                while (addresses.hasMoreElements()) {
                    InetAddress address = addresses.nextElement();
                    if (!(address instanceof Inet4Address)) continue;
                    if (address.isLoopbackAddress() || address.isAnyLocalAddress() || address.isMulticastAddress()) continue;
                    if (!(address.isSiteLocalAddress() || address.isLinkLocalAddress())) continue;
                    String text = address.getHostAddress();
                    if (SyncRules.isPrivateOrLinkLocalIpv4(text) && !out.contains(text)) out.add(text);
                }
            }
        } catch (Exception ignored) { }
        Collections.sort(out);
        return out;
    }

    public static String validateLanBaseUrl(String value) {
        if (value == null || value.length() > 200) throw new IllegalArgumentException("invalid local-network URL");
        String trimmed = value.trim();
        if (!trimmed.startsWith("wa-lan://")) throw new IllegalArgumentException("local-network URL must use the encrypted wa-lan:// scheme");
        String rest = trimmed.substring(9);
        if (rest.endsWith("/")) rest = rest.substring(0, rest.length() - 1);
        if (rest.length() == 0 || rest.contains("/") || rest.contains("?") || rest.contains("#") || rest.contains("@")) throw new IllegalArgumentException("local-network URL must be wa-lan://IP:PORT");
        int colon = rest.indexOf(':');
        if (colon <= 0 || rest.indexOf(':', colon + 1) != -1) throw new IllegalArgumentException("local-network URL must be wa-lan://IP:PORT");
        String host = rest.substring(0, colon);
        String portText = rest.substring(colon + 1);
        String canonicalHost = SyncRules.canonicalPrivateIpv4(host);
        if (canonicalHost == null) throw new IllegalArgumentException("local-network URL must be a private or link-local LAN address");
        int port;
        try { port = Integer.parseInt(portText); } catch (NumberFormatException exc) { throw new IllegalArgumentException("local-network URL must contain a port"); }
        if (port < 1 || port > 65535) throw new IllegalArgumentException("local-network URL must be wa-lan://IP:PORT");
        return "wa-lan://" + canonicalHost + ":" + port;
    }

    private static String[] parseLanUrl(String value) {
        String normalized = validateLanBaseUrl(value);
        String rest = normalized.substring(9);
        int colon = rest.indexOf(':');
        return new String[]{rest.substring(0, colon), rest.substring(colon + 1)};
    }

    private JSONArray hostsJson() {
        JSONArray arr = new JSONArray();
        for (String host : discoverLanHosts()) arr.put(host);
        return arr;
    }

    private JSONObject statusLocked() throws Exception {
        if (listener != null && store.nowUs() >= listener.expiresUtcUs) stopLocked();
        JSONObject out = new JSONObject();
        if (listener == null) {
            out.put("active", false);
            out.put("hosts", hostsJson());
            out.put("loopback_only", true);
            out.put("security", "LAN sharing off; no LAN listener is active");
            out.put("scope", "no network listener; mobile client remains local-only until explicit sharing is enabled");
            return out;
        }
        long now = store.nowUs();
        out.put("active", true);
        out.put("host", listener.host);
        out.put("port", listener.port);
        out.put("base_url", listener.baseUrl);
        JSONArray urls = new JSONArray();
        urls.put(listener.baseUrl);
        out.put("urls", urls);
        out.put("hosts", hostsJson());
        out.put("started_utc_us", listener.startedUtcUs);
        out.put("expires_utc_us", listener.expiresUtcUs);
        out.put("ttl_seconds", listener.ttlSeconds);
        out.put("remaining_seconds", Math.max(0L, (listener.expiresUtcUs - now) / 1_000_000L));
        out.put("loopback_only", false);
        out.put("security", SECURITY);
        out.put("scope", SCOPE);
        out.put("firewall_guidance", "If the OS firewall or local-network privacy prompt asks, allow WebActogram only on private/local networks. WebActogram never changes firewall rules; stop sharing before leaving a trusted network.");
        return out;
    }

    public JSONObject status() throws Exception {
        synchronized (lock) { return statusLocked(); }
    }

    private void stopLocked() {
        LanListener current = listener;
        listener = null;
        if (current != null) current.close();
    }

    public void shutdown() {
        synchronized (lock) { stopLocked(); }
    }

    private String activeBaseUrlLocked() throws Exception {
        if (listener != null && store.nowUs() >= listener.expiresUtcUs) stopLocked();
        return listener == null ? null : listener.baseUrl;
    }

    private void requireAttested() {
        if (!store.isAttested()) throw new IllegalStateException("sole-user attestation required before LAN sharing, pairing or sync");
    }

    public JSONObject enableLanShare(String hostValue, String ttlValue) throws Exception {
        requireAttested();
        int ttl = DEFAULT_TTL_SECONDS;
        if (ttlValue != null && ttlValue.trim().length() > 0) {
            try { ttl = Integer.parseInt(ttlValue.trim()); } catch (NumberFormatException exc) { throw new IllegalArgumentException("ttl_seconds must be an integer between 1 and 3600"); }
        }
        if (ttl < 1 || ttl > 3600) throw new IllegalArgumentException("ttl_seconds must be an integer between 1 and 3600");
        List<String> hosts = discoverLanHosts();
        if (hosts.isEmpty()) throw new IllegalArgumentException("no private local-network interface is available on this device");
        String chosen = (hostValue == null || hostValue.trim().length() == 0) ? hosts.get(0) : hostValue.trim();
        if (!hosts.contains(chosen)) throw new IllegalArgumentException("requested host is not a discovered private local-network interface");
        synchronized (lock) {
            long now = store.nowUs();
            if (listener != null && now < listener.expiresUtcUs) return statusLocked();
            stopLocked();
            int preferred = 0;
            try { preferred = Integer.parseInt(store.getSetting("lan_preferred_port", "0")); } catch (NumberFormatException ignored) { preferred = 0; }
            ServerSocket server = new ServerSocket();
            server.setReuseAddress(true);
            server.setSoTimeout(200);
            try {
                server.bind(new InetSocketAddress(InetAddress.getByName(chosen), preferred > 0 ? preferred : 0));
            } catch (IOException firstBind) {
                if (preferred > 0) {
                    try { server.close(); } catch (IOException ignored) { }
                    server = new ServerSocket();
                    server.setReuseAddress(true);
                    server.setSoTimeout(200);
                    server.bind(new InetSocketAddress(InetAddress.getByName(chosen), 0));
                } else { throw firstBind; }
            }
            long expires = now + (long) ttl * 1_000_000L;
            LanListener created = new LanListener(chosen, server.getLocalPort(), now, expires, ttl, server);
            listener = created;
            try {
                store.setSetting("lan_preferred_port", String.valueOf(created.port));
                created.start();
            } catch (RuntimeException exc) {
                listener = null;
                created.close();
                throw exc;
            }
            return statusLocked();
        }
    }

    public JSONObject disableLanShare() throws Exception {
        synchronized (lock) { stopLocked(); return statusLocked(); }
    }

    private static String randomHex(int bytes) { return LanCrypto.bytesToHex(LanCrypto.randomBytes(bytes)); }

    private String randomPairCode() {
        StringBuilder sb = new StringBuilder(16);
        for (int i = 0; i < 16; i++) sb.append(PAIR_CODE_ALPHABET.charAt(random.nextInt(PAIR_CODE_ALPHABET.length())));
        return sb.toString();
    }

    private static String lastFour(String value) {
        if (value == null) return "peer";
        return value.length() <= 4 ? value : value.substring(value.length() - 4);
    }

    public JSONObject createInvite() throws Exception {
        requireAttested();
        synchronized (lock) {
            String baseUrl = activeBaseUrlLocked();
            if (baseUrl == null) throw new IllegalStateException("enable local-network sharing for this session first");
            String code = randomPairCode();
            String codeHash = LanCrypto.bytesToHex(LanCrypto.sha256(LanCrypto.utf8(code)));
            long now = store.nowUs();
            long expires = now + PAIR_INVITE_TTL_US;
            store.createInvite(codeHash, expires, now);
            String payload = baseUrl + "/" + code;
            JSONObject out = new JSONObject();
            out.put("url", baseUrl);
            out.put("transport", "lan");
            out.put("security", "authenticated X25519 + ChaCha20/HMAC encrypted LAN transport");
            out.put("code", code);
            out.put("expires_utc_us", expires);
            out.put("ttl_seconds", 300);
            out.put("payload", payload);
            out.put("qr_svg", QrSvg.svg(payload));
            return out;
        }
    }

    private JSONObject acceptPairingByHash(String codeHash, String joinerDeviceId, String joinerBaseUrl) throws Exception {
        if (codeHash == null || codeHash.length() != 64) throw new IllegalArgumentException("invalid pairing verifier");
        if (joinerDeviceId == null || joinerDeviceId.length() > 64 || !joinerDeviceId.startsWith("dev_")) throw new IllegalArgumentException("invalid peer device identifier");
        String normalizedPeer = validateLanBaseUrl(joinerBaseUrl);
        if (joinerDeviceId.equals(store.deviceId())) throw new IllegalArgumentException("cannot pair a device with itself");
        long now = store.nowUs();
        if (!store.consumeInvite(codeHash, now)) throw new IllegalArgumentException("invalid, expired or used pairing code");
        String pairId = "pair_" + randomHex(8);
        String token = LanCrypto.base64UrlNoPadding(LanCrypto.randomBytes(32));
        String label = "Paired device " + lastFour(joinerDeviceId);
        store.addPair(pairId, joinerDeviceId, normalizedPeer, token, label, now);
        JSONObject result = new JSONObject();
        result.put("pair_id", pairId);
        result.put("pair_token", token);
        result.put("peer_device_id", store.deviceId());
        result.put("peer_label", label);
        return result;
    }

    public JSONObject joinInvite(String inviterUrl, String code) throws Exception {
        requireAttested();
        String normalizedInviter = validateLanBaseUrl(inviterUrl);
        if (code == null) throw new IllegalArgumentException("pairing URL and short code are required");
        String normalizedCode = code.trim().toUpperCase(Locale.US);
        if (normalizedCode.length() < 4 || normalizedCode.length() > 32) throw new IllegalArgumentException("pairing URL and short code are required");
        String ownBase;
        synchronized (lock) {
            ownBase = activeBaseUrlLocked();
            if (ownBase == null) throw new IllegalStateException("enable local-network sharing on this device too before joining a LAN invite");
        }
        JSONObject request = new JSONObject();
        request.put("device_id", store.deviceId());
        request.put("base_url", ownBase);
        JSONObject data;
        try {
            data = lanExchange(normalizedInviter, LanCrypto.pairAuthKey(normalizedCode), LanCrypto.PURPOSE_PAIR_CLAIM, "", request, 5000);
        } catch (LanRejectedException exc) {
            throw new IllegalArgumentException("pairing rejected: " + exc.getMessage());
        } catch (Exception exc) {
            throw new IllegalArgumentException("inviting device is offline or unreachable");
        }
        String pairId = data.optString("pair_id", "");
        String token = data.optString("pair_token", "");
        String peerDeviceId = data.optString("peer_device_id", "");
        if (!pairId.startsWith("pair_") || token.length() == 0 || peerDeviceId.length() == 0) throw new IllegalArgumentException("malformed pairing response");
        store.addPair(pairId, peerDeviceId, normalizedInviter, token, "Paired device " + lastFour(peerDeviceId), store.nowUs());
        JSONObject out = new JSONObject();
        out.put("pair_id", pairId);
        out.put("sync", syncPeer(pairId));
        return out;
    }

    private static byte[] readExact(InputStream input, int count) throws IOException {
        byte[] out = new byte[count];
        int offset = 0;
        while (offset < count) {
            int read = input.read(out, offset, count - offset);
            if (read < 0) throw new IOException("unexpected connection close");
            offset += read;
        }
        return out;
    }

    private static byte[] readFrame(InputStream input) throws IOException {
        byte[] header = readExact(input, 4);
        long length = ((long) (header[0] & 0xff) << 24) | ((long) (header[1] & 0xff) << 16) | ((long) (header[2] & 0xff) << 8) | (long) (header[3] & 0xff);
        if (length < 0 || length > LanCrypto.MAX_FRAME_BYTES) throw new IOException("frame too large");
        byte[] rest = readExact(input, 12 + 32 + (int) length);
        return LanCrypto.concat(header, rest);
    }

    private static JSONObject parseJsonObject(byte[] data) throws Exception {
        try { return new JSONObject(new String(data, StandardCharsets.UTF_8)); }
        catch (Exception exc) { throw new LanAuthException("invalid request encoding"); }
    }

    private JSONObject lanExchange(String baseUrl, byte[] authKey, int purpose, String credentialId, JSONObject request, int timeoutMs) throws Exception {
        String[] hostPort = parseLanUrl(baseUrl);
        Socket socket = new Socket();
        try {
            socket.connect(new InetSocketAddress(InetAddress.getByName(hostPort[0]), Integer.parseInt(hostPort[1])), timeoutMs);
            socket.setSoTimeout(timeoutMs);
            InputStream input = socket.getInputStream();
            OutputStream output = socket.getOutputStream();
            byte[] clientPrivate = LanCrypto.randomBytes(32);
            byte[] clientPublic = LanCrypto.x25519Public(clientPrivate);
            byte[] clientNonce = LanCrypto.randomBytes(16);
            output.write(LanCrypto.clientHello(purpose, credentialId, clientPublic, clientNonce, authKey));
            output.flush();
            byte[] serverHelloBytes = readExact(input, 86);
            LanCrypto.ServerHello parsed = LanCrypto.parseServerHello(serverHelloBytes, purpose, credentialId, clientPublic, clientNonce, authKey);
            byte[] shared = LanCrypto.x25519Shared(clientPrivate, parsed.serverPublic);
            LanCrypto.SessionKeys keys = LanCrypto.deriveSessionKeys(shared, parsed.transcript);
            byte[] requestBytes = request.toString().getBytes(StandardCharsets.UTF_8);
            output.write(LanCrypto.sealFrame(keys.encKey, keys.macKey, LanCrypto.utf8("req"), requestBytes));
            output.flush();
            byte[] responseFrame = readFrame(input);
            byte[] plain = LanCrypto.openFrame(keys.encKey, keys.macKey, LanCrypto.utf8("resp"), responseFrame);
            JSONObject response = parseJsonObject(plain);
            if (!response.optBoolean("ok", false)) throw new LanRejectedException(response.optString("error", "rejected"));
            return response.optJSONObject("result");
        } finally {
            try { socket.close(); } catch (IOException ignored) { }
        }
    }

    private static boolean hasExactKeys(JSONObject obj, String... allowed) throws Exception {
        if (obj.length() != allowed.length) return false;
        for (String key : allowed) if (!obj.has(key)) return false;
        return true;
    }

    private JSONObject receiveSyncPush(String pairId, String pairToken, String requestId, String timestampText, JSONObject payload, int pullObs, int pullLive) throws Exception {
        if (pairId == null || pairToken == null) throw new LanAuthException("missing pairing credentials");
        JSONObject pair = store.getPair(pairId);
        if (pair == null || !LanCrypto.constantTimeEquals(LanCrypto.utf8(pairToken), LanCrypto.utf8(pair.getString("pair_token")))) {
            throw new LanAuthException("invalid pairing credentials");
        }
        if (!SyncRules.isValidRequestId(requestId)) throw new LanAuthException("invalid request identifier");
        long timestamp;
        try { timestamp = Long.parseLong(String.valueOf(timestampText)); } catch (Exception exc) { throw new LanAuthException("invalid request timestamp"); }
        long now = store.nowUs();
        if (!SyncRules.isFreshRequestTimestamp(timestamp, now)) throw new LanAuthException("stale request timestamp");
        if (!store.rememberRequest(pairId, requestId, now, 7200_000_000L)) throw new LanReplayException("replayed sync request");
        JSONObject imported = store.importSyncPayload(payload, pair.getString("peer_device_id"));
        JSONObject localPage = store.localSyncPage(pullObs, pullLive);
        JSONObject pagePayload = new JSONObject();
        pagePayload.put("device_id", localPage.getString("device_id"));
        pagePayload.put("observations", localPage.getJSONArray("observations"));
        pagePayload.put("live_runs", localPage.getJSONArray("live_runs"));
        int exported = pagePayload.getJSONArray("observations").length() + pagePayload.getJSONArray("live_runs").length();
        int importedDelta = imported.optInt("observations_inserted", 0) + imported.optInt("live_runs_inserted", 0) + imported.optInt("live_runs_extended", 0);
        store.updatePairSync(pairId, "ok", importedDelta, exported, now);
        JSONObject result = new JSONObject();
        result.put("device_id", store.deviceId());
        result.put("imported", imported);
        result.put("payload", pagePayload);
        result.put("page", localPage.getJSONObject("page"));
        return result;
    }

    private void handleServerConnection(Socket conn) {
        try {
            conn.setSoTimeout(10000);
            InputStream input = conn.getInputStream();
            OutputStream output = conn.getOutputStream();
            byte[] head = readExact(input, 8);
            if (!(head[0] == 'W' && head[1] == 'A' && head[2] == 'L' && head[3] == 'A' && head[4] == 'N' && head[5] == '1')) return;
            int purpose = head[6] & 0xff;
            int idLength = head[7] & 0xff;
            if (idLength > 200 || (purpose != LanCrypto.PURPOSE_PAIR_CLAIM && purpose != LanCrypto.PURPOSE_SYNC_PUSH)) return;
            byte[] rest = readExact(input, idLength + 32 + 16);
            byte[] clientMac = readExact(input, 32);
            byte[] clientHelloBytes = LanCrypto.concat(head, rest, clientMac);
            LanCrypto.ClientHello hello = LanCrypto.parseClientHello(clientHelloBytes);
            byte[] authKey = null;
            String codeHash = null;
            JSONObject pair = null;
            if (hello.purpose == LanCrypto.PURPOSE_SYNC_PUSH) {
                pair = store.getPair(hello.credentialId);
                if (pair != null) {
                    byte[] key = LanCrypto.syncAuthKey(pair.getString("pair_token"));
                    byte[] expected = LanCrypto.hmacSha256(key, LanCrypto.concat(LanCrypto.utf8("client"), hello.prefix));
                    if (LanCrypto.constantTimeEquals(expected, hello.mac)) authKey = key;
                }
            } else if (hello.purpose == LanCrypto.PURPOSE_PAIR_CLAIM) {
                long now = store.nowUs();
                for (String candidateHash : store.activeInviteHashes(now)) {
                    byte[] key;
                    try { key = LanCrypto.hexToBytes(candidateHash); } catch (IllegalArgumentException exc) { continue; }
                    byte[] expected = LanCrypto.hmacSha256(key, LanCrypto.concat(LanCrypto.utf8("client"), hello.prefix));
                    if (LanCrypto.constantTimeEquals(expected, hello.mac)) { authKey = key; codeHash = candidateHash; break; }
                }
            }
            if (authKey == null) return;
            synchronized (lock) {
                if (listener == null || store.nowUs() >= listener.expiresUtcUs) return;
            }
            byte[] serverPrivate = LanCrypto.randomBytes(32);
            byte[] serverPublic = LanCrypto.x25519Public(serverPrivate);
            byte[] serverNonce = LanCrypto.randomBytes(16);
            output.write(LanCrypto.serverHello(purpose, hello.credentialId, hello.clientPublic, hello.clientNonce, serverPublic, serverNonce, authKey));
            output.flush();
            byte[] shared = LanCrypto.x25519Shared(serverPrivate, hello.clientPublic);
            byte[] transcript = LanCrypto.handshakeTranscript(purpose, hello.credentialId, hello.clientPublic, hello.clientNonce, serverPublic, serverNonce);
            LanCrypto.SessionKeys keys = LanCrypto.deriveSessionKeys(shared, transcript);
            byte[] requestFrame = readFrame(input);
            byte[] plain = LanCrypto.openFrame(keys.encKey, keys.macKey, LanCrypto.utf8("req"), requestFrame);
            JSONObject request = parseJsonObject(plain);
            JSONObject response = new JSONObject();
            try {
                synchronized (lock) {
                    if (listener == null || store.nowUs() >= listener.expiresUtcUs) throw new LanAuthException("sharing stopped before response");
                }
                JSONObject result;
                if (purpose == LanCrypto.PURPOSE_PAIR_CLAIM) {
                    if (!hasExactKeys(request, "device_id", "base_url")) throw new IllegalArgumentException("pairing request fields not allowlisted");
                    result = acceptPairingByHash(codeHash, request.getString("device_id"), request.getString("base_url"));
                } else {
                    String requestId = request.optString("request_id", null);
                    if (requestId == null || !request.has("timestamp") || !request.has("payload")) throw new IllegalArgumentException("sync request fields not allowlisted");
                    java.util.Iterator<String> keysIt = request.keys();
                    while (keysIt.hasNext()) {
                        String key = keysIt.next();
                        if (!"request_id".equals(key) && !"timestamp".equals(key) && !"payload".equals(key) && !"pull_obs_offset".equals(key) && !"pull_live_offset".equals(key)) throw new IllegalArgumentException("sync request fields not allowlisted");
                    }
                    int pullObs = request.has("pull_obs_offset") ? request.getInt("pull_obs_offset") : 0;
                    int pullLive = request.has("pull_live_offset") ? request.getInt("pull_live_offset") : 0;
                    if (pullObs < 0 || pullLive < 0) throw new IllegalArgumentException("sync pull offsets must be non-negative");
                    Object payloadValue = request.get("payload");
                    if (!(payloadValue instanceof JSONObject)) throw new IllegalArgumentException("sync payload must be an object");
                    String timestampText = String.valueOf(request.get("timestamp"));
                    result = receiveSyncPush(pair.getString("pair_id"), pair.getString("pair_token"), requestId, timestampText, (JSONObject) payloadValue, pullObs, pullLive);
                }
                response.put("ok", true);
                response.put("result", result);
            } catch (LanReplayException exc) {
                response.put("ok", false);
                response.put("error", "replayed");
            } catch (LanAuthException exc) {
                response.put("ok", false);
                response.put("error", "unauthorized");
            } catch (Exception exc) {
                response.put("ok", false);
                response.put("error", "rejected");
            }
            output.write(LanCrypto.sealFrame(keys.encKey, keys.macKey, LanCrypto.utf8("resp"), response.toString().getBytes(StandardCharsets.UTF_8)));
            output.flush();
        } catch (Exception ignored) {
            // Fail closed: malformed/unauthenticated connections receive no plaintext response.
        }
    }

    public JSONObject syncPeer(String pairId) throws Exception {
        requireAttested();
        List<JSONObject> pairs;
        if (pairId == null || pairId.trim().length() == 0) {
            pairs = store.listPairs();
        } else {
            JSONObject pair = store.getPair(pairId);
            if (pair == null) throw new IllegalArgumentException("unknown pair");
            pairs = new ArrayList<>();
            pairs.add(pair);
        }
        JSONArray results = new JSONArray();
        for (JSONObject pair : pairs) {
            JSONObject totals = store.localSyncTotals();
            long localObsTotal = totals.getLong("observations");
            long localLiveTotal = totals.getLong("live_runs");
            int sendObs = 0, sendLive = 0, recvObs = 0, recvLive = 0;
            long remoteObsTotal = -1, remoteLiveTotal = -1;
            int importedCount = 0, exportedCount = 0;
            int obsIns = 0, obsDup = 0, liveIns = 0, liveDup = 0, liveExt = 0;
            String finalStatus = "ok";
            String failureDetail = "";
            while (true) {
                JSONObject localPage;
                JSONObject reply;
                try {
                    localPage = store.localSyncPage(sendObs, sendLive);
                    JSONObject pagePayload = new JSONObject();
                    pagePayload.put("device_id", localPage.getString("device_id"));
                    pagePayload.put("observations", localPage.getJSONArray("observations"));
                    pagePayload.put("live_runs", localPage.getJSONArray("live_runs"));
                    JSONObject request = new JSONObject();
                    request.put("request_id", randomHex(12));
                    request.put("timestamp", String.valueOf(store.nowUs()));
                    request.put("payload", pagePayload);
                    if (recvObs != 0) request.put("pull_obs_offset", recvObs);
                    if (recvLive != 0) request.put("pull_live_offset", recvLive);
                    reply = lanExchange(pair.getString("peer_base_url"), LanCrypto.syncAuthKey(pair.getString("pair_token")), LanCrypto.PURPOSE_SYNC_PUSH, pair.getString("pair_id"), request, 20000);
                } catch (LanRejectedException exc) {
                    String error = exc.getMessage();
                    finalStatus = "replayed".equals(error) ? "replay_rejected" : ("unauthorized".equals(error) ? "auth_rejected" : "peer_rejected");
                    break;
                } catch (Exception exc) {
                    finalStatus = "offline";
                    failureDetail = describeSyncFailure(exc);
                    break;
                }
                JSONObject remotePayload = reply == null ? null : reply.optJSONObject("payload");
                if (remotePayload == null || !pair.getString("peer_device_id").equals(remotePayload.optString("device_id", ""))) {
                    finalStatus = "peer_mismatch";
                    break;
                }
                JSONObject imported;
                try {
                    imported = store.importSyncPayload(remotePayload, pair.getString("peer_device_id"));
                } catch (IllegalArgumentException exc) {
                    finalStatus = "peer_rejected";
                    break;
                }
                obsIns += imported.optInt("observations_inserted", 0);
                obsDup += imported.optInt("observations_duplicates", 0);
                liveIns += imported.optInt("live_runs_inserted", 0);
                liveDup += imported.optInt("live_runs_duplicates", 0);
                liveExt += imported.optInt("live_runs_extended", 0);
                importedCount += imported.optInt("observations_inserted", 0) + imported.optInt("live_runs_inserted", 0) + imported.optInt("live_runs_extended", 0);
                int sentObs = localPage.getJSONArray("observations").length();
                int sentLive = localPage.getJSONArray("live_runs").length();
                JSONArray gotObsArray = remotePayload.optJSONArray("observations");
                JSONArray gotLiveArray = remotePayload.optJSONArray("live_runs");
                int gotObs = gotObsArray == null ? 0 : gotObsArray.length();
                int gotLive = gotLiveArray == null ? 0 : gotLiveArray.length();
                sendObs += sentObs;
                sendLive += sentLive;
                recvObs += gotObs;
                recvLive += gotLive;
                exportedCount += sentObs + sentLive;
                JSONObject pageInfo = reply.optJSONObject("page");
                if (pageInfo != null) {
                    remoteObsTotal = pageInfo.optLong("obs_total", recvObs);
                    remoteLiveTotal = pageInfo.optLong("live_total", recvLive);
                } else {
                    remoteObsTotal = gotObs == 0 ? recvObs : Math.max(remoteObsTotal < 0 ? 0 : remoteObsTotal, recvObs);
                    remoteLiveTotal = gotLive == 0 ? recvLive : Math.max(remoteLiveTotal < 0 ? 0 : remoteLiveTotal, recvLive);
                }
                boolean localDone = sendObs >= localObsTotal && sendLive >= localLiveTotal;
                boolean remoteDone = recvObs >= remoteObsTotal && recvLive >= remoteLiveTotal;
                if (localDone && remoteDone) break;
                if (sentObs == 0 && sentLive == 0 && gotObs == 0 && gotLive == 0) break;
            }
            store.updatePairSync(pair.getString("pair_id"), finalStatus, importedCount, exportedCount, store.nowUs());
            JSONObject result = new JSONObject();
            result.put("pair_id", pair.getString("pair_id"));
            result.put("peer_label", pair.getString("peer_label"));
            result.put("status", finalStatus);
            result.put("error_code", "ok".equals(finalStatus) ? JSONObject.NULL : finalStatus);
            result.put("imported", importedCount);
            result.put("exported", exportedCount);
            JSONObject details = new JSONObject();
            details.put("observations_inserted", obsIns);
            details.put("observations_duplicates", obsDup);
            details.put("live_runs_inserted", liveIns);
            details.put("live_runs_duplicates", liveDup);
            details.put("live_runs_extended", liveExt);
            if (!failureDetail.isEmpty()) details.put("failure", failureDetail);
            result.put("details", details);
            results.put(result);
        }
        JSONObject out = new JSONObject();
        out.put("results", results);
        out.put("pairs", publicPairs());
        out.put("paired_devices", store.deviceSummaries());
        return out;
    }

    /**
     * Maps sync transport/response exceptions to a small privacy-safe diagnostic code for the local UI
     * and runtime harness. Messages, tokens, addresses, payload fields and stack traces are never returned.
     */
    private static String describeSyncFailure(Throwable exc) {
        if (exc == null) return "unknown";
        if (exc instanceof java.net.SocketTimeoutException) return "timeout";
        if (exc instanceof java.net.ConnectException) return "connect_failed";
        if (exc instanceof java.net.SocketException) return "socket_error";
        if (exc instanceof java.io.EOFException) return "unexpected_close";
        if (exc instanceof java.io.IOException) {
            String message = exc.getMessage();
            if ("unexpected connection close".equals(message)) return "unexpected_close";
            if ("frame too large".equals(message)) return "frame_too_large";
            return "io_error";
        }
        if (exc instanceof org.json.JSONException) return "invalid_json";
        if (exc instanceof LanCrypto.CryptoError) {
            String message = exc.getMessage();
            if ("truncated frame".equals(message)) return "truncated_frame";
            if ("invalid frame length".equals(message)) return "invalid_frame_length";
            if ("frame authentication failed".equals(message)) return "frame_auth_failed";
            return "crypto_error";
        }
        if (exc instanceof LanAuthException) return "response_encoding";
        if (exc instanceof IllegalArgumentException) return "invalid_sync_value";
        String simple = exc.getClass().getSimpleName().toLowerCase(Locale.US).replaceAll("[^a-z0-9_]", "");
        return simple.isEmpty() ? "exception" : "exception_" + simple;
    }

    public JSONObject syncNow(String pairId) throws Exception {
        return syncPeer(pairId == null ? "" : pairId.trim());
    }

    public JSONArray publicPairs() throws Exception {
        JSONArray arr = new JSONArray();
        for (JSONObject pair : store.listPairs()) {
            JSONObject p = new JSONObject();
            p.put("pair_id", pair.getString("pair_id"));
            p.put("peer_label", pair.getString("peer_label"));
            p.put("peer_device_id", pair.getString("peer_device_id"));
            p.put("peer_base_url", pair.getString("peer_base_url"));
            Object last = pair.get("last_sync_utc_us");
            if (last == null || last == JSONObject.NULL) p.put("last_sync_utc_ms", JSONObject.NULL);
            else p.put("last_sync_utc_ms", ((Number) last).longValue() / 1000L);
            p.put("last_sync_status", pair.get("last_sync_status"));
            p.put("last_imported", pair.getInt("last_imported"));
            p.put("last_exported", pair.getInt("last_exported"));
            arr.put(p);
        }
        return arr;
    }

    public JSONObject augmentState(JSONObject root) throws Exception {
        JSONObject lan = status();
        root.put("lan_share", lan);
        root.put("pairs", publicPairs());
        root.put("paired_devices", store.deviceSummaries());
        JSONObject pairing = new JSONObject();
        boolean active = lan.optBoolean("active", false);
        pairing.put("loopback_only", !active);
        pairing.put("lan_exposure", active);
        pairing.put("transport_security", active ? lan.optString("security") : "LAN sharing off; no plaintext mobile transport");
        pairing.put("invite_ttl_seconds", 300);
        pairing.put("lan_share", lan);
        root.put("pairing", pairing);
        JSONObject caps = root.optJSONObject("capabilities");
        if (caps == null) { caps = new JSONObject(); root.put("capabilities", caps); }
        caps.put("lanSync", true);
        return root;
    }
}
