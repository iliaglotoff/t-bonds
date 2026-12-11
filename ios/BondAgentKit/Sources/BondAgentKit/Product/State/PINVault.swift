import Foundation
import Security
import CryptoKit
import CommonCrypto

/// The device lock is separate from the server session; all verifier and retry data live in Keychain.
struct PINRecord: Codable {
    let salt: Data
    let digest: Data
    var failures = 0
    var retryAt: Date?

    init(pin: String) throws {
        guard Self.valid(pin) else { throw PINError.invalid }
        var bytes = [UInt8](repeating: 0, count: 32)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { throw PINError.storage }
        salt = Data(bytes)
        digest = try Self.derive(pin, salt: salt)
    }

    static func valid(_ pin: String) -> Bool { pin.count == 4 && pin.utf8.allSatisfy { (48...57).contains($0) } }
    private static func derive(_ pin: String, salt: Data) throws -> Data {
        let password = Array(pin.utf8)
        var output = [UInt8](repeating: 0, count: 32)
        let status = password.withUnsafeBytes { p in
            salt.withUnsafeBytes { s in
                CCKeyDerivationPBKDF(CCPBKDFAlgorithm(kCCPBKDF2), p.baseAddress!.assumingMemoryBound(to: Int8.self), password.count,
                    s.baseAddress!.assumingMemoryBound(to: UInt8.self), salt.count, CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256), 120_000, &output, output.count)
            }
        }
        guard status == kCCSuccess else { throw PINError.storage }
        return Data(output)
    }

    mutating func verify(_ pin: String, now: Date = Date()) throws -> Bool {
        if let retryAt, retryAt > now { return false }
        guard Self.valid(pin) else { return false }
        let candidate = try Self.derive(pin, salt: salt)
        let difference = zip(candidate, digest).reduce(UInt8(0)) { $0 | ($1.0 ^ $1.1) }
        if candidate.count == digest.count && difference == 0 {
            failures = 0; retryAt = nil; return true
        }
        failures += 1
        if failures >= 5 { retryAt = now.addingTimeInterval(min(300, 30 * pow(2, Double(min(failures - 5, 4))))) }
        return false
    }
}

enum PINError: LocalizedError {
    case invalid, storage
    var errorDescription: String? {
        switch self {
        case .invalid: return "Введите четыре цифры"
        case .storage: return "Не удалось сохранить PIN на устройстве. Попробуйте ещё раз."
        }
    }
}

enum PINVault {
    private static func query(server: String, user: BUser) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "com.tbonds.app.pin",
         kSecAttrAccount as String: server.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "|" + user.id]
    }
    static func load(server: String, user: BUser) -> PINRecord? {
        var q = query(server: server, user: user)
        q[kSecReturnData as String] = true; q[kSecMatchLimit as String] = kSecMatchLimitOne
        var value: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &value) == errSecSuccess, let data = value as? Data else { return nil }
        return try? JSONDecoder().decode(PINRecord.self, from: data)
    }
    static func save(_ record: PINRecord, server: String, user: BUser) throws {
        let q = query(server: server, user: user)
        let attributes: [String: Any] = [kSecValueData as String: try JSONEncoder().encode(record),
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
        var status = SecItemUpdate(q as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound { status = SecItemAdd(q.merging(attributes) { _, new in new } as CFDictionary, nil) }
        guard status == errSecSuccess else { throw PINError.storage }
    }
    static func remove(server: String, user: BUser) { SecItemDelete(query(server: server, user: user) as CFDictionary) }
}

extension AppStore {
    public func didEnterBackground() {
        cancelBiometrics()
        biometricAttempted = false
    }

    public func lockPIN() {
        cancelBiometrics(); biometricAttempted = false
        if accountUser != nil { pinLocked = true; pinError = nil }
    }

    @discardableResult public func submitPIN(_ pin: String) -> Bool {
        guard let user = accountUser else { return false }
        let server = authenticatedServer ?? be.baseURL
        do {
            if pinNeedsSetup {
                try PINVault.save(PINRecord(pin: pin), server: server, user: user)
                pinNeedsSetup = false
            } else {
                guard var record = PINVault.load(server: server, user: user) else {
                    // Reauthentication is required if an existing verifier cannot be read.
                    pinError = "Войдите по паролю, чтобы настроить PIN заново"; return false
                }
                let accepted = try record.verify(pin)
                try PINVault.save(record, server: server, user: user)
                pinRetryAt = record.retryAt
                guard accepted else { pinError = "Неверный PIN"; return false }
            }
            cancelBiometrics()
            pinError = nil; pinRetryAt = nil; pinLocked = false
            startSessionSync()
            return true
        } catch { pinError = error.localizedDescription; return false }
    }

    public func usePasswordInsteadOfPIN() {
        if let user = accountUser {
            try? JSONEncoder().encode(snapshot()).write(to: snapshotURL(user), options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
        var config = be; config.baseURL = authenticatedServer ?? be.baseURL
        let old = BackendClient(config: config)
        invalidateSession()
        Task { try? await old.logout() }
    }
}
