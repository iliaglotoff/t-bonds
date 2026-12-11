import UIKit
import UserNotifications

extension AppStore {
    static let pushInstallationID: String = {
        let key = "monitoring.push.installation"
        if let value = UserDefaults.standard.string(forKey: key) { return value }
        let value = UUID().uuidString.lowercased()
        UserDefaults.standard.set(value, forKey: key)
        return value
    }()

    public func registerMonitoringPush(_ token: Data, environment: String) async throws {
        let value = token.map { String(format: "%02x", Int($0)) }.joined()
        try await call(contextBound: false) {
            try await $0.registerPushDevice(Self.pushInstallationID, token: value, environment: environment)
        }
    }

    public func unregisterMonitoringPush() async {
        try? await call(contextBound: false) { try await $0.unregisterPushDevice(Self.pushInstallationID) }
    }

    func requestMonitoringPush() async throws -> Bool {
        let granted = try await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
        if granted { UIApplication.shared.registerForRemoteNotifications() }
        return granted
    }
}
