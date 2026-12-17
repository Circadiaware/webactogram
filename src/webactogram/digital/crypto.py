"""Dependency-free authenticated encryption primitives for local-network transport.

Implements X25519 (RFC 7748), ChaCha20 (RFC 8439 core), HKDF-SHA256 and encrypt-then-MAC framing using only the Python standard library. No private key is hard-coded: every connection generates fresh ephemeral X25519 keys and nonces. This module is used only for explicit opt-in LAN sharing; loopback HTTP remains the default local UI transport.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import struct

FIELD_PRIME = 2**255 - 19
BASE_POINT = bytes([9]) + bytes(31)
MAGIC = b"WALAN1"
PURPOSE_PAIR_CLAIM = 1
PURPOSE_SYNC_PUSH = 2
MAX_FRAME_BYTES = 2 * 1024 * 1024


class TransportCryptoError(Exception):
    """Raised for malformed, unauthenticated, stale or tampered transport data."""


def x25519(scalar, u_bytes):
    if len(scalar) != 32 or len(u_bytes) != 32:
        raise ValueError("X25519 inputs must be 32 bytes")
    k = int.from_bytes(scalar, "little")
    k &= ~7
    k &= ~(1 << 255)
    k |= 1 << 254
    x1 = int.from_bytes(u_bytes, "little") & ((1 << 255) - 1)
    x2, z2 = 1, 0
    x3, z3 = x1, 1
    swap = 0
    for bit in range(254, -1, -1):
        k_t = (k >> bit) & 1
        swap ^= k_t
        if swap:
            x2, x3 = x3, x2
            z2, z3 = z3, z2
        swap = k_t
        a = (x2 + z2) % FIELD_PRIME
        aa = (a * a) % FIELD_PRIME
        b = (x2 - z2) % FIELD_PRIME
        bb = (b * b) % FIELD_PRIME
        e = (aa - bb) % FIELD_PRIME
        c = (x3 + z3) % FIELD_PRIME
        d = (x3 - z3) % FIELD_PRIME
        da = (d * a) % FIELD_PRIME
        cb = (c * b) % FIELD_PRIME
        x3 = ((da + cb) ** 2) % FIELD_PRIME
        z3 = (x1 * ((da - cb) ** 2)) % FIELD_PRIME
        x2 = (aa * bb) % FIELD_PRIME
        z2 = (e * (aa + 121665 * e)) % FIELD_PRIME
    if swap:
        x2, x3 = x3, x2
        z2, z3 = z3, z2
    result = (x2 * pow(z2, FIELD_PRIME - 2, FIELD_PRIME)) % FIELD_PRIME
    return result.to_bytes(32, "little")


def x25519_public(private_key):
    return x25519(private_key, BASE_POINT)


def x25519_shared(private_key, peer_public):
    shared = x25519(private_key, peer_public)
    if shared == bytes(32):
        raise TransportCryptoError("invalid low-order public key")
    return shared


def _rotl(value, bits):
    return ((value << bits) | (value >> (32 - bits))) & 0xFFFFFFFF


def _quarter_round(state, a, b, c, d):
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl(state[b] ^ state[c], 7)


def chacha20_block(key, counter, nonce):
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("ChaCha20 key must be 32 bytes and nonce 12 bytes")
    constants = struct.unpack("<4I", b"expand 32-byte k")
    initial = list(constants) + list(struct.unpack("<8I", key)) + [counter & 0xFFFFFFFF] + list(struct.unpack("<3I", nonce))
    working = list(initial)
    for _ in range(10):
        _quarter_round(working, 0, 4, 8, 12)
        _quarter_round(working, 1, 5, 9, 13)
        _quarter_round(working, 2, 6, 10, 14)
        _quarter_round(working, 3, 7, 11, 15)
        _quarter_round(working, 0, 5, 10, 15)
        _quarter_round(working, 1, 6, 11, 12)
        _quarter_round(working, 2, 7, 8, 13)
        _quarter_round(working, 3, 4, 9, 14)
    output = [(working[i] + initial[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *output)


def chacha20_xor(key, nonce, data, counter=0):
    output = bytearray()
    block_index = 0
    while block_index * 64 < len(data):
        keystream = chacha20_block(key, counter + block_index, nonce)
        chunk = data[block_index * 64:(block_index + 1) * 64]
        output.extend(bytes(a ^ b for a, b in zip(chunk, keystream)))
        block_index += 1
    return bytes(output)


def hmac_sha256(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()


def hkdf_sha256(input_key_material, salt, info, length):
    if not salt:
        salt = bytes(32)
    prk = hmac_sha256(salt, input_key_material)
    output = b""
    previous = b""
    counter = 1
    while len(output) < length:
        previous = hmac_sha256(prk, previous + info + bytes([counter]))
        output += previous
        counter += 1
    return output[:length]


def pair_auth_key(code):
    """Auth key is the code verifier already stored hashed by the inviter (never sent in clear)."""

    return hashlib.sha256(code.encode("utf-8")).digest()


def sync_auth_key(pair_token):
    return hashlib.sha256(b"wa-lan-auth|" + pair_token.encode("utf-8")).digest()


def handshake_transcript(purpose, credential_id, client_pub, client_nonce, server_pub, server_nonce):
    id_bytes = credential_id.encode("utf-8")
    return (
        MAGIC
        + bytes([purpose, len(id_bytes)])
        + id_bytes
        + client_pub
        + client_nonce
        + server_pub
        + server_nonce
    )


def client_hello(purpose, credential_id, client_pub, client_nonce, auth_key):
    id_bytes = credential_id.encode("utf-8")
    if len(id_bytes) > 255:
        raise ValueError("credential identifier too long")
    prefix = MAGIC + bytes([purpose, len(id_bytes)]) + id_bytes + client_pub + client_nonce
    return prefix + hmac_sha256(auth_key, b"client" + prefix)


def parse_client_hello(data):
    if len(data) < 6 + 2 + 32 + 16 + 32 or not data.startswith(MAGIC):
        raise TransportCryptoError("malformed client hello")
    purpose = data[6]
    id_len = data[7]
    prefix_len = 8 + id_len + 32 + 16
    if len(data) != prefix_len + 32:
        raise TransportCryptoError("malformed client hello length")
    prefix = data[:prefix_len]
    mac = data[prefix_len:]
    credential_id = data[8:8 + id_len].decode("utf-8", errors="strict")
    client_pub = data[8 + id_len:8 + id_len + 32]
    client_nonce = data[8 + id_len + 32:prefix_len]
    return purpose, credential_id, client_pub, client_nonce, prefix, mac


def server_hello(purpose, credential_id, client_pub, client_nonce, server_pub, server_nonce, auth_key):
    transcript = handshake_transcript(purpose, credential_id, client_pub, client_nonce, server_pub, server_nonce)
    return MAGIC + server_pub + server_nonce + hmac_sha256(auth_key, b"server" + transcript)


def parse_server_hello(data, purpose, credential_id, client_pub, client_nonce, auth_key):
    if len(data) != 6 + 32 + 16 + 32 or not data.startswith(MAGIC):
        raise TransportCryptoError("malformed server hello")
    server_pub = data[6:38]
    server_nonce = data[38:54]
    received_mac = data[54:]
    transcript = handshake_transcript(purpose, credential_id, client_pub, client_nonce, server_pub, server_nonce)
    expected = hmac_sha256(auth_key, b"server" + transcript)
    if not hmac.compare_digest(received_mac, expected):
        raise TransportCryptoError("server authentication failed")
    return server_pub, server_nonce, transcript


def derive_session_keys(shared_secret, transcript):
    material = hkdf_sha256(shared_secret, hashlib.sha256(transcript).digest(), b"wa-lan-v1", 64)
    return material[:32], material[32:]


def seal_frame(enc_key, mac_key, label, plaintext):
    nonce = secrets.token_bytes(12)
    ciphertext = chacha20_xor(enc_key, nonce, plaintext, counter=0)
    mac = hmac_sha256(mac_key, label + nonce + ciphertext)
    return struct.pack(">I", len(ciphertext)) + nonce + mac + ciphertext


def open_frame(enc_key, mac_key, label, frame):
    if len(frame) < 4 + 12 + 32:
        raise TransportCryptoError("truncated frame")
    length = struct.unpack(">I", frame[:4])[0]
    if length > MAX_FRAME_BYTES or len(frame) != 4 + 12 + 32 + length:
        raise TransportCryptoError("invalid frame length")
    nonce = frame[4:16]
    mac = frame[16:48]
    ciphertext = frame[48:]
    expected = hmac_sha256(mac_key, label + nonce + ciphertext)
    if not hmac.compare_digest(mac, expected):
        raise TransportCryptoError("frame authentication failed")
    return chacha20_xor(enc_key, nonce, ciphertext, counter=0)
