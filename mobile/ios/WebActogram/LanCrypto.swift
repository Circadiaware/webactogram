import Foundation
import CryptoKit

/// Swift/CryptoKit port of wa-lan v1 crypto: identical handshake transcript, key derivation and authenticated frames as desktop and Android.
enum LanCryptoError: Error {
    case invalid(String)
}

struct LanClientHello {
    let purpose: UInt8
    let credentialId: String
    let clientPublic: Data
    let clientNonce: Data
    let prefix: Data
    let mac: Data
}

struct LanServerHello {
    let serverPublic: Data
    let serverNonce: Data
    let transcript: Data
}

struct LanSessionKeys {
    let encKey: Data
    let macKey: Data
}

enum LanCrypto {
    static let purposePairClaim = 1
    static let purposeSyncPush = 2
    static let maxFrameBytes = 2 * 1024 * 1024
    static let magic = Data("WALAN1".utf8)

    static func randomBytes(_ count: Int) -> Data {
        var generator = SystemRandomNumberGenerator()
        var out = Data(count: count)
        for index in 0..<count { out[index] = UInt8.random(in: 0...255, using: &generator) }
        return out
    }

    static func sha256(_ data: Data) -> Data { Data(SHA256.hash(data: data)) }

    static func hmacSha256(key: Data, data: Data) -> Data {
        let code = HMAC<SHA256>.authenticationCode(for: data, using: SymmetricKey(data: key))
        return Data(code)
    }

