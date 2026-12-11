import SwiftUI

struct AgentPreferencesView: View {
    enum Section { case model, trading }
    let section: Section
    @EnvironmentObject var s: AppStore

    private var loading: Bool { section == .model ? s.beModelPreferencesLoading : s.bePreferencesLoading }
    private var canChange: Bool { section == .model ? s.canChangeModelPreferences : s.canChangeAgentPreferences }
    private var error: String? { section == .model ? s.beModelPreferencesError : s.bePreferencesError }
    private var hasOptions: Bool { section == .model ? s.beModel != nil : s.beTradingMode != nil }

    private func load() async {
        if section == .model { await s.beLoadModelPreferences() }
        else { await s.beLoadTradingPreferences() }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if section == .model { modelOptions } else { tradingOptions }
                if s.bePreferencesBusy {
                    HStack(spacing: 10) { ProgressView().tint(T.yellow); Text("Сохраняем…").font(F.sm).foregroundStyle(T.muted) }
                } else if loading, hasOptions {
                    ProgressView(section == .model ? "Обновляем список моделей…" : "Обновляем торговый режим…").tint(T.yellow)
                } else if !canChange && s.beOnline && !loading {
                    Text("Дождитесь завершения текущего действия.").font(F.sm).foregroundStyle(T.muted)
                }
                if let error {
                    Note(text: error, icon: "exclamationmark.circle", color: T.orange)
                    SecondaryButton("Обновить") { Task { await load() } }
                }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 32)
        }
        .background(Color.black)
        .scrollIndicators(.hidden)
        .screenBar(section == .model ? "Модель ИИ" : "Торговый режим")
        .task { await load() }
    }

    @ViewBuilder private var modelOptions: some View {
        if let model = s.beModel {
            Card(padding: 20, spacing: 0) {
                ForEach(model.options) { option in
                    Button { Task { await s.beChooseModel(option.id) } } label: {
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(option.title).font(F.body).foregroundStyle(.white)
                                Text((option.paid ? "Платная" : "Бесплатная") + (option.id == "openai/gpt-4o-mini" ? ", по умолчанию" : ""))
                                    .font(F.sm).foregroundStyle(T.muted)
                            }
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 8)
                            if model.selected == option.id { Image(systemName: "checkmark.circle.fill").font(.system(size: 22)).foregroundStyle(T.yellow) }
                        }
                        .padding(.vertical, 12).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!s.canChangeModelPreferences)
                    .accessibilityLabel(option.title + (option.paid ? ", платная" : ", бесплатная"))
                    .accessibilityValue(model.selected == option.id ? "Выбрана" : "")
                    if option.id != model.options.last?.id { Divider2() }
                }
            }
        } else if error == nil { ProgressView("Загружаем модели…").tint(T.yellow) }
    }

    @ViewBuilder private var tradingOptions: some View {
        if let mode = s.beTradingMode {
            Card(padding: 20, spacing: 0) {
                ForEach(mode.options) { option in
                    Button { Task { await s.beChooseTradingMode(option.id) } } label: {
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(option.label).font(F.body).foregroundStyle(option.enabled ? .white : T.muted)
                                if !option.reason.isEmpty {
                                    Text(option.reason).font(F.sm).foregroundStyle(T.muted)
                                }
                            }
                            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 8)
                            if mode.selected == option.id { Image(systemName: "checkmark.circle.fill").font(.system(size: 22)).foregroundStyle(T.yellow) }
                            else if !option.enabled { Image(systemName: "lock.fill").foregroundStyle(T.muted) }
                        }
                        .padding(.vertical, 12).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!option.enabled || !s.canChangeAgentPreferences)
                    .accessibilityValue(mode.selected == option.id ? "Выбрана" : "")
                    if option.id != mode.options.last?.id { Divider2() }
                }
            }
            if mode.selected == "production" && !mode.production_trading {
                Note(text: "Реальные заявки отключены на сервере", icon: "info.circle", color: T.orange)
            }
        } else if error == nil { ProgressView("Загружаем режимы…").tint(T.yellow) }
    }
}
