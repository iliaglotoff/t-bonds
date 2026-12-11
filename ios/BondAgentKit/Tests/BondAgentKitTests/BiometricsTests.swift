import XCTest
import LocalAuthentication
@testable import BondAgentKit

@MainActor
private final class FakeBiometrics: BiometricAuthenticating {
    var kind: DeviceBiometry = .faceID
    var calls = 0
    var cancellations = 0
    var result = true
    var failure: Error?
    var delayed = false
    var reasons: [String] = []
    var continuation: CheckedContinuation<Bool, Error>?
    func availableBiometry() -> DeviceBiometry { kind }
    func authenticate() async throws -> Bool {
        calls += 1
        if delayed { return try await withCheckedThrowingContinuation { continuation = $0 } }
        if let failure { throw failure }
        return result
    }
    func authenticate(reason: String) async throws -> Bool {
        reasons.append(reason)
        return try await authenticate()
    }
    func cancel() { cancellations += 1 }
}

@MainActor
final class BiometricsTests: XCTestCase {
    private func store(_ fake: FakeBiometrics) -> AppStore {
        let s = AppStore()
        s.accountUser = BUser(id: "biometric-test", username: "alice")
        s.be.token = "" // No network sync in local authentication tests.
        s.biometricAuthenticator = fake
        s.pinNeedsSetup = false; s.pinLocked = true
        return s
    }

    /// Своё хранилище на тест: выбор клиента не протекает между тестами и в настройки симулятора.
    private func isolated(_ s: AppStore) {
        let suite = "biometric-login-\(UUID().uuidString)"
        s.loginDefaults = UserDefaults(suiteName: suite)!
        addTeardownBlock { UserDefaults().removePersistentDomain(forName: suite) }
    }

    func testClientCanTurnBiometricLoginOffAndThePINStays() async {
        let fake = FakeBiometrics()
        let s = store(fake); isolated(s)
        XCTAssertTrue(s.biometricLoginEnabled)

        s.pinLocked = false
        let saved = await s.setBiometricLogin(false)
        XCTAssertTrue(saved)
        XCTAssertFalse(s.biometricLoginEnabled)
        XCTAssertEqual(fake.calls, 0, "Выключение не требует распознавания")

        s.lockPIN()
        await s.unlockWithBiometrics()
        await s.unlockWithBiometrics(automatically: true)
        XCTAssertTrue(s.pinLocked)
        XCTAssertEqual(fake.calls, 0)
        XCTAssertFalse(s.biometricLoginAvailable)
    }

    func testTurningBiometricLoginOnNeedsASuccessfulScan() async {
        let fake = FakeBiometrics()
        let s = store(fake); isolated(s)
        s.pinLocked = false
        _ = await s.setBiometricLogin(false)

        fake.result = false
        let refused = await s.setBiometricLogin(true)
        XCTAssertFalse(refused)
        XCTAssertFalse(s.biometricLoginEnabled)

        fake.result = true; fake.failure = LAError(.userCancel)
        let cancelled = await s.setBiometricLogin(true)
        XCTAssertFalse(cancelled)
        XCTAssertFalse(s.biometricLoginEnabled)
        XCTAssertFalse(s.biometricInProgress)

        fake.failure = nil
        let accepted = await s.setBiometricLogin(true)
        XCTAssertTrue(accepted)
        XCTAssertTrue(s.biometricLoginEnabled)
        XCTAssertEqual(fake.reasons.last, "Включить вход по Face ID в T-Bonds")

        s.lockPIN()
        await s.unlockWithBiometrics()
        XCTAssertFalse(s.pinLocked)
    }

    func testBiometricLoginCannotBeChangedWhileLockedOrWithoutBiometry() async {
        let fake = FakeBiometrics()
        let s = store(fake); isolated(s)
        let locked = await s.setBiometricLogin(false)
        XCTAssertFalse(locked)
        XCTAssertTrue(s.biometricLoginEnabled)

        s.pinLocked = false
        _ = await s.setBiometricLogin(false)
        fake.kind = .none
        let unavailable = await s.setBiometricLogin(true)
        XCTAssertFalse(unavailable)
        XCTAssertFalse(s.biometricLoginEnabled)
        XCTAssertEqual(fake.calls, 0)
    }

    func testBiometricLoginChoiceBelongsToOneAccount() async {
        let fake = FakeBiometrics()
        let s = store(fake); isolated(s)
        s.pinLocked = false
        _ = await s.setBiometricLogin(false)
        s.accountUser = BUser(id: "another-user", username: "bob")
        XCTAssertTrue(s.biometricLoginEnabled)
        s.accountUser = BUser(id: "biometric-test", username: "alice")
        XCTAssertFalse(s.biometricLoginEnabled)
    }

    func testTradeConfirmationStillAsksForBiometricsWhenLoginByItIsOff() async {
        let fake = FakeBiometrics()
        let s = store(fake); isolated(s)
        s.pinLocked = false
        _ = await s.setBiometricLogin(false)
        let accepted = await s.authorizeTradeConfirmation()
        XCTAssertTrue(accepted)
        XCTAssertEqual(fake.reasons, ["Подтвердить торговую операцию в T-Bonds"])
    }

