import Foundation
import Combine

struct MonitoringSettingsScope: Hashable {
    let session: UUID
    let trading: UUID
    let accountID: String
    let environment: String
}

@MainActor
final class MonitoringSettingsEditor: ObservableObject {
    @Published var draft = BMonitoringSettings()
    @Published private(set) var loaded: BMonitoringSettingsResponse?
    @Published private(set) var scope: MonitoringSettingsScope?
    @Published private(set) var loading = false
    @Published private(set) var saving = false
    @Published private(set) var error: String?
    @Published private(set) var notice: String?
    @Published private(set) var needsReload = false
    private var request = UUID()

    var dirty: Bool { loaded.map { $0.settings != draft } ?? false }
    var canSave: Bool { loaded != nil && dirty && !loading && !saving && !needsReload && draft.validationMessage == nil }

    func reset() {
        request = UUID()
        scope = nil; loaded = nil; draft = BMonitoringSettings()
        loading = false; saving = false; error = nil; notice = nil; needsReload = false
    }

    func load(scope newScope: MonitoringSettingsScope, store: AppStore) async {
        reset()
        scope = newScope; loading = true
        let current = request
        defer { if request == current { loading = false } }
        do {
            let result = try await store.call { try await $0.monitoringSettings(newScope.accountID, environment: newScope.environment) }
            guard current == request, !Task.isCancelled else { return }
            try validate(result, scope: newScope)
            loaded = result; draft = result.settings
        } catch is CancellationError { }
        catch {
            guard current == request, !Task.isCancelled else { return }
            if case BackendError.http(404, _) = error {
                self.error = "На сервере ещё нет настроек мониторинга. Нужна новая версия сервера."
            } else { self.error = "Не удалось загрузить параметры: \(error.localizedDescription)" }
        }
    }

    func save(store: AppStore, start: Bool? = nil) async {
        guard (canSave || (start == true && !saving && !loading && !needsReload && draft.validationMessage == nil)),
              let loaded, let scope,
              scope.session == store.sessionGeneration, scope.trading == store.tradingGeneration else { return }
        let current = request
        var value = draft
        if let start { value.enabled = start }
        saving = true; error = nil; notice = nil
        defer { if request == current { saving = false } }
        do {
            let result = try await store.call {
                try await $0.saveMonitoringSettings(scope.accountID, environment: scope.environment,
                                                   revision: loaded.revision, settings: value, start: start)
            }
            guard current == request, !Task.isCancelled else { return }
            try validate(result, scope: scope)
            self.loaded = result; draft = result.settings
            notice = result.background_active ? "Мониторинг включён" : "Параметры сохранены"
        } catch {
            guard current == request, !Task.isCancelled,
                  scope.session == store.sessionGeneration, scope.trading == store.tradingGeneration else { return }
            // A lost PUT response may already have committed. Read before another write.
            needsReload = true
            if case BackendError.http(409, _) = error {
                self.error = "Настройки изменились на другом устройстве или сменился режим. Загрузите актуальные параметры перед сохранением."
            } else {
                self.error = "Сохранение не подтверждено. Загрузите параметры с сервера, чтобы проверить результат."
            }
        }
    }

    private func validate(_ response: BMonitoringSettingsResponse, scope: MonitoringSettingsScope) throws {
        guard response.account_id == scope.accountID, response.environment == scope.environment else {
            throw BackendError.http(409, "Ответ относится к другому счёту или режиму")
        }
    }
}
