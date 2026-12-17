package org.webactogram.mobile;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Pure JVM contract test for mobile crypto vectors, Python-compatible handshakes/frames and QR output. */
public final class MobileLanContractTest {
    private static int checks = 0;

    private static void check(boolean condition, String label) {
        if (!condition) throw new AssertionError("FAILED: " + label);
        checks++;
        System.out.println("PASS " + label);
    }

    private static byte[] bytes(int... values) {
        byte[] out = new byte[values.length];
        for (int i = 0; i < values.length; i++) out[i] = (byte) values[i];
        return out;
    }

    public static void main(String[] args) throws Exception {
        byte[] alicePriv = LanCrypto.hexToBytes("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a");
        byte[] alicePub = LanCrypto.hexToBytes("8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a");
        byte[] bobPriv = LanCrypto.hexToBytes("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb");
        byte[] bobPub = LanCrypto.hexToBytes("de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f");
        byte[] sharedExpected = LanCrypto.hexToBytes("4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742");
        check(Arrays.equals(LanCrypto.x25519Public(alicePriv), alicePub), "RFC 7748 Alice public key");
        check(Arrays.equals(LanCrypto.x25519Public(bobPriv), bobPub), "RFC 7748 Bob public key");
        check(Arrays.equals(LanCrypto.x25519Shared(alicePriv, bobPub), sharedExpected), "RFC 7748 Alice shared secret");
        check(Arrays.equals(LanCrypto.x25519Shared(bobPriv, alicePub), sharedExpected), "RFC 7748 Bob shared secret");

        byte[] key = new byte[32];
        for (int i = 0; i < 32; i++) key[i] = (byte) i;
        byte[] nonce16 = new byte[16];
        for (int i = 0; i < 16; i++) nonce16[i] = (byte) i;
        byte[] plaintext = LanCrypto.utf8("webactogram lan test known vector");
        int counter = (nonce16[0] & 0xff) | ((nonce16[1] & 0xff) << 8) | ((nonce16[2] & 0xff) << 16) | ((nonce16[3] & 0xff) << 24);
        byte[] chacha = LanCrypto.chacha20Xor(key, Arrays.copyOfRange(nonce16, 4, 16), counter, plaintext);
        check("c13e12c6758ee8e80f017bc6b438a43732fa7c55bd11b91e80e203a0d082f98c10".equals(LanCrypto.bytesToHex(chacha)), "desktop ChaCha20 known vector");

        byte[] hkdfA = LanCrypto.hkdfSha256(LanCrypto.utf8("ikm"), LanCrypto.utf8("salt"), LanCrypto.utf8("info"), 64);
        check(hkdfA.length == 64 && Arrays.equals(hkdfA, LanCrypto.hkdfSha256(LanCrypto.utf8("ikm"), LanCrypto.utf8("salt"), LanCrypto.utf8("info"), 64)), "HKDF-SHA256 deterministic 64-byte output");
        check(!Arrays.equals(LanCrypto.pairAuthKey("ABCD2345EFGH6789"), LanCrypto.syncAuthKey("ABCD2345EFGH6789")), "pair and sync auth domains differ");

        byte[] code = LanCrypto.utf8("ABCD2345EFGH6789");
        byte[] authKey = LanCrypto.pairAuthKey("ABCD2345EFGH6789");
        byte[] clientNonce = LanCrypto.hexToBytes("00112233445566778899aabbccddeeff");
        byte[] serverNonce = LanCrypto.hexToBytes("ffeeddccbbaa99887766554433221100");
        byte[] hello = LanCrypto.clientHello(LanCrypto.PURPOSE_PAIR_CLAIM, "", alicePub, clientNonce, authKey);
        LanCrypto.ClientHello parsedHello = LanCrypto.parseClientHello(hello);
        check(parsedHello.purpose == LanCrypto.PURPOSE_PAIR_CLAIM, "client hello purpose parsed");
        check(parsedHello.credentialId.length() == 0, "empty pairing credential id parsed");
        check(Arrays.equals(parsedHello.clientPublic, alicePub), "client hello public key parsed");
        check(Arrays.equals(parsedHello.clientNonce, clientNonce), "client hello nonce parsed");
        byte[] serverHello = LanCrypto.serverHello(LanCrypto.PURPOSE_PAIR_CLAIM, "", alicePub, clientNonce, bobPub, serverNonce, authKey);
        LanCrypto.ServerHello parsedServer = LanCrypto.parseServerHello(serverHello, LanCrypto.PURPOSE_PAIR_CLAIM, "", alicePub, clientNonce, authKey);
        check(Arrays.equals(parsedServer.serverPublic, bobPub), "server hello public key parsed");
        check(Arrays.equals(parsedServer.serverNonce, serverNonce), "server hello nonce parsed");
        byte[] transcript = LanCrypto.handshakeTranscript(LanCrypto.PURPOSE_PAIR_CLAIM, "", alicePub, clientNonce, bobPub, serverNonce);
        check(Arrays.equals(transcript, parsedServer.transcript), "handshake transcript matches server parser");
        LanCrypto.SessionKeys session = LanCrypto.deriveSessionKeys(sharedExpected, transcript);
        check(session.encKey.length == 32 && session.macKey.length == 32 && !Arrays.equals(session.encKey, session.macKey), "session keys derived separately");

        byte[] frameNonce = LanCrypto.hexToBytes("a1a2a3a4a5a6a7a8a9aaabac");
        byte[] payload = LanCrypto.utf8("synthetic wa-lan frame payload");
        byte[] label = LanCrypto.utf8("req");
        byte[] frame = LanCrypto.sealFrameWithNonce(session.encKey, session.macKey, label, frameNonce, payload);
        check(Arrays.equals(LanCrypto.openFrame(session.encKey, session.macKey, label, frame), payload), "authenticated frame roundtrip");
        boolean tamperRejected = false;
        byte[] tampered = Arrays.copyOf(frame, frame.length);
        tampered[tampered.length - 1] ^= 1;
        try { LanCrypto.openFrame(session.encKey, session.macKey, label, tampered); } catch (LanCrypto.CryptoError exc) { tamperRejected = true; }
        check(tamperRejected, "tampered frame rejected");
        boolean labelRejected = false;
        try { LanCrypto.openFrame(session.encKey, session.macKey, LanCrypto.utf8("resp"), frame); } catch (LanCrypto.CryptoError exc) { labelRejected = true; }
        check(labelRejected, "wrong frame label rejected");
        boolean keyRejected = false;
        try { LanCrypto.openFrame(session.encKey, LanCrypto.sha256(LanCrypto.utf8("other")), label, frame); } catch (LanCrypto.CryptoError exc) { keyRejected = true; }
        check(keyRejected, "wrong frame MAC key rejected");
        boolean lowOrderRejected = false;
        try { LanCrypto.x25519Shared(alicePriv, new byte[32]); } catch (LanCrypto.CryptoError exc) { lowOrderRejected = true; }
        check(lowOrderRejected, "low-order X25519 public key rejected");

        String encodedToken = LanCrypto.base64UrlNoPadding(LanCrypto.randomBytes(32));
        check(encodedToken.length() == 43 && !encodedToken.contains("=") && !encodedToken.contains("+") && !encodedToken.contains("/"), "pair token base64url has 43 chars without padding");

        String qrPayload = "wa-lan://192.168.1.20:5000/ABCD2345EFGH6789";
        String qr = QrSvg.svg(qrPayload);
        check(qr.startsWith("<svg ") && qr.endsWith("</svg>"), "QR SVG is standalone SVG document");
        check(!qr.contains("<script") && !qr.contains("href=") && !qr.contains("https://") && !qr.contains("onload"), "QR SVG is inert without scripts or external links");
        check(qr.equals(QrSvg.svg(qrPayload)), "QR SVG is deterministic");
        boolean qrTooLong = false;
        try { QrSvg.svg("wa-lan://192.168.1.20:5000/" + "A".repeat(40)); } catch (IllegalArgumentException exc) { qrTooLong = true; }
        check(qrTooLong, "QR payload beyond version 3-L capacity rejected");

        long nowUs = 1_797_500_000_000_000L;
        check(SyncRules.isFreshRequestTimestamp(nowUs, nowUs), "fresh request timestamp at now accepted");
        check(SyncRules.isFreshRequestTimestamp(nowUs - 300_000_000L, nowUs), "fresh request at skew boundary accepted");
        check(SyncRules.isFreshRequestTimestamp(nowUs + 300_000_000L, nowUs), "fresh request at future skew boundary accepted");
        check(!SyncRules.isFreshRequestTimestamp(nowUs - 300_000_001L, nowUs), "stale request timestamp rejected");
        check(!SyncRules.isFreshRequestTimestamp(nowUs + 300_000_001L, nowUs), "future request timestamp rejected");
        check(!SyncRules.isFreshRequestTimestamp(Long.MIN_VALUE, nowUs), "extreme min timestamp cannot overflow freshness check");
        check(!SyncRules.isFreshRequestTimestamp(Long.MAX_VALUE, nowUs), "extreme max timestamp rejected by freshness check");
        check(SyncRules.isValidUtcTimestampUs(nowUs - 1_000_000L, nowUs), "past UTC microsecond timestamp accepted");
        check(!SyncRules.isValidUtcTimestampUs(0L, nowUs), "zero UTC timestamp rejected");
        check(!SyncRules.isValidUtcTimestampUs(nowUs + SyncRules.FUTURE_SLACK_US + 1L, nowUs), "far-future UTC timestamp rejected");
        check(SyncRules.isValidRequestId("0123456789abcdef01234567"), "lowercase hex request id accepted");
        check(!SyncRules.isValidRequestId("0123456789ABCDEF01234567"), "uppercase request id rejected");
        check(!SyncRules.isValidRequestId("short"), "short request id rejected");
        check(SyncRules.isValidOffset(-720L) && SyncRules.isValidOffset(840L), "offset boundaries accepted");
        check(!SyncRules.isValidOffset(-721L) && !SyncRules.isValidOffset(841L), "out-of-range offset rejected");
        check(SyncRules.isValidCadence(1L) && SyncRules.isValidCadence(3600L) && !SyncRules.isValidCadence(0L), "cadence bounds enforced");
        check(SyncRules.isValidEvidenceKind("indirect_history") && SyncRules.isValidEvidenceKind("direct_input") && !SyncRules.isValidEvidenceKind("title"), "evidence kind allowlist enforced");
        check(SyncRules.isValidLiveState("direct_input") && SyncRules.isValidLiveState("monitored_quiet") && SyncRules.isValidLiveState("unavailable") && !SyncRules.isValidLiveState("other"), "live state allowlist enforced");
        check("192.168.1.20".equals(SyncRules.canonicalPrivateIpv4("192.168.1.20")), "canonical private IPv4 accepted");
        check("10.0.2.15".equals(SyncRules.canonicalPrivateIpv4("10.0.2.15")), "emulator private IPv4 accepted");
        check(SyncRules.canonicalPrivateIpv4("010.0.0.1") == null, "leading-zero IPv4 rejected");
        check(SyncRules.canonicalPrivateIpv4("192.168.001.1") == null, "leading-zero last octet rejected");
        check(SyncRules.canonicalPrivateIpv4("+192.168.1.1") == null, "signed IPv4 rejected");
        check(SyncRules.canonicalPrivateIpv4("127.0.0.1") == null, "loopback IPv4 rejected");
        check(SyncRules.canonicalPrivateIpv4("8.8.8.8") == null, "public IPv4 rejected");
        check(SyncRules.decideLiveRunMerge(false, "", 0, 0, true, 0, 0, "direct_input", 60, 300, true, 0, 1) == SyncRules.LiveRunMerge.INSERT, "live run insert decision");
        check(SyncRules.decideLiveRunMerge(true, "direct_input", 60, 300, true, 0, 1, "direct_input", 60, 300, true, 0, 3) == SyncRules.LiveRunMerge.EXTEND, "live run monotonic extend decision");
        check(SyncRules.decideLiveRunMerge(true, "direct_input", 60, 300, true, 0, 3, "direct_input", 60, 300, true, 0, 2) == SyncRules.LiveRunMerge.DUPLICATE, "live run stale duplicate decision");
        check(SyncRules.decideLiveRunMerge(true, "direct_input", 60, 300, true, 0, 1, "monitored_quiet", 60, 300, true, 0, 2) == SyncRules.LiveRunMerge.CONFLICT, "live run immutable attribute conflict decision");
        check(SyncRules.uiSourceKey("dev_remote", "android:usage:user_interaction", "dev_local").contains("dev_remote"), "synced source UI key namespaces remote device provenance");

        System.out.println("VECTOR code=" + new String(code, StandardCharsets.UTF_8));
        System.out.println("VECTOR client_hello=" + LanCrypto.bytesToHex(hello));
        System.out.println("VECTOR server_hello=" + LanCrypto.bytesToHex(serverHello));
        System.out.println("VECTOR enc_key=" + LanCrypto.bytesToHex(session.encKey));
        System.out.println("VECTOR mac_key=" + LanCrypto.bytesToHex(session.macKey));
        System.out.println("VECTOR frame=" + LanCrypto.bytesToHex(frame));
        System.out.println("VECTOR qr_sha256=" + LanCrypto.bytesToHex(LanCrypto.sha256(qr.getBytes(StandardCharsets.UTF_8))));
        System.out.println("CHECKS " + checks);
    }
}
