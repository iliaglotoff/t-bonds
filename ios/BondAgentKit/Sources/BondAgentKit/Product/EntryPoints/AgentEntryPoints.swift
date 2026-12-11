import SwiftUI

// Точки встраивания: готовые блоки агента, которые экраны Т-Инвестиций ставят у себя.
// Каждый блок сам берёт данные из AppStore и сам открывает нужный экран продукта.

/// Кнопка агента в правом верхнем углу экрана.
public struct AgentNavButton: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        Button { s.openHub() } label: {
            HStack(spacing: 6) {
                AgentAva(size: 26)
                Text("T-Bonds").font(.app(15, .semibold)).foregroundStyle(.white)
            }
            .padding(.leading, 4).padding(.trailing, 12).frame(height: 34)
            .background(T.card2).clipShape(Capsule())
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel("T-Bonds")
    }
}

/// Небольшая кнопка-капсула для баннеров.
struct PillButton: View {
    let title: String
    var filled = true
    let action: () -> Void
    init(_ title: String, filled: Bool = true, action: @escaping () -> Void) { self.title = title; self.filled = filled; self.action = action }
    var body: some View {
        Button(action: action) {
            Text(title).font(.app(16, .semibold))
                .foregroundStyle(filled ? T.ytext : .white)
                .padding(.horizontal, 18).frame(height: 40)
                .background(filled ? T.yellow : Color.white.opacity(0.14)).clipShape(Capsule())
        }
        .buttonStyle(PressStyle())
    }
}

/// Баннер агента в разделе «Облигации», перед «Выбором Т-Инвестиций»:
/// жёлтая промо-карточка с логотипами настоящих выпусков из «Выбора» и их лучшей доходностью.
public struct AgentBondsBanner: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        let picks = Array((s.catalogScope == s.screenReadScope ? s.catalog?.picks ?? [] : []).prefix(5))
        VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .top) {
                    Text("Портфель облигаций\nпод ваш профиль").font(.app(25, .heavy)).lineSpacing(-2)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    AgentAva(size: 64).rotationEffect(.degrees(-8))
                        .shadow(color: .black.opacity(0.18), radius: 10, y: 6)
                }
                if let best = picks.map(\.yield_pct).max() {
                    HStack(spacing: 12) {
                        HStack(spacing: -10) {
                            ForEach(picks) { b in
                                BondLogo(logo: b.logo, color: b.logo_color, name: b.name, size: 34)
                                    .overlay(Circle().stroke(T.yellow, lineWidth: 2.5))
                            }
                        }
                        VStack(alignment: .leading, spacing: 0) {
                            Text("до \(pct(best, 1))").font(.app(20, .heavy))
                            Text("годовых").font(.app(13, .medium)).opacity(0.7)
                        }
                    }
                }
                HStack(spacing: 10) {
                    Button { s.open(.strategy) } label: {
                        Text("Собрать портфель").font(.app(16, .semibold)).foregroundStyle(.white)
                            .padding(.horizontal, 18).frame(height: 42).background(Color(hex: 0x1C1C1E)).clipShape(Capsule())
                    }
                    .buttonStyle(PressStyle())
                    Button { s.openAgentChat() } label: {
                        Text("Спросить агента").font(.app(16, .semibold)).foregroundStyle(T.ytext)
                            .padding(.horizontal, 18).frame(height: 42).background(Color.white.opacity(0.55)).clipShape(Capsule())
                    }
                    .buttonStyle(PressStyle())
                }
            }
            .foregroundStyle(Color(hex: 0x1C1C1E))
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                ZStack(alignment: .topTrailing) {
                    LinearGradient(colors: [Color(hex: 0xFFE55C), T.yellow, Color(hex: 0xF5BE00)], startPoint: .topLeading, endPoint: .bottomTrailing)
                    Circle().fill(.white.opacity(0.28)).frame(width: 190).offset(x: 70, y: -80)
                    Circle().fill(.white.opacity(0.16)).frame(width: 120).offset(x: 10, y: 120)
                }
            )
            .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
            .contentShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
            .onTapGesture { s.open(.strategy) }
            .accessibilityAddTraits(.isButton)
            .task(id: s.screenReadScope) { await s.loadCatalog() }
    }
}

