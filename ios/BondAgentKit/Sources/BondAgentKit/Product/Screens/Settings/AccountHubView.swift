import SwiftUI

// Раздел «Профиль» нижнего меню по образцу профиля в Т-Инвестициях:
// имя клиента и «Выйти» сверху, три вкладки и плитки с функциями агента.
// Что написано на плитках и куда они ведут, решает `ProfileHub`.

public struct AccountHubView: View {
    @EnvironmentObject var s: AppStore
    @State private var tab = ProfileHub.Tab.settings.rawValue
    @State private var askSignOut = false
    @State private var askClear = false
    @State private var status = false
    /// Демо-пульт хозяина; без него плитки нет.
    private let onDemo: (() -> Void)?

    public init(onDemo: (() -> Void)? = nil) { self.onDemo = onDemo }

    private var state: ProfileHub.State {
        var state = s.profileHubState
        state.demo = onDemo != nil
        return state
    }
    private var version: String {
        let info = Bundle.main.infoDictionary
        let number = info?["CFBundleShortVersionString"] as? String ?? ""
        let build = info?["CFBundleVersion"] as? String ?? ""
        return build.isEmpty ? "T-Bonds \(number)" : "T-Bonds \(number) (\(build))"
    }

    public var body: some View {
        let state = state
        let current = ProfileHub.Tab(rawValue: tab) ?? .settings
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Spacer()
                    // Два диалога на одном виде не уживаются: этот висит на своей кнопке.
                    Button { askSignOut = true } label: {
                        Text("Выйти").font(F.body).foregroundStyle(T.blue).frame(minHeight: 44).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .confirmationDialog("Выйти из аккаунта?", isPresented: $askSignOut, titleVisibility: .visible) {
                        Button("Выйти", role: .destructive) { Task { await s.signOut() } }
                        Button("Отмена", role: .cancel) {}
                    }
                }
                HStack(spacing: 12) {
                    Text(s.accountUser?.username ?? "Профиль").font(.app(34, .bold)).lineLimit(1).minimumScaleFactor(0.6)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 8)
                    Image(systemName: "person.fill").font(.system(size: 19, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 44, height: 44).background(Circle().fill(T.card2)).accessibilityHidden(true)
                }
                Segments(items: ProfileHub.Tab.allCases.map { ($0.rawValue, $0.title) }, selected: $tab,
                         badges: Dictionary(uniqueKeysWithValues: ProfileHub.Tab.allCases.map { ($0.rawValue, ProfileHub.attention($0, state)) }))
                    .padding(.bottom, 12)
                ForEach(ProfileHub.tiles(current, state)) { tile in
                    HubTile(title: tile.title, subtitle: tile.subtitle, icon: tile.icon, attention: tile.attention) { open(tile.target) }
                }
                if current == .info {
                    Text(version).font(F.xs).foregroundStyle(T.muted).frame(maxWidth: .infinity).padding(.top, 8)
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .task {
            // Подписи плиток «Модель ИИ» и «Торговый режим» — выбранные значения с сервера.
            s.refreshBiometryAvailability()
            guard s.beOnline else { return }
            if s.beModel == nil { await s.beLoadModelPreferences() }
            if s.beTradingMode == nil { await s.beLoadTradingPreferences() }
        }
        .confirmationDialog("Очистить чат с агентом?", isPresented: $askClear, titleVisibility: .visible) {
            Button("Очистить", role: .destructive) { s.beClearChat(); s.showToast("Чат очищен") }
            Button("Отмена", role: .cancel) {}
        } message: { Text("Сообщения удалятся на этом устройстве и на сервере.") }
        .sheet(isPresented: $status) {
            FAQSheet(title: ProfileHub.statusName(qualified: state.qualified) + " инвестор",
                     text: ProfileHub.statusText(qualified: state.qualified), button: "Понятно") { status = false }
                .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
        }
    }

    private func open(_ target: ProfileHub.Target) {
        switch target {
        case .screen(let screen): s.open(screen)
        case .investmentProfile:
            // Профиль открывается здесь же, во вкладке «Профиль», а не уводит в портфель.
            if let d = s.decl { s.draft = d }
            s.open(.profile)
        case .investorStatus: status = true
        case .clearChat: askClear = true
        case .demo: onDemo?()
        }
    }
}
