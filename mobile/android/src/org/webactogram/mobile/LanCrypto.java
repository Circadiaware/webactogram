package org.webactogram.mobile;

import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** Pure-Java port of the desktop wa-lan v1 crypto: X25519, ChaCha20, HMAC-SHA256, HKDF and authenticated frames. */
public final class LanCrypto {
    public static final int PURPOSE_PAIR_CLAIM = 1;
    public static final int PURPOSE_SYNC_PUSH = 2;
    public static final int MAX_FRAME_BYTES = 2 * 1024 * 1024;
    private static final byte[] MAGIC = ascii("WALAN1");
    private static final BigInteger P = BigInteger.ONE.shiftLeft(255).subtract(BigInteger.valueOf(19));
    private static final BigInteger A24 = BigInteger.valueOf(121665);
    private static final SecureRandom RANDOM = new SecureRandom();

    private LanCrypto() {}

    public static final class CryptoError extends Exception {
        public CryptoError(String message) { super(message); }
    }

    public static final class ClientHello {
        public final int purpose;
        public final String credentialId;
        public final byte[] clientPublic;
        public final byte[] clientNonce;
        public final byte[] prefix;
        public final byte[] mac;

        ClientHello(int purpose, String credentialId, byte[] clientPublic, byte[] clientNonce, byte[] prefix, byte[] mac) {
            this.purpose = purpose;
            this.credentialId = credentialId;
            this.clientPublic = clientPublic;
            this.clientNonce = clientNonce;
            this.prefix = prefix;
            this.mac = mac;
        }
    }

    public static final class ServerHello {
        public final byte[] serverPublic;
        public final byte[] serverNonce;
        public final byte[] transcript;

        ServerHello(byte[] serverPublic, byte[] serverNonce, byte[] transcript) {
            this.serverPublic = serverPublic;
            this.serverNonce = serverNonce;
            this.transcript = transcript;
        }
    }

    public static final class SessionKeys {
        public final byte[] encKey;
        public final byte[] macKey;

        SessionKeys(byte[] encKey, byte[] macKey) {
            this.encKey = encKey;
            this.macKey = macKey;
        }
    }

    private static byte[] ascii(String value) { return value.getBytes(StandardCharsets.US_ASCII); }

    public static byte[] utf8(String value) { return value.getBytes(StandardCharsets.UTF_8); }

    public static byte[] randomBytes(int count) {
        byte[] out = new byte[count];
        RANDOM.nextBytes(out);
        return out;
    }

    public static byte[] concat(byte[]... parts) {
        int length = 0;
        for (byte[] part : parts) length += part.length;
        byte[] out = new byte[length];
        int offset = 0;
        for (byte[] part : parts) {
            System.arraycopy(part, 0, out, offset, part.length);
            offset += part.length;
        }
        return out;
    }

    public static boolean constantTimeEquals(byte[] a, byte[] b) {
        if (a == null || b == null || a.length != b.length) return false;
        int diff = 0;
        for (int i = 0; i < a.length; i++) diff |= (a[i] ^ b[i]) & 0xff;
        return diff == 0;
    }

    private static BigInteger fromLittleEndian(byte[] bytes) {
        byte[] big = new byte[bytes.length];
        for (int i = 0; i < bytes.length; i++) big[i] = bytes[bytes.length - 1 - i];
        return new BigInteger(1, big);
    }

    private static byte[] toLittleEndian32(BigInteger value) {
        byte[] big = value.toByteArray();
        byte[] out = new byte[32];
        int count = Math.min(32, big.length);
        for (int i = 0; i < count; i++) out[i] = big[big.length - 1 - i];
        return out;
    }