    func testSuccessfulBiometricsUnlockLocallyAndCancellationKeepsPIN() async {
        let fake = FakeBiometrics()
        let s = store(fake)
        await s.unlockWithBiometrics()
        XCTAssertFalse(s.pinLocked)
        s.lockPIN()
        fake.failure = LAError(.userCancel)
        await s.unlockWithBiometrics()
        XCTAssertTrue(s.pinLocked)
        XCTAssertFalse(s.biometricInProgress)
        XCTAssertNil(s.pinError)
    }

    func testAutomaticPromptRunsOncePerLockAndManualRetryStillWorks() async {
        let fake = FakeBiometrics(); fake.failure = LAError(.userCancel)
        let s = store(fake)
        await s.unlockWithBiometrics(automatically: true)
        await s.unlockWithBiometrics(automatically: true)
        XCTAssertEqual(fake.calls, 1)
        await s.unlockWithBiometrics()
        XCTAssertEqual(fake.calls, 2)
        s.lockPIN()
        await s.unlockWithBiometrics(automatically: true)
        XCTAssertEqual(fake.calls, 3)
    }

    func testUnavailableBiometricsAndPINSetupNeverUnlock() async {
        let fake = FakeBiometrics(); let s = store(fake)
        s.pinNeedsSetup = true
        await s.unlockWithBiometrics()
        XCTAssertTrue(s.pinLocked); XCTAssertEqual(fake.calls, 0)
        s.pinNeedsSetup = false; fake.kind = .none
        await s.unlockWithBiometrics()
        XCTAssertTrue(s.pinLocked); XCTAssertEqual(fake.calls, 0)
        fake.kind = .faceID; fake.result = false
        await s.unlockWithBiometrics()
        XCTAssertTrue(s.pinLocked)
        XCTAssertNotNil(s.pinError)
    }

    func testBackgroundCancelsPendingAuthenticationAndLateSuccessCannotUnlock() async {
        let fake = FakeBiometrics(); fake.delayed = true
        let s = store(fake)
        let task = Task { await s.unlockWithBiometrics() }
        for _ in 0..<100 where fake.continuation == nil { await Task.yield() }
        XCTAssertNotNil(fake.continuation)
        s.didEnterBackground()
        fake.continuation?.resume(returning: true)
        await task.value
        XCTAssertTrue(s.pinLocked)
        XCTAssertFalse(s.biometricInProgress)
        XCTAssertEqual(fake.cancellations, 1)
    }

    func testBackgroundCancelsTradeApprovalWithoutRelockingTheSession() async {
        let fake = FakeBiometrics()
        fake.delayed = true
        let store = store(fake)
        store.pinLocked = false
        let approval = Task { await store.authorizeTradeConfirmation() }
        for _ in 0..<100 where fake.continuation == nil { await Task.yield() }
        XCTAssertNotNil(fake.continuation)
        store.didEnterBackground()
        fake.continuation?.resume(returning: true)
        let accepted = await approval.value
        XCTAssertFalse(accepted)
        XCTAssertFalse(store.pinLocked)
    }

    func testPreviousAccountBiometricResultCannotUnlockNewAccount() async {
        let fake = FakeBiometrics(); fake.delayed = true
        let s = store(fake)
        s.be.baseURL = "https://biometric-test-\(UUID().uuidString).example"
        let task = Task { await s.unlockWithBiometrics() }
        for _ in 0..<100 where fake.continuation == nil { await Task.yield() }
        XCTAssertNotNil(fake.continuation)
        s.invalidateSession()
        s.accountUser = BUser(id: "different-user", username: "bob")
        fake.continuation?.resume(returning: true)
        await task.value
        XCTAssertTrue(s.pinLocked)
        XCTAssertEqual(s.accountUser?.id, "different-user")
    }

    func testTradeConfirmationRequiresBiometricsWithoutUnlockingOrLockingSession() async {
        let fake = FakeBiometrics()
        let s = store(fake)
        s.pinLocked = false

        let accepted = await s.authorizeTradeConfirmation()
        XCTAssertTrue(accepted)
        XCTAssertEqual(fake.calls, 1)
        XCTAssertEqual(fake.reasons, ["Подтвердить торговую операцию в T-Bonds"])
        XCTAssertFalse(s.pinLocked)
        XCTAssertFalse(s.biometricInProgress)

        fake.result = false
        let rejected = await s.authorizeTradeConfirmation()
        XCTAssertFalse(rejected)
        XCTAssertEqual(fake.calls, 2)
        XCTAssertFalse(s.pinLocked)
    }

    func testTradeConfirmationFallsBackToManualButtonWhenBiometricsUnavailable() async {
        let fake = FakeBiometrics(); fake.kind = .none
        let s = store(fake)
        s.pinLocked = false

        let accepted = await s.authorizeTradeConfirmation()
        XCTAssertTrue(accepted)
        XCTAssertEqual(fake.calls, 0)
        XCTAssertEqual(s.biometricKind, .none)
    }
}