// MARK: - Каталог «Что купить»

/// Объёмный знак агента для точек входа в приложении-хозяине: тот же медальон, что на экранах продукта.
public struct AgentCoin3D: View {
    let size: CGFloat
    /// Повёрнут на три четверти — для картинок, где знак стоит на постаменте.
    var turned = false
    public init(size: CGFloat, turned: Bool = false) { self.size = size; self.turned = turned }
    public var body: some View { ArtImage(art: turned ? .coinTurned : .coin, size: size) }
}

/// Плитка в ряду «Будущие размещения / Смарт-Процент»: ведёт на страницу стратегии.
public struct AgentCatalogTile: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        PromoTile("T-Bonds", art: AnyView(AgentAva(size: 36))) { s.open(.strategy) }
    }
}

/// Баннер в блоке «Начать инвестировать — просто».
public struct AgentCatalogBanner: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        Button { s.open(.strategy) } label: {
            Banner(eyebrow: "ОБЛИГАЦИИ С АГЕНТОМ", title: "Портфель под\nваш профиль", sub: "Агент подберёт облигации и будет следить за ними", gold: true, art: .agent, tall: true)
        }.buttonStyle(PressStyle())
    }
}

/// Большой баннер: открывает обзор T-Bonds на вкладке «Чат».
public struct AgentChatBanner: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        Button { s.openHub(tab: "Чат") } label: {
            Banner(eyebrow: "ЧАТ С АГЕНТОМ", title: "Опишите цель —\nполучите портфель", sub: "Поиск по рынку, портфель и заявки в одном чате", gold: false, art: .chat, tall: true)
        }.buttonStyle(PressStyle())
    }
}

// MARK: - Вкладка «Чат»

/// Строка агента в списке чатов: последнее сообщение и счётчик решений, которые ждут ответа.
public struct AgentChatRow: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        Button { s.openAgentChat() } label: {
            ChatListRow(ava: AnyView(AgentAva(size: 56)), title: AppStore.agentName, date: s.chat.last.map { ChatMsg.listDate($0) } ?? "",
                        text: preview, badge: s.pending.count, tag: true)
        }
        .buttonStyle(PressStyle())
    }
    private var preview: String {
        if let last = s.chat.last(where: { !$0.text.isEmpty }) { return (last.me ? "Вы: " : "") + last.text }
        return "Подберу облигации под ваш профиль и подготовлю заявку"
    }
}

// MARK: - Вкладка «Портфель»

/// Счёт агента на главной: стоимость, результат, три крупнейшие бумаги и метка о решении.
public struct AgentAccountCard: View {
    @EnvironmentObject var s: AppStore
    public init() {
    }
    public var body: some View {
        if let m = s.metrics(), let a = s.acc {
            let mk = s.market
            let gain = m.val - a.dep
            let top = a.hold.sorted { Double($0.qty) * mk.cost(B($0.id)) > Double($1.qty) * mk.cost(B($1.id)) }.prefix(3)
            Card(spacing: 22) {
                AccountHead(value: rubT(m.val.rounded()), delta: "\(signedRub(gain.rounded())) · \(num(abs(gain / max(a.dep, 1) * 100), 2))%",
                            color: gain >= 0 ? T.green : T.red, name: AppStore.agentName) { s.open(.account) }
                if !s.pending.isEmpty {
                    Button { s.open(.account) } label: { TagView(text: "Нужно решение · \(s.pending.count)", style: .red) }.buttonStyle(.plain)
                }
                ForEach(Array(top)) { h in
                    let b = B(h.id)
                    Button { s.openBond(b.id) } label: {
                        HStack(spacing: 16) {
                            BondAva(b: b, size: 44)
                            Text(b.name).font(.app(17, .semibold)).lineLimit(1)
                            Spacer(minLength: 8)
                            Text(rubT((Double(h.qty) * mk.cost(b)).rounded())).font(.app(17))
                        }
                        .foregroundStyle(.white).contentShape(Rectangle())
                    }.buttonStyle(PressStyle())
                }
                CardButton("Все \(a.hold.count) \(plural(a.hold.count, ["бумага", "бумаги", "бумаг"]))") { s.open(.account) }
            }
        }
    }
}