    public static byte[] x25519(byte[] scalar, byte[] uBytes) {
        if (scalar == null || uBytes == null || scalar.length != 32 || uBytes.length != 32) {
            throw new IllegalArgumentException("X25519 inputs must be 32 bytes");
        }
        byte[] k = Arrays.copyOf(scalar, 32);
        k[0] &= (byte) 248;
        k[31] &= (byte) 127;
        k[31] |= (byte) 64;
        byte[] uMasked = Arrays.copyOf(uBytes, 32);
        uMasked[31] &= (byte) 127;
        BigInteger x1 = fromLittleEndian(uMasked);
        BigInteger x2 = BigInteger.ONE;
        BigInteger z2 = BigInteger.ZERO;
        BigInteger x3 = x1;
        BigInteger z3 = BigInteger.ONE;
        int swap = 0;
        for (int bit = 254; bit >= 0; bit--) {
            int bitValue = (k[bit >> 3] >> (bit & 7)) & 1;
            swap ^= bitValue;
            if (swap == 1) {
                BigInteger tmp = x2; x2 = x3; x3 = tmp;
                tmp = z2; z2 = z3; z3 = tmp;
            }
            swap = bitValue;
            BigInteger a = x2.add(z2).mod(P);
            BigInteger aa = a.multiply(a).mod(P);
            BigInteger b = x2.subtract(z2).mod(P);
            BigInteger bb = b.multiply(b).mod(P);
            BigInteger e = aa.subtract(bb).mod(P);
            BigInteger c = x3.add(z3).mod(P);
            BigInteger d = x3.subtract(z3).mod(P);
            BigInteger da = d.multiply(a).mod(P);
            BigInteger cb = c.multiply(b).mod(P);
            BigInteger daPlusCb = da.add(cb).mod(P);
            BigInteger daMinusCb = da.subtract(cb).mod(P);
            x3 = daPlusCb.multiply(daPlusCb).mod(P);
            z3 = x1.multiply(daMinusCb.multiply(daMinusCb).mod(P)).mod(P);
            x2 = aa.multiply(bb).mod(P);
            z2 = e.multiply(aa.add(A24.multiply(e)).mod(P)).mod(P);
        }
        if (swap == 1) {
            BigInteger tmp = x2; x2 = x3; x3 = tmp;
            tmp = z2; z2 = z3; z3 = tmp;
        }
        BigInteger result = x2.multiply(z2.modPow(P.subtract(BigInteger.valueOf(2)), P)).mod(P);
        return toLittleEndian32(result);
    }

    public static byte[] x25519Public(byte[] privateKey) {
        byte[] base = new byte[32];
        base[0] = 9;
        return x25519(privateKey, base);
    }

    public static byte[] x25519Shared(byte[] privateKey, byte[] peerPublic) throws CryptoError {
        byte[] shared = x25519(privateKey, peerPublic);
        if (constantTimeEquals(shared, new byte[32])) throw new CryptoError("invalid low-order public key");
        return shared;
    }

    private static int readLe32(byte[] data, int offset) {
        return (data[offset] & 0xff) | ((data[offset + 1] & 0xff) << 8) | ((data[offset + 2] & 0xff) << 16) | ((data[offset + 3] & 0xff) << 24);
    }

    private static void writeLe32(byte[] out, int offset, int value) {
        out[offset] = (byte) value;
        out[offset + 1] = (byte) (value >>> 8);
        out[offset + 2] = (byte) (value >>> 16);
        out[offset + 3] = (byte) (value >>> 24);
    }

    private static int rotl(int value, int bits) { return Integer.rotateLeft(value, bits); }

    private static void quarterRound(int[] state, int a, int b, int c, int d) {
        state[a] += state[b];
        state[d] = rotl(state[d] ^ state[a], 16);
        state[c] += state[d];
        state[b] = rotl(state[b] ^ state[c], 12);
        state[a] += state[b];
        state[d] = rotl(state[d] ^ state[a], 8);
        state[c] += state[d];
        state[b] = rotl(state[b] ^ state[c], 7);
    }

    public static byte[] chacha20Block(byte[] key, int counter, byte[] nonce) {
        if (key == null || key.length != 32 || nonce == null || nonce.length != 12) {
            throw new IllegalArgumentException("ChaCha20 key must be 32 bytes and nonce 12 bytes");
        }
        int[] initial = new int[16];
        initial[0] = 0x61707865;
        initial[1] = 0x3320646e;
        initial[2] = 0x79622d32;
        initial[3] = 0x6b206574;
        for (int i = 0; i < 8; i++) initial[4 + i] = readLe32(key, i * 4);
        initial[12] = counter;
        initial[13] = readLe32(nonce, 0);
        initial[14] = readLe32(nonce, 4);
        initial[15] = readLe32(nonce, 8);
        int[] working = Arrays.copyOf(initial, 16);
        for (int i = 0; i < 10; i++) {
            quarterRound(working, 0, 4, 8, 12);
            quarterRound(working, 1, 5, 9, 13);
            quarterRound(working, 2, 6, 10, 14);
            quarterRound(working, 3, 7, 11, 15);
            quarterRound(working, 0, 5, 10, 15);
            quarterRound(working, 1, 6, 11, 12);
            quarterRound(working, 2, 7, 8, 13);
            quarterRound(working, 3, 4, 9, 14);
        }
        byte[] out = new byte[64];
        for (int i = 0; i < 16; i++) writeLe32(out, i * 4, working[i] + initial[i]);
        return out;
    }

