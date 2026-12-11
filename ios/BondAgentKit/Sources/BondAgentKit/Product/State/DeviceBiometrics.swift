import Foundation
import LocalAuthentication

public enum DeviceBiometry: Equatable {
    case none, faceID, touchID
    public var title: String { self == .touchID ? "Touch ID" : "Face ID" }
    public var symbol: String { self == .touchID ? "touchid" : "faceid" }
}

@MainActor
protocol BiometricAuthenticating: AnyObject {
    func availableBiometry() -> DeviceBiometry
    func authenticate() async throws -> Bool
    func authenticate(reason: String) async throws -> Bool
    func cancel()
}

extension BiometricAuthenticating {
    func authenticate(reason: String) async throws -> Bool { try await authenticate() }
}

@MainActor
final class DeviceBiometrics: BiometricAuthenticating {
    private var context: LAContext?

    func availableBiometry() -> DeviceBiometry {
        let probe = LAContext()
        guard probe.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { return .none }
        switch probe.biometryType {
        case .faceID: return .faceID
        case .touchID: return .touchID
        default: return .none
        }
    }

    func authenticate() async throws -> Bool {
        try await authenticate(reason: "Разблокировать T-Bonds")
    }

    func authenticate(reason: String) async throws -> Bool {
        let request = LAContext()
        request.localizedCancelTitle = "Отмена"
        request.localizedFallbackTitle = "Ввести PIN"
        context = request
        defer { if context === request { context = nil } }
        // Biometrics only: the app's PIN remains the fallback, not the phone passcode.
        return try await request.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics,
                                                localizedReason: reason)
    }

    func cancel() { context?.invalidate(); context = nil }
}

extension AppStore {
    func cancelBiometrics() {
        biometricAuthenticator.cancel()
        pinLockGeneration = UUID()
        biometricInProgress = false
    }

    public func unlockWithBiometrics(automatically: Bool = false) async {
        biometricKind = biometricAuthenticator.availableBiometry()
        guard accountUser != nil, pinLocked, !pinNeedsSetup, biometricKind != .none, biometricLoginEnabled,
              !biometricInProgress, !automatically || !biometricAttempted else { return }
        biometricAttempted = true; biometricInProgress = true; pinError = nil
        let owner = sessionGeneration
        let lock = pinLockGeneration
        do {
            let accepted = try await biometricAuthenticator.authenticate()
            guard owner == sessionGeneration, lock == pinLockGeneration, accountUser != nil,
                  pinLocked, !pinNeedsSetup else { return }
            biometricInProgress = false
            if accepted {
                pinLocked = false; pinError = nil
                startSessionSync()
            } else { pinError = "Введите PIN или попробуйте распознавание ещё раз" }
        } catch {
            guard owner == sessionGeneration, lock == pinLockGeneration else { return }
            biometricInProgress = false
            let code = (error as? LAError)?.code
            if code != .userCancel && code != .userFallback && code != .systemCancel && code != .appCancel {
                pinError = "Распознавание недоступно. Введите PIN"
            }
        }
    }

    // MARK: вход по биометрии — настройка клиента

    /// Ключ настройки для текущего клиента на этом сервере: у каждого аккаунта свой выбор.
    private var biometricLoginKey: String? {
        guard let user = accountUser else { return nil }
        return "auth.biometricLogin.\(authenticatedServer ?? be.baseURL)|\(user.id)"
    }

    /// Клиент разрешил вход по Face ID вместо PIN. Пока он не выключил его в «Профиле», вход разрешён.
    /// На подтверждение сделок настройка не влияет.
    public var biometricLoginEnabled: Bool {
        guard let key = biometricLoginKey else { return true }
        return loginDefaults.object(forKey: key) as? Bool ?? true
    }

    /// Вход по биометрии доступен: она есть на устройстве и клиент её не выключил.
    public var biometricLoginAvailable: Bool { biometricKind != .none && biometricLoginEnabled }

    /// Включает или выключает вход по биометрии. Включение подтверждается распознаванием,
    /// выключение — нет: клиент уже вошёл в приложение.
    @discardableResult public func setBiometricLogin(_ on: Bool) async -> Bool {
        guard let key = biometricLoginKey, !pinLocked else { return false }
        if on {
            refreshBiometryAvailability()
            guard biometricKind != .none, !biometricInProgress else { return false }
            biometricInProgress = true
            let owner = sessionGeneration
            let lock = pinLockGeneration
            defer { if owner == sessionGeneration, lock == pinLockGeneration { biometricInProgress = false } }
            let accepted = (try? await biometricAuthenticator.authenticate(reason: "Включить вход по \(biometricKind.title) в T-Bonds")) ?? false
            guard accepted, owner == sessionGeneration, lock == pinLockGeneration, accountUser != nil, !pinLocked else { return false }
        }
        objectWillChange.send()
        loginDefaults.set(on, forKey: key)
        return true
    }

    /// Повторная биометрическая проверка непосредственно перед торговой операцией.
    /// Если биометрии на устройстве нет, остаётся обычное ручное подтверждение кнопкой.
    func refreshBiometryAvailability() {
        biometricKind = biometricAuthenticator.availableBiometry()
    }

    public func authorizeTradeConfirmation() async -> Bool {
        refreshBiometryAvailability()
        guard biometricKind != .none, accountUser != nil else { return true }
        guard !pinLocked, !biometricInProgress else { return false }
        biometricInProgress = true
        let owner = sessionGeneration
        let lock = pinLockGeneration
        defer { if owner == sessionGeneration, lock == pinLockGeneration { biometricInProgress = false } }
        do {
            let accepted = try await biometricAuthenticator.authenticate(reason: "Подтвердить торговую операцию в T-Bonds")
            guard owner == sessionGeneration, lock == pinLockGeneration,
                  accountUser != nil, !pinLocked else { return false }
            return accepted
        } catch {
            return false
        }
    }
}
