import SwiftUI

// Экран «Уведомления агента»: о каких событиях по счёту агент сообщает и когда.
// Счёт сервер сверяет всегда; здесь включаются проверки по правилам клиента и пуши о находках.
// Сверху один ответ — включены ли уведомления. Ниже строки: о чём сообщать, параметры и доставка.
// Значения выбираются в шторках из готовых вариантов. Сохранение настроек сделок не запускает.
// Для реального счёта сервер применяет только недельные сигналы риска, пуши и тихие часы — остальное скрыто.
// О предложении со сделками по реальному счёту пуш приходит всегда, пока уведомления включены.

struct MonitoringSettingsView: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @StateObject private var editor = MonitoringSettingsEditor()
    @State private var chosenAccount: String?
    @State private var discardAction: (() -> Void)?
    @State private var askDiscard = false
    @State private var pushMessage: String?
    @State private var pushBusy = false
    @State private var choice: MonitoringChoice?

    private var accountID: String? {
        if let chosenAccount, s.beAccounts.contains(where: { $0.id == chosenAccount }) { return chosenAccount }
        return s.beSelected
    }
    private var scope: MonitoringSettingsScope? {
        guard s.beOnline, !s.tradingModeUncertain, let id = accountID,
              let mode = s.beTradingMode?.selected else { return nil }
        return MonitoringSettingsScope(session: s.sessionGeneration, trading: s.tradingGeneration,
                                       accountID: id, environment: mode)
    }
    private var ready: Bool { editor.loaded != nil && editor.scope == scope && scope != nil }
    private var locked: Bool { editor.saving || editor.loading || editor.needsReload }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                problems
                if editor.loading || (scope != nil && editor.scope != scope) {
                    ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 100)
                }
                if ready, let settings = editor.loaded {
                    let production = settings.environment == "production"
                    hero(settings).disabled(locked)
                    if s.beAccounts.count > 1 { accountRow }
                    Group {
                        checks(production: production)
                        if !production { parameters }
                        notifications(settings, production: production)
                    }
                    .disabled(locked)
                    if let message = editor.draft.validationMessage {
                        Note(text: message, icon: "exclamationmark.circle", color: T.orange)
                    }
                }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 24)
        }
        .background(Color.black).foregroundStyle(.white)
        .scrollIndicators(.hidden).scrollDismissesKeyboard(.interactively)
        .screenBar("Уведомления агента", disabled: editor.saving) { discardIfNeeded { dismiss() } }
        .safeAreaInset(edge: .bottom) {
            // Кнопка появляется вместе с несохранённой правкой.
            if ready, editor.dirty || editor.saving {
                Dock { PrimaryButton(editor.saving ? "Сохраняем…" : "Сохранить", disabled: !editor.canSave) { Task { await editor.save(store: s) } } }
            }
        }
        .animation(.easeOut(duration: 0.2), value: editor.dirty)
        .task(id: scope) {
            pushMessage = nil
            if let scope { await editor.load(scope: scope, store: s) }
            else { editor.reset() }
        }
        .task { if s.beOnline && s.beTradingMode == nil { await s.beLoadTradingPreferences() } }
        .sheet(item: $choice) { item in
            MonitoringChoiceSheet(choice: item, value: Binding(get: { editor.draft[keyPath: item.path] },
                                                               set: { editor.draft[keyPath: item.path] = $0 }))
                .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .confirmationDialog("Отменить несохранённые изменения?", isPresented: $askDiscard, titleVisibility: .visible) {
            Button("Отменить изменения", role: .destructive) { discardAction?(); discardAction = nil }
            Button("Продолжить редактирование", role: .cancel) { discardAction = nil }
        }
    }

    // MARK: состояние

    /// Что мешает открыть настройки: нет входа, счёта, режима или ответа сервера.
    @ViewBuilder private var problems: some View {
        if !s.beOnline {
            Note(text: "Войдите в аккаунт, чтобы открыть настройки.", icon: "person.crop.circle", color: T.orange)
        } else if accountID == nil {
            Note(text: "Сначала выберите счёт в разделе «Счета».", icon: "info.circle", color: T.orange)
        } else if s.beTradingMode == nil || s.tradingModeUncertain {
            Note(text: s.bePreferencesError ?? "Обновите торговый режим в профиле.", icon: "exclamationmark.circle", color: T.orange)
            CardButton(s.bePreferencesLoading ? "Загружаем режим…" : "Обновить торговый режим") {
                Task { await s.beLoadTradingPreferences() }
            }.disabled(s.bePreferencesLoading)
        }
        if let error = editor.error {
            Note(text: error, icon: "exclamationmark.circle", color: T.orange)
            CardButton("Загрузить настройки с сервера") { discardIfNeeded { reload() } }
                .disabled(editor.loading || editor.saving || scope == nil)
        }
    }

    /// Главный ответ экрана: включены ли уведомления, и кнопка, которая их включает или останавливает.
    private func hero(_ settings: BMonitoringSettingsResponse) -> some View {
        let production = settings.environment == "production"
        let status = MonitoringStatus(activation: settings.activation_status, available: settings.background_available == true,
                                      production: production, minutes: settings.settings.schedule.portfolio_minutes)
        return Card(padding: 20, spacing: 18) {
            AnswerSection(title: production ? "Реальный счёт" : "Песочница",
                          answer: status.answer, caption: status.caption) { MonitoringGlyph(sign: .bell, height: 48) }
                .accessibilityElement(children: .combine)
            switch status.action {
            case .start: CardButton(editor.saving ? "Включаем…" : "Включить", primary: true) { Task { await editor.save(store: s, start: true) } }
            case .stop:
                CardButton(editor.saving ? "Останавливаем…" : "Остановить") {
                    editor.draft.enabled = false
                    Task { await editor.save(store: s, start: false) }
                }
            case nil: EmptyView()
            }
        }
    }

    /// Счёт, к которому относятся настройки: строка нужна, когда счетов несколько.
    private var accountRow: some View {
        Card(padding: 20, spacing: 0) {
            HStack(spacing: 8) {
                Text("Счёт").font(F.body)
                Spacer(minLength: 8)
                Picker("Счёт", selection: Binding(get: { accountID ?? "" }, set: { value in discardIfNeeded { chosenAccount = value } })) {
                    ForEach(s.beAccounts) { account in Text(accountLabel(account)).tag(account.id) }
                }
                .labelsHidden().tint(T.blue).disabled(editor.saving)
            }
        }
    }

    // MARK: настройки

    private func checks(production: Bool) -> some View {
        Card(spacing: 18) {
            Text("О чём сообщать").font(F.h3)
            if production {
                // Без переключателя: решение по сделкам клиент не должен пропустить.
                VStack(alignment: .leading, spacing: 2) {
                    Text("Предложения со сделками").font(F.body)
                    Text("Всегда, пока уведомления включены").font(.app(14)).foregroundStyle(T.muted)
                }
                toggle("Сигналы риска по компаниям", "Раз в неделю по бумагам на счёте", $editor.draft.categories.portfolio_risk)
            } else {
                toggle("Риски портфеля", "Доля компании, недельные сигналы", $editor.draft.categories.portfolio_risk)
                toggle("Кредитные рейтинги", "Рейтинг ниже порога из профиля", $editor.draft.categories.ratings)
                toggle("Новости компаний", "По бумагам на счёте", $editor.draft.categories.issuer_news)
                toggle("Оферты и погашения", "Напоминание перед датой", $editor.draft.categories.payments)
                toggle("Свободные деньги", "Когда на счёте лежит больше порога", $editor.draft.categories.free_cash)
                toggle("Данные счёта", "Если счёт давно не обновлялся", $editor.draft.categories.data_availability)
            }
        }
    }

    /// Значения проверок строками: по нажатию открывается шторка с вариантами.
    private var parameters: some View {
        Card(spacing: 0) {
            Text("Параметры").font(F.h3).padding(.bottom, 6)
            // У последней строки свой нижний отступ: карточка заканчивается так же, как соседние.
            VStack(spacing: 0) {
                ForEach([MonitoringChoice.interval, .issuerShare, .reminder, .freeCash, .stale].filter { $0.shown(editor.draft) }) { choiceRow($0) }
            }
            .padding(.bottom, -10)
        }
    }

    private func notifications(_ settings: BMonitoringSettingsResponse, production: Bool) -> some View {
        Card(spacing: 18) {
            Text("Доставка").font(F.h3)
            toggle("Пуши на iPhone", settings.push_available ? "О новых событиях по счёту" : "Доставка сейчас недоступна",
                   Binding(get: { editor.draft.push_enabled }, set: { on in
                       editor.draft.push_enabled = on
                       // Включая пуши, клиент сразу разрешает их на этом iPhone.
                       if on, settings.push_available { permitPush() }
                   }))
            if editor.draft.push_enabled {
                toggle("Тихие часы", "В это время пуши не приходят", $editor.draft.schedule.quiet_hours_enabled)
                if editor.draft.schedule.quiet_hours_enabled {
                    clock("Начало", $editor.draft.schedule.quiet_start)
                    clock("Конец", $editor.draft.schedule.quiet_end)
                    timezoneRow
                }
                if !production { choiceRow(.cooldown).padding(.vertical, -14) }
                if settings.push_available, !production {
                    CardButton("Отправить тестовое уведомление") { testPush() }.disabled(pushBusy)
                }
                if let pushMessage { Text(pushMessage).font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true) }
            }
        }
    }

    private func choiceRow(_ item: MonitoringChoice) -> some View {
        Button { choice = item } label: {
            KVRow(label: item.label, value: item.text(editor.draft[keyPath: item.path]), valueColor: T.muted, chevron: true)
        }
        .buttonStyle(.plain)
    }

    private func toggle(_ title: String, _ caption: String, _ value: Binding<Bool>) -> some View {
        Toggle(isOn: value) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(F.body)
                Text(caption).font(.app(14)).foregroundStyle(T.muted)
            }.fixedSize(horizontal: false, vertical: true)
        }.tint(T.blue)
    }

    private var timezoneRow: some View {
        HStack(spacing: 8) {
            Text("Часовой пояс").font(F.body)
            Spacer(minLength: 8)
            Picker("Часовой пояс", selection: $editor.draft.schedule.timezone) {
                ForEach(Array(Set(["Europe/Kaliningrad", "Europe/Moscow", "Europe/Samara", "Asia/Yekaterinburg", "Asia/Omsk", "Asia/Krasnoyarsk", "Asia/Irkutsk", "Asia/Yakutsk", "Asia/Vladivostok", "Asia/Magadan", "Asia/Kamchatka", "UTC", TimeZone.current.identifier, editor.draft.schedule.timezone])).sorted(), id: \.self) { zone in
                    Text(Self.zoneName(zone)).tag(zone)
                }
            }
            .labelsHidden().tint(T.blue)
        }
    }

    /// Город пояса без хвоста «стандартное время»: «Москва», «Екатеринбург».
    static func zoneName(_ identifier: String) -> String {
        guard let name = TimeZone(identifier: identifier)?.localizedName(for: .generic, locale: Locale(identifier: "ru_RU")) else { return identifier }
        return name.split(separator: ",").first.map(String.init) ?? name
    }

    private func clock(_ title: String, _ value: Binding<String>) -> some View {
        // Use a fixed date/timezone: wall-clock settings must not drift with device DST.
        let calendar: Calendar = {
            var cal = Calendar(identifier: .gregorian); cal.timeZone = TimeZone(secondsFromGMT: 0)!; return cal
        }()
        return DatePicker(title, selection: Binding(get: {
            let parts = value.wrappedValue.split(separator: ":").compactMap { Int($0) }
            return calendar.date(from: DateComponents(year: 2001, month: 1, day: 1, hour: parts.first ?? 9, minute: parts.last ?? 0))!
        }, set: { date in
            let parts = calendar.dateComponents([.hour, .minute], from: date)
            value.wrappedValue = String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
        }), displayedComponents: .hourAndMinute)
        .environment(\.timeZone, calendar.timeZone).environment(\.locale, Locale(identifier: "ru_RU"))
        .font(F.body).tint(T.yellow)
    }

    private func accountLabel(_ account: BAccount) -> String {
        "\(account.name.isEmpty ? "Счёт" : account.name) · ••••\(account.id.suffix(4))"
    }
    private func reload() { if let scope { Task { await editor.load(scope: scope, store: s) } } }
    private func permitPush() {
        pushBusy = true
        Task {
            defer { pushBusy = false }
            do {
                pushMessage = try await s.requestMonitoringPush() ? nil : "Разрешите уведомления T-Bonds в настройках iPhone."
            } catch { pushMessage = error.localizedDescription }
        }
    }
    private func testPush() {
        guard let scope else { return }
        pushBusy = true
        Task {
            defer { pushBusy = false }
            do {
                _ = try await s.call { try await $0.scheduleTestAlert(scope.accountID, installation: AppStore.pushInstallationID) }
                pushMessage = "Сверните приложение. Уведомление придёт через 20 секунд."
            } catch { pushMessage = error.localizedDescription }
        }
    }
    private func discardIfNeeded(_ action: @escaping () -> Void) {
        guard !editor.saving else { return }
        if editor.dirty { discardAction = action; askDiscard = true } else { action() }
    }
}