    public static byte[] chacha20Xor(byte[] key, byte[] nonce, int counter, byte[] data) {
        byte[] out = new byte[data.length];
        int blockIndex = 0;
        while (blockIndex * 64 < data.length) {
            byte[] block = chacha20Block(key, counter + blockIndex, nonce);
            int start = blockIndex * 64;
            int count = Math.min(64, data.length - start);
            for (int i = 0; i < count; i++) out[start + i] = (byte) (data[start + i] ^ block[i]);
            blockIndex++;
        }
        return out;
    }

    public static byte[] sha256(byte[] data) {
        try { return MessageDigest.getInstance("SHA-256").digest(data); }
        catch (Exception exc) { throw new IllegalStateException("SHA-256 unavailable"); }
    }

    public static byte[] hmacSha256(byte[] key, byte[] data) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(data);
        } catch (Exception exc) { throw new IllegalStateException("HMAC-SHA256 unavailable"); }
    }

    public static byte[] hkdfSha256(byte[] inputKeyMaterial, byte[] salt, byte[] info, int length) {
        byte[] actualSalt = (salt == null || salt.length == 0) ? new byte[32] : salt;
        byte[] prk = hmacSha256(actualSalt, inputKeyMaterial);
        byte[] output = new byte[0];
        byte[] previous = new byte[0];
        int counter = 1;
        while (output.length < length) {
            previous = hmacSha256(prk, concat(previous, info, new byte[]{(byte) counter}));
            output = concat(output, previous);
            counter++;
        }
        return Arrays.copyOf(output, length);
    }

    public static byte[] pairAuthKey(String code) { return sha256(utf8(code)); }

    public static byte[] syncAuthKey(String pairToken) { return sha256(concat(utf8("wa-lan-auth|"), utf8(pairToken))); }

    public static byte[] handshakeTranscript(int purpose, String credentialId, byte[] clientPub, byte[] clientNonce, byte[] serverPub, byte[] serverNonce) {
        byte[] id = utf8(credentialId);
        if (id.length > 255) throw new IllegalArgumentException("credential identifier too long");
        return concat(MAGIC, new byte[]{(byte) purpose, (byte) id.length}, id, clientPub, clientNonce, serverPub, serverNonce);
    }

    public static byte[] clientHello(int purpose, String credentialId, byte[] clientPub, byte[] clientNonce, byte[] authKey) {
        byte[] id = utf8(credentialId);
        if (id.length > 255) throw new IllegalArgumentException("credential identifier too long");
        byte[] prefix = concat(MAGIC, new byte[]{(byte) purpose, (byte) id.length}, id, clientPub, clientNonce);
        return concat(prefix, hmacSha256(authKey, concat(utf8("client"), prefix)));
    }

    public static ClientHello parseClientHello(byte[] data) throws CryptoError {
        if (data == null || data.length < 88 || !startsWithMagic(data)) throw new CryptoError("malformed client hello");
        int purpose = data[6] & 0xff;
        int idLength = data[7] & 0xff;
        int prefixLength = 8 + idLength + 32 + 16;
        if (data.length != prefixLength + 32) throw new CryptoError("malformed client hello length");
        byte[] prefix = Arrays.copyOfRange(data, 0, prefixLength);
        byte[] mac = Arrays.copyOfRange(data, prefixLength, data.length);
        byte[] idBytes = Arrays.copyOfRange(data, 8, 8 + idLength);
        String credentialId = decodeUtf8Strict(idBytes);
        byte[] clientPub = Arrays.copyOfRange(data, 8 + idLength, 8 + idLength + 32);
        byte[] clientNonce = Arrays.copyOfRange(data, 8 + idLength + 32, prefixLength);
        return new ClientHello(purpose, credentialId, clientPub, clientNonce, prefix, mac);
    }

    public static byte[] serverHello(int purpose, String credentialId, byte[] clientPub, byte[] clientNonce, byte[] serverPub, byte[] serverNonce, byte[] authKey) {
        byte[] transcript = handshakeTranscript(purpose, credentialId, clientPub, clientNonce, serverPub, serverNonce);
        return concat(MAGIC, serverPub, serverNonce, hmacSha256(authKey, concat(utf8("server"), transcript)));
    }

    public static ServerHello parseServerHello(byte[] data, int purpose, String credentialId, byte[] clientPub, byte[] clientNonce, byte[] authKey) throws CryptoError {
        if (data == null || data.length != 86 || !startsWithMagic(data)) throw new CryptoError("malformed server hello");
        byte[] serverPub = Arrays.copyOfRange(data, 6, 38);
        byte[] serverNonce = Arrays.copyOfRange(data, 38, 54);
        byte[] receivedMac = Arrays.copyOfRange(data, 54, 86);
        byte[] transcript = handshakeTranscript(purpose, credentialId, clientPub, clientNonce, serverPub, serverNonce);
        byte[] expected = hmacSha256(authKey, concat(utf8("server"), transcript));
        if (!constantTimeEquals(receivedMac, expected)) throw new CryptoError("server authentication failed");
        return new ServerHello(serverPub, serverNonce, transcript);
    }

    public static SessionKeys deriveSessionKeys(byte[] sharedSecret, byte[] transcript) {
        byte[] salt = sha256(transcript);
        byte[] material = hkdfSha256(sharedSecret, salt, utf8("wa-lan-v1"), 64);
        return new SessionKeys(Arrays.copyOfRange(material, 0, 32), Arrays.copyOfRange(material, 32, 64));
    }

    private static byte[] lengthPrefix(int length) {
        return new byte[]{(byte) (length >>> 24), (byte) (length >>> 16), (byte) (length >>> 8), (byte) length};
    }

    public static byte[] sealFrameWithNonce(byte[] encKey, byte[] macKey, byte[] label, byte[] nonce, byte[] plaintext) {
        byte[] ciphertext = chacha20Xor(encKey, nonce, 0, plaintext);
        byte[] mac = hmacSha256(macKey, concat(label, nonce, ciphertext));
        return concat(lengthPrefix(ciphertext.length), nonce, mac, ciphertext);
    }

    public static byte[] sealFrame(byte[] encKey, byte[] macKey, byte[] label, byte[] plaintext) {
        return sealFrameWithNonce(encKey, macKey, label, randomBytes(12), plaintext);
    }

    public static byte[] openFrame(byte[] encKey, byte[] macKey, byte[] label, byte[] frame) throws CryptoError {
        if (frame == null || frame.length < 48) throw new CryptoError("truncated frame");
        long length = ((long) (frame[0] & 0xff) << 24) | ((long) (frame[1] & 0xff) << 16) | ((long) (frame[2] & 0xff) << 8) | (long) (frame[3] & 0xff);
        if (length > MAX_FRAME_BYTES || frame.length != 48L + length) throw new CryptoError("invalid frame length");
        byte[] nonce = Arrays.copyOfRange(frame, 4, 16);
        byte[] mac = Arrays.copyOfRange(frame, 16, 48);
        byte[] ciphertext = Arrays.copyOfRange(frame, 48, frame.length);
        byte[] expected = hmacSha256(macKey, concat(label, nonce, ciphertext));
        if (!constantTimeEquals(mac, expected)) throw new CryptoError("frame authentication failed");
        return chacha20Xor(encKey, nonce, 0, ciphertext);
    }

    private static boolean startsWithMagic(byte[] data) {
        if (data.length < MAGIC.length) return false;
        for (int i = 0; i < MAGIC.length; i++) if (data[i] != MAGIC[i]) return false;
        return true;
    }

    private static String decodeUtf8Strict(byte[] data) throws CryptoError {
        try {
            return StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT).onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(data)).toString();
        } catch (CharacterCodingException exc) {
            throw new CryptoError("invalid credential identifier encoding");
        }
    }

    public static String bytesToHex(byte[] data) {
        StringBuilder sb = new StringBuilder(data.length * 2);
        for (byte b : data) sb.append(String.format("%02x", b & 0xff));
        return sb.toString();
    }

    public static byte[] hexToBytes(String text) {
        if (text == null || (text.length() & 1) != 0) throw new IllegalArgumentException("invalid hex");
        byte[] out = new byte[text.length() / 2];
        for (int i = 0; i < out.length; i++) {
            int hi = Character.digit(text.charAt(i * 2), 16);
            int lo = Character.digit(text.charAt(i * 2 + 1), 16);
            if (hi < 0 || lo < 0) throw new IllegalArgumentException("invalid hex");
            out[i] = (byte) ((hi << 4) | lo);
        }
        return out;
    }

    private static final String BASE64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

    public static String base64UrlNoPadding(byte[] data) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < data.length; i += 3) {
            int b0 = data[i] & 0xff;
            int b1 = i + 1 < data.length ? data[i + 1] & 0xff : 0;
            int b2 = i + 2 < data.length ? data[i + 2] & 0xff : 0;
            sb.append(BASE64URL.charAt(b0 >>> 2));
            sb.append(BASE64URL.charAt(((b0 & 0x03) << 4) | (b1 >>> 4)));
            if (i + 1 < data.length) sb.append(BASE64URL.charAt(((b1 & 0x0f) << 2) | (b2 >>> 6)));
            if (i + 2 < data.length) sb.append(BASE64URL.charAt(b2 & 0x3f));
        }
        return sb.toString();
    }
}