/// Вход в T-Bonds с главного экрана портфеля.
public struct AgentPortfolioPromo: View {
    @EnvironmentObject var s: AppStore
    let onClose: () -> Void

    public init(onClose: @escaping () -> Void) {
        self.onClose = onClose
    }

    public var body: some View {
        // Вид повторяет продуктовые баннеры главной: заголовок в две строки, короткая подпись,
        // круглая иллюстрация справа и крестик на её углу.
        ZStack(alignment: .topTrailing) {
            Button { s.open(.strategy) } label: {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 6.4) {
                        // Две строки отдельными текстами: шаг строк 21 pt, как в баннерах Т‑Инвестиций.
                        VStack(alignment: .leading, spacing: -1.1) {
                            Text("Задайте срок")
                            Text("и желаемый доход")
                        }
                        .font(.app(17, .bold)).lineLimit(1)
                        Text("T-Bonds подберет облигации под вашу цель")
                            .font(.app(14))
                            .foregroundStyle(Color(hex: 0x211E18).opacity(0.78))
                            .lineLimit(2).fixedSize(horizontal: false, vertical: true)
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    ZStack {
                        Circle().fill(LinearGradient(colors: [Color(hex: 0x2E2E31), Color(hex: 0x141416)],
                                                     startPoint: .top, endPoint: .bottom))
                        Circle().strokeBorder(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xC99A00)],
                                                             startPoint: .topLeading, endPoint: .bottomTrailing), lineWidth: 2)
                        AgentAva(size: 39)
                    }
                    .frame(width: 58, height: 58)
                }
                .padding(.leading, 16).padding(.trailing, 12).padding(.vertical, 16)
                .frame(maxWidth: .infinity, minHeight: 100)
                .contentShape(Rectangle())
            }
            .buttonStyle(PressStyle())
            .accessibilityLabel("Задайте срок и желаемый доход. T-Bonds подберет облигации под вашу цель")
            .accessibilityHint("Открывает страницу T-Bonds")
            Button(action: onClose) {
                Image(systemName: "xmark").font(.system(size: 10, weight: .bold))
                    .foregroundStyle(.white).frame(width: 20, height: 20)
                    .background(Color(hex: 0x7C7C80).opacity(0.78), in: Circle())
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .padding(.top, 2).padding(.trailing, 0)
            .buttonStyle(.plain)
            .accessibilityLabel("Скрыть баннер")
        }
        .foregroundStyle(Color(hex: 0x211E18))
        .background(LinearGradient(stops: [.init(color: Color(hex: 0xFFDD2D), location: 0),
                                           .init(color: Color(hex: 0xFFE250), location: 0.5),
                                           .init(color: Color(hex: 0xFFF4BF), location: 1)],
                                   startPoint: .leading, endPoint: .trailing))
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

// MARK: - Карточка бумаги

/// Блок агента на карточке облигации: подходит ли бумага профилю клиента и вход в чат.
public struct AgentBondCard: View {
    @EnvironmentObject var s: AppStore
    let b: Bond
    public init(b: Bond) {
        self.b = b
    }
    public var body: some View {
        Card(spacing: 12) {
            HStack(spacing: 12) {
                AgentAva(size: 44)
                VStack(alignment: .leading, spacing: 2) {
                    Text(AppStore.agentName).font(.app(17, .semibold))
                    if let d = s.decl {
                        let ok = eligible(d, b, s.market)
                        Text(ok ? "Бумага подходит вашему профилю" : "Не подходит вашему профилю").font(.app(14)).foregroundStyle(ok ? T.green : T.orange)
                    }
                }
                Spacer(minLength: 0)
            }
            CardButton("Спросить агента об этой бумаге") {
                s.chatDraft = "Расскажи про \(b.name): риски, доходность и чем можно заменить"
                s.openAgentChat()
            }
        }
    }
}