/// Шторка выбора значения: варианты строками, выбранный отмечен галочкой.
private struct MonitoringChoiceSheet: View {
    let choice: MonitoringChoice
    @Binding var value: Int
    @Environment(\.dismiss) private var dismiss
    /// Варианты на момент открытия: своё прежнее значение остаётся в списке, пока шторка открыта.
    @State private var options: [Int]

    init(choice: MonitoringChoice, value: Binding<Int>) {
        self.choice = choice
        self._value = value
        self._options = State(initialValue: choice.options(current: value.wrappedValue))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(choice.title).font(F.h2).fixedSize(horizontal: false, vertical: true).padding(.top, 34)
            Text(choice.caption).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            Card(padding: 16, spacing: 0, bg: T.card2) {
                ForEach(Array(options.enumerated()), id: \.element) { i, option in
                    if i > 0 { Divider2() }
                    Button { withAnimation(.easeOut(duration: 0.15)) { value = option } } label: {
                        HStack(spacing: 8) {
                            Text(choice.text(option)).font(option == value ? F.bodyB : F.body)
                            Spacer(minLength: 8)
                            Image(systemName: "checkmark").font(.system(size: 14, weight: .bold))
                                .foregroundStyle(T.yellow).opacity(option == value ? 1 : 0)
                        }
                        .foregroundStyle(option == value ? Color.white : T.muted)
                        .padding(.vertical, 12).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityAddTraits(option == value ? .isSelected : [])
                }
            }
            Spacer(minLength: 0)
            PrimaryButton("Готово") { dismiss() }
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}