    static func hkdfSha256(inputKeyMaterial: Data, salt: Data, info: Data, length: Int) -> Data {
        let actualSalt = salt.isEmpty ? Data(repeating: 0, count: 32) : salt
        let key = HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: inputKeyMaterial), salt: actualSalt, info: info, outputByteCount: length)
        return key.withUnsafeBytes { Data($0) }
    }

    static func constantTimeEquals(_ a: Data, _ b: Data) -> Bool {
        guard a.count == b.count else { return false }
        var diff: UInt8 = 0
        for index in 0..<a.count { diff |= a[index] ^ b[index] }
        return diff == 0
    }

    static func x25519Public(_ privateKey: Data) throws -> Data {
        let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: privateKey)
        return key.publicKey.rawRepresentation
    }

    static func x25519Shared(_ privateKey: Data, _ peerPublic: Data) throws -> Data {
        let key = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: privateKey)
        let peer = try Curve25519.KeyAgreement.PublicKey(rawRepresentation: peerPublic)
        let shared = try key.sharedSecretFromKeyAgreement(with: peer)
        let bytes = shared.withUnsafeBytes { Data($0) }
        if bytes == Data(repeating: 0, count: 32) { throw LanCryptoError.invalid("invalid low-order public key") }
        return bytes
    }

    static func readLe32(_ bytes: [UInt8], _ offset: Int) -> UInt32 {
        UInt32(bytes[offset]) | (UInt32(bytes[offset + 1]) << 8) | (UInt32(bytes[offset + 2]) << 16) | (UInt32(bytes[offset + 3]) << 24)
    }

    static func writeLe32(_ value: UInt32) -> [UInt8] {
        [UInt8(value & 0xff), UInt8((value >> 8) & 0xff), UInt8((value >> 16) & 0xff), UInt8((value >> 24) & 0xff)]
    }

    static func rotateLeft(_ value: UInt32, _ bits: UInt32) -> UInt32 {
        (value << bits) | (value >> (32 - bits))
    }

    static func quarterRound(_ state: inout [UInt32], _ a: Int, _ b: Int, _ c: Int, _ d: Int) {
        state[a] = state[a] &+ state[b]
        state[d] = rotateLeft(state[d] ^ state[a], 16)
        state[c] = state[c] &+ state[d]
        state[b] = rotateLeft(state[b] ^ state[c], 12)
        state[a] = state[a] &+ state[b]
        state[d] = rotateLeft(state[d] ^ state[a], 8)
        state[c] = state[c] &+ state[d]
        state[b] = rotateLeft(state[b] ^ state[c], 7)
    }

    static func chacha20Block(key: Data, counter: UInt32, nonce: Data) throws -> Data {
        let keyBytes = [UInt8](key)
        let nonceBytes = [UInt8](nonce)
        guard keyBytes.count == 32, nonceBytes.count == 12 else { throw LanCryptoError.invalid("ChaCha20 key must be 32 bytes and nonce 12 bytes") }
        var initial = [UInt32](repeating: 0, count: 16)
        initial[0] = 0x61707865; initial[1] = 0x3320646e; initial[2] = 0x79622d32; initial[3] = 0x6b206574
        for index in 0..<8 { initial[4 + index] = readLe32(keyBytes, index * 4) }
        initial[12] = counter
        initial[13] = readLe32(nonceBytes, 0); initial[14] = readLe32(nonceBytes, 4); initial[15] = readLe32(nonceBytes, 8)
        var working = initial
        for _ in 0..<10 {
            quarterRound(&working, 0, 4, 8, 12); quarterRound(&working, 1, 5, 9, 13)
            quarterRound(&working, 2, 6, 10, 14); quarterRound(&working, 3, 7, 11, 15)
            quarterRound(&working, 0, 5, 10, 15); quarterRound(&working, 1, 6, 11, 12)
            quarterRound(&working, 2, 7, 8, 13); quarterRound(&working, 3, 4, 9, 14)
        }
        var out = [UInt8](); out.reserveCapacity(64)
        for index in 0..<16 { out.append(contentsOf: writeLe32(working[index] &+ initial[index])) }
        return Data(out)
    }

    static func chacha20Xor(key: Data, nonce: Data, counter: UInt32, data: Data) throws -> Data {
        let input = [UInt8](data)
        var output = [UInt8](repeating: 0, count: input.count)
        var blockIndex = 0
        while blockIndex * 64 < input.count {
            let block = [UInt8](try chacha20Block(key: key, counter: counter + UInt32(blockIndex), nonce: nonce))
            let start = blockIndex * 64
            let count = min(64, input.count - start)
            for offset in 0..<count { output[start + offset] = input[start + offset] ^ block[offset] }
            blockIndex += 1
        }
        return Data(output)
    }

    static func pairAuthKey(_ code: String) -> Data { sha256(Data(code.utf8)) }
    static func syncAuthKey(_ token: String) -> Data { sha256(Data("wa-lan-auth|".utf8) + Data(token.utf8)) }

    static func handshakeTranscript(purpose: Int, credentialId: String, clientPub: Data, clientNonce: Data, serverPub: Data, serverNonce: Data) -> Data {
        let id = Data(credentialId.utf8)
        return magic + Data([UInt8(purpose), UInt8(id.count)]) + id + clientPub + clientNonce + serverPub + serverNonce
    }

    static func clientHello(purpose: Int, credentialId: String, clientPub: Data, clientNonce: Data, authKey: Data) -> Data {
        let id = Data(credentialId.utf8)
        let prefix = magic + Data([UInt8(purpose), UInt8(id.count)]) + id + clientPub + clientNonce
        return prefix + hmacSha256(key: authKey, data: Data("client".utf8) + prefix)
    }

    static func parseClientHello(_ data: Data) throws -> LanClientHello {
        guard data.count >= 88, Data(data.prefix(6)) == magic else { throw LanCryptoError.invalid("malformed client hello") }
        let bytes = [UInt8](data)
        let purpose = bytes[6]
        let idLength = Int(bytes[7])
        let prefixLength = 8 + idLength + 32 + 16
        guard data.count == prefixLength + 32 else { throw LanCryptoError.invalid("malformed client hello length") }
        let prefix = Data(data.prefix(prefixLength))
        let mac = Data(data.suffix(32))
        let idStart = 8
        let idData = data.subdata(in: idStart..<(idStart + idLength))
        guard let credentialId = String(data: idData, encoding: .utf8) else { throw LanCryptoError.invalid("invalid credential identifier encoding") }
        let clientPub = data.subdata(in: (idStart + idLength)..<(idStart + idLength + 32))
        let clientNonce = data.subdata(in: (idStart + idLength + 32)..<prefixLength)
        return LanClientHello(purpose: purpose, credentialId: credentialId, clientPublic: clientPub, clientNonce: clientNonce, prefix: prefix, mac: mac)
    }

    static func serverHello(purpose: Int, credentialId: String, clientPub: Data, clientNonce: Data, serverPub: Data, serverNonce: Data, authKey: Data) -> Data {
        let transcript = handshakeTranscript(purpose: purpose, credentialId: credentialId, clientPub: clientPub, clientNonce: clientNonce, serverPub: serverPub, serverNonce: serverNonce)
        return magic + serverPub + serverNonce + hmacSha256(key: authKey, data: Data("server".utf8) + transcript)
    }

    static func parseServerHello(_ data: Data, purpose: Int, credentialId: String, clientPub: Data, clientNonce: Data, authKey: Data) throws -> LanServerHello {
        guard data.count == 86, Data(data.prefix(6)) == magic else { throw LanCryptoError.invalid("malformed server hello") }
        let serverPub = data.subdata(in: 6..<38)
        let serverNonce = data.subdata(in: 38..<54)
        let receivedMac = data.subdata(in: 54..<86)
        let transcript = handshakeTranscript(purpose: purpose, credentialId: credentialId, clientPub: clientPub, clientNonce: clientNonce, serverPub: serverPub, serverNonce: serverNonce)
        let expected = hmacSha256(key: authKey, data: Data("server".utf8) + transcript)
        if !constantTimeEquals(receivedMac, expected) { throw LanCryptoError.invalid("server authentication failed") }
        return LanServerHello(serverPublic: serverPub, serverNonce: serverNonce, transcript: transcript)
    }

    static func deriveSessionKeys(sharedSecret: Data, transcript: Data) -> LanSessionKeys {
        let salt = sha256(transcript)
        let material = hkdfSha256(inputKeyMaterial: sharedSecret, salt: salt, info: Data("wa-lan-v1".utf8), length: 64)
        return LanSessionKeys(encKey: material.prefix(32), macKey: material.suffix(32))
    }

    static func sealFrame(encKey: Data, macKey: Data, label: Data, plaintext: Data) throws -> Data {
        try sealFrameWithNonce(encKey: encKey, macKey: macKey, label: label, nonce: randomBytes(12), plaintext: plaintext)
    }

    static func sealFrameWithNonce(encKey: Data, macKey: Data, label: Data, nonce: Data, plaintext: Data) throws -> Data {
        let ciphertext = try chacha20Xor(key: encKey, nonce: nonce, counter: 0, data: plaintext)
        let header = Data([UInt8((ciphertext.count >> 24) & 0xff), UInt8((ciphertext.count >> 16) & 0xff), UInt8((ciphertext.count >> 8) & 0xff), UInt8(ciphertext.count & 0xff)])
        let mac = hmacSha256(key: macKey, data: label + nonce + ciphertext)
        return header + nonce + mac + ciphertext
    }

    static func openFrame(encKey: Data, macKey: Data, label: Data, frame: Data) throws -> Data {
        guard frame.count >= 48 else { throw LanCryptoError.invalid("truncated frame") }
        let bytes = [UInt8](frame)
        let length = (UInt32(bytes[0]) << 24) | (UInt32(bytes[1]) << 16) | (UInt32(bytes[2]) << 8) | UInt32(bytes[3])
        guard length <= UInt32(maxFrameBytes), frame.count == 48 + Int(length) else { throw LanCryptoError.invalid("invalid frame length") }
        let nonce = frame.subdata(in: 4..<16)
        let mac = frame.subdata(in: 16..<48)
        let ciphertext = Data(frame.suffix(Int(length)))
        let expected = hmacSha256(key: macKey, data: label + nonce + ciphertext)
        if !constantTimeEquals(mac, expected) { throw LanCryptoError.invalid("frame authentication failed") }
        return try chacha20Xor(key: encKey, nonce: nonce, counter: 0, data: ciphertext)
    }

    static func randomPairCode() -> String {
        let alphabet = Array("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
        var generator = SystemRandomNumberGenerator()
        return String((0..<16).map { _ in alphabet[Int.random(in: 0..<alphabet.count, using: &generator)] })
    }

    static func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

    static func hexToData(_ text: String) -> Data? {
        guard text.count % 2 == 0 else { return nil }
        let chars = Array(text)
        var out = Data()
        var offset = 0
        while offset + 1 < chars.count {
            guard let byte = UInt8(String(chars[offset...offset + 1]), radix: 16) else { return nil }
            out.append(byte); offset += 2
        }
        return out
    }

    static func base64UrlNoPadding(_ data: Data) -> String {
        data.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
}
