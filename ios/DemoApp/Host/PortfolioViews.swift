import SwiftUI
import BondAgentKit

// Вкладка «Портфель» и её экраны в том же виде, что в Т-Инвестициях:
// главная со счетами, «Пополнить», «Операции», «Аналитика», «Избранное».

struct FlagAva: View {
    var size: CGFloat = 44
    var body: some View {
        VStack(spacing: 0) { Color.white; Color(hex: 0x1C57C8); Color(hex: 0xE4032E) }
            .frame(width: size, height: size).clipShape(Circle())
    }
}

/// Щит Т-Инвестиций из исходной иконки приложения.
struct ShieldLogo: View {
    private let size: CGFloat = 28

    var body: some View {
        // В PNG 517×517 щит занимает квадрат 287×287 с верхним краем на y = 129.
        Image("TInvestmentsLogo")
            .resizable()
            .frame(width: size * 517 / 287, height: size * 517 / 287)
            .offset(y: -size * 14 / 287)
            .frame(width: size, height: size)
            .clipShape(ShieldOutline())
            .frame(width: 44, height: 40)
            .accessibilityLabel("Т-Инвестиции")
    }
}

private struct ShieldOutline: Shape {
    func path(in rect: CGRect) -> Path {
        func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            CGPoint(x: rect.minX + x * rect.width, y: rect.minY + y * rect.height)
        }

        var path = Path()
        path.move(to: point(0, 0))
        path.addLine(to: point(1, 0))
        path.addLine(to: point(1, 0.5))
        path.addCurve(to: point(0.79, 0.83), control1: point(1, 0.65), control2: point(0.91, 0.77))
        path.addLine(to: point(0.5, 1))
        path.addLine(to: point(0.21, 0.83))
        path.addCurve(to: point(0, 0.5), control1: point(0.09, 0.77), control2: point(0, 0.65))
        path.closeSubpath()
        return path
    }
}

// MARK: - Главная

struct PortfolioView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @State private var compact = false
    @State private var promo = true
    @State private var hint = true

    var body: some View {
        let agentVal = s.usesServerAccount ? 0 : (s.metrics()?.val ?? 0)
        let gain = s.usesServerAccount ? s.tradingAccountGain : (s.acc.map { agentVal - $0.dep } ?? 0)
        let balance = s.usesServerAccount ? s.connectedAccountTotal : shell.broker + agentVal
        let total = balance ?? 0
        let showsGain = balance != nil && (!s.usesServerAccount || s.connectedAccountGain != nil)
        let gainPct = total - gain > 0 ? gain / (total - gain) * 100 : 0
        let deltaText = abs(gain) < 0.005 ? "0 ₽ · 0%" : "\(signedRub(gain)) · \(numT(abs(gainPct), 2))%"
        let deltaColor: Color = gain > 0.005 ? T.green : gain < -0.005 ? T.red : T.muted

        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Capsule().fill(Color(hex: 0x3A3A3C)).frame(width: 34, height: 5).frame(maxWidth: .infinity).padding(.top, 6)
                HStack {
                    Button { s.showToast() } label: { Image(systemName: "gift.fill").font(.system(size: 22, weight: .semibold)).foregroundStyle(Color(hex: 0xD1D1D6)) }
                    Spacer()
                    ShieldLogo()
                    Spacer()
                    Button { s.showToast() } label: { Image(systemName: "bell.fill").font(.system(size: 21, weight: .semibold)).foregroundStyle(Color(hex: 0xD1D1D6)) }
                }
                .buttonStyle(.plain).padding(.horizontal, 10).padding(.top, 6)

                HStack(spacing: 8) { Image(systemName: "magnifyingglass").font(.system(size: 16, weight: .semibold)); Text("Бумага, инвестор, пост"); Spacer() }
                    .font(.app(16)).foregroundStyle(T.muted).padding(.horizontal, 12).frame(height: 38)
                    .background(T.card).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))

                // Отступы и размеры сняты с главной Т‑Инвестиций.
                Card(padding: 20, spacing: 22) {
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 4) {
                            if balance == nil && s.isRefreshingHomeAccount {
                                RoundedRectangle(cornerRadius: 6).fill(Color(hex: 0x454548)).frame(width: 120, height: 25)
                                    .padding(.vertical, 6)
                                    .portfolioLoadingPulse(true)
                                    .accessibilityLabel("Загружаем баланс")
                            } else {
                                Text(balance.map(rubT) ?? "—").font(.app(30, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                                    .portfolioLoadingPulse(s.isRefreshingHomeAccount)
                                    .accessibilityHint(s.isRefreshingHomeAccount ? "Баланс обновляется" : "")
                            }
                            (Text(deltaText).foregroundColor(deltaColor) + Text("  за все время").foregroundColor(T.muted))
                                .font(.app(15.3, .medium))
                                .opacity(showsGain ? 1 : 0)
                                .portfolioLoadingPulse(s.isRefreshingHomeAccount && showsGain)
                                .accessibilityHidden(!showsGain)
                        }
                        Spacer()
                        Image(systemName: "dollarsign").font(.system(size: 24, weight: .bold)).foregroundStyle(Color(hex: 0x636366)).padding(.top, 4)
                    }
                    .padding(.top, -6.5)
                    HStack(alignment: .top, spacing: 12) {
                        action("plus.circle.fill", "Пополнить") { shell.topUpSheet = true }
                        action("clock.fill", "Операции") { if s.usesServerAccount { shell.open(.orders) } else { shell.portfolioPath.append(.operations) } }
                        action("chart.pie.fill", "Аналитика") { if s.usesServerAccount { shell.open(.sandboxPortfolio) } else { shell.portfolioPath.append(.analytics) } }
                        action("star.fill", "Избранное") { shell.portfolioPath.append(.favorites) }
                    }
                    .padding(.bottom, -1)
                }

                if promo {
                    AgentPortfolioPromo { withAnimation { promo = false } }
                        .padding(.vertical, 4)
                }

                if !s.usesServerAccount { AgentAccountCard() }

                if s.usesServerAccount { SandboxCard() }

                if !s.usesServerAccount {
                Card(spacing: 22) {
                    AccountHead(value: rubT(shell.broker), delta: "0 ₽ · 0%", color: T.muted, name: HostStore.brokerName) { s.showToast() }
                    HStack(spacing: 16) {
                        FlagAva()
                        Text("Рубль").font(.app(17, .semibold))
                        Spacer()
                        Text(rubT(shell.broker)).font(.app(17))
                    }
                    if hint {
                        HStack(spacing: 16) {
                            Image(systemName: "hand.tap.fill").font(.system(size: 18, weight: .semibold)).foregroundStyle(Color(hex: 0xD1D1D6))
                                .frame(width: 44, height: 44).background(Circle().fill(T.card2))
                            Text("Зажмите актив, чтобы купить\nили продать его").font(.app(17)).fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 0)
                            Button { withAnimation { hint = false } } label: { Image(systemName: "xmark").font(.system(size: 13, weight: .bold)).foregroundStyle(T.muted).frame(width: 30, height: 30) }
                                .buttonStyle(.plain).accessibilityLabel("Скрыть подсказку")
                        }
                    }
                }
                }

                Card(spacing: 24) {
                    Text("Хочу").font(F.h3)
                    VStack(spacing: 28) {
                        wish(AnyView(agentWish), "Собрать портфель облигаций\nс агентом") { shell.tab = .buy; shell.buyPath = [.agent(.strategy)] }
                        wish(AnyView(wishArt("wish-stocks")), "Выбрать акции\nс потенциалом роста") { s.showToast() }
                        wish(AnyView(wishArt("wish-safe")), "Инвестировать без риска уйти в минус") { shell.tab = .buy; shell.buyPath = [.bonds] }
                    }
                    CardButton("Показать еще") { s.showToast() }
                }

                WideButton("Открыть новый счет или продукт") { shell.tab = .buy; shell.buyPath = [] }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .onScrollGeometryChange(for: Bool.self) { $0.contentOffset.y > 170 } action: { _, v in withAnimation(.easeOut(duration: 0.15)) { compact = v } }
        .padding(.top, 1)
        .overlay(alignment: .top) {
            if compact {
                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("Главная").font(.app(17, .semibold))
                        Spacer()
                        Image(systemName: "bell.fill").font(.system(size: 19, weight: .semibold)).foregroundStyle(Color(hex: 0xD1D1D6))
                    }
                    HStack(alignment: .bottom) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(balance.map(rubT) ?? "—").font(.app(14, .semibold))
                            if balance != nil && (!s.usesServerAccount || s.connectedAccountGain != nil) { Text(deltaText).font(.app(14)).foregroundStyle(deltaColor) }
                        }
                        Spacer()
                        Text("за все время").font(.app(14, .medium)).foregroundStyle(T.muted)
                    }
                }
                .padding(.horizontal, 16).padding(.top, 6).padding(.bottom, 10)
                .background(Color.black.ignoresSafeArea(edges: .top))
                .transition(.opacity)
            }
        }
        .background(Color.black)
        .refreshable { if s.usesServerAccount { await s.refreshTradingAccount() } }
        .toolbar(.hidden, for: .navigationBar)
    }

    private func action(_ icon: String, _ label: String, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            VStack(spacing: 3.5) {
                Image(systemName: icon).font(.system(size: 21, weight: .semibold)).foregroundStyle(Color(hex: 0xE5E5EA))
                    .frame(maxWidth: .infinity).frame(height: 48)
                    .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                Text(label).font(.app(11.3)).foregroundStyle(.white).lineLimit(1).minimumScaleFactor(0.85)
            }
        }.buttonStyle(PressStyle())
    }

    /// Картинка раздела «Хочу» из каталога Т-Инвестиций: предмет на белом постаменте, плитка 80 pt.
    private func wishArt(_ name: String) -> some View {
        Image(name).resizable().interpolation(.high).frame(width: 80, height: 80)
    }

    /// Вход к агенту в той же стилистике: тот же постамент, на нём объёмный знак T-Bonds.
    private var agentWish: some View {
        ZStack {
            wishArt("wish-pedestal")
            // Тень знака на постаменте.
            Ellipse().fill(Color.black.opacity(0.3)).frame(width: 36, height: 7).blur(radius: 2.5).offset(x: 9, y: 23.5)
            AgentCoin3D(size: 68, turned: true).offset(y: -2)
        }
        .frame(width: 80, height: 80)
    }

    private func wish(_ art: AnyView, _ text: String, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            HStack(spacing: 20) {
                art.frame(width: 80, height: 80)
                    .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
                Text(text).font(.app(17)).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .foregroundStyle(.white).contentShape(Rectangle())
        }.buttonStyle(PressStyle())
    }
}

// MARK: - Пополнить

struct TopUpSheet: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @Environment(\.dismiss) private var dismiss
    @State private var amount = ""
    @State private var banner = true
    @State private var toSandbox = false
    @FocusState private var focus: Bool

    var body: some View {
        let v = Double(Int(amount.filter(\.isNumber)) ?? 0)
        let sandbox = s.beAccounts.first { $0.id == s.beSelected }
        let short = !toSandbox && v > shell.black
        VStack(alignment: .leading, spacing: 18) {
            ZStack {
                Text("Пополнить").font(.app(17, .semibold))
                HStack { Button("Закрыть") { dismiss() }.font(.app(17)).foregroundStyle(.white); Spacer() }
            }
            .padding(.top, 22).padding(.bottom, 6)

            box("с Black", rub2(shell.black)) { s.showToast() }
            box(toSandbox ? "на счёт \(sandbox?.name.isEmpty == false ? sandbox!.name : "T-Bonds")" : "на Брокерский счет RUB", toSandbox ? rubT(sandbox?.balance ?? 0) : rubT(shell.broker)) {
                if sandbox != nil { withAnimation { toSandbox.toggle() } } else { s.showToast() }
            }

            if banner {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Пополняйте брокерские счета\nавтоматически").font(.app(18, .bold))
                    Text("Настройте регулярное пополнение счёта.\nСколько и как часто — выберите сами").font(.app(14)).foregroundStyle(Color.white.opacity(0.85))
                }
                .padding(20).frame(maxWidth: .infinity, alignment: .leading)
                .background(LinearGradient(colors: [Color(hex: 0x3F7BE0), Color(hex: 0x74A9F0), Color(hex: 0x9CC8FA)], startPoint: .leading, endPoint: .trailing))
                .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
                .overlay(alignment: .topTrailing) {
                    Button { withAnimation { banner = false } } label: {
                        Image(systemName: "xmark").font(.system(size: 10, weight: .heavy)).foregroundStyle(.white)
                            .frame(width: 24, height: 24).background(Circle().fill(Color(hex: 0x2C5FB8)))
                    }.buttonStyle(.plain).padding(14).accessibilityLabel("Скрыть баннер")
                }
            }

            VStack(spacing: 14) {
                HStack(spacing: 8) {
                    TextField("", text: $amount, prompt: Text("Сумма").foregroundStyle(T.muted))
                        .font(.app(18)).keyboardType(.numberPad).focused($focus)
                    quick(1_000); quick(5_000)
                }
                Rectangle().fill(T.sep).frame(height: 0.5)
                if short { Text("На карте не хватает \(rub(v - shell.black))").font(.app(14)).foregroundStyle(T.orange).frame(maxWidth: .infinity, alignment: .leading) }
            }
            .padding(.top, 14)

            PrimaryButton("Пополнить", disabled: short) {
                guard v >= 1 else { focus = true; return }
                if toSandbox { s.bePayIn(Int(v)) } else { shell.topUp(v) }
                dismiss()
            }
            .padding(.top, 56)
            Button { s.showToast() } label: { Text("Настроить автопополнение").font(.app(17)).foregroundStyle(T.blue).frame(maxWidth: .infinity, minHeight: 44) }
                .buttonStyle(.plain).padding(.top, 6)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .scrollDismissesKeyboard(.interactively)
    }

    private func box(_ label: String, _ value: String, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            HStack {
                VStack(alignment: .leading, spacing: 6) {
                    Text(label).font(.app(16)).foregroundStyle(Color(hex: 0xAEAEB2))
                    Text(value).font(.app(28, .bold))
                }
                Spacer()
                Image(systemName: "chevron.down").font(.system(size: 14, weight: .bold)).foregroundStyle(Color(hex: 0xD1D1D6))
            }
            .foregroundStyle(.white).padding(.horizontal, 24).padding(.vertical, 22)
            .background(LinearGradient(colors: [Color(hex: 0x4C4C4F), Color(hex: 0x333336)], startPoint: .top, endPoint: .bottom))
            .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        }.buttonStyle(PressStyle())
    }

    private func quick(_ n: Int) -> some View {
        Button { amount = "\((Int(amount.filter(\.isNumber)) ?? 0) + n)" } label: {
            Text("+ \(n / 1000) 000").font(.app(14, .semibold)).foregroundStyle(.white)
                .padding(.horizontal, 16).frame(height: 36).background(T.card2).clipShape(Capsule())
        }.buttonStyle(PressStyle())
    }
}

// MARK: - Операции

struct OperationsView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @State private var mode = "ops"
    @State private var filter = "Все"
    private let row1 = ["Все", "Сделки", "Комиссии", "Налоги", "Вармаржа"]
    private let row2 = ["Дивиденды и купоны", "Пополнения", "Выводы", "Другое"]

    var body: some View {
        let list = shell.ops.filter { filter == "Все" || $0.kind.rawValue == filter }
        let days = Dictionary(grouping: list) { Calendar.current.startOfDay(for: $0.date) }.sorted { $0.key > $1.key }
        VStack(spacing: 0) {
            BackBar()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    HStack(spacing: 0) { seg("Операции", "ops"); seg("Активные заявки", "active") }
                        .padding(3).background(T.card).clipShape(Capsule())
                    if mode == "ops" {
                        ScrollView(.horizontal, showsIndicators: false) {
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(spacing: 8) { ForEach(row1, id: \.self) { chip($0) } }
                                HStack(spacing: 8) { ForEach(row2, id: \.self) { chip($0) } }
                            }
                        }
                        .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)
                        if days.isEmpty { Text("Операций пока нет").font(.app(16)).foregroundStyle(T.muted).frame(maxWidth: .infinity).padding(.top, 60) }
                        ForEach(days, id: \.key) { day, ops in
                            Text(dayTitle(day)).font(F.h3).padding(.top, 10)
                            ForEach(ops) { o in opRow(o) }
                        }
                    } else {
                        VStack(spacing: 14) {
                            Text("Активных заявок нет").font(.app(17, .semibold))
                            Text("Активных заявок нет").font(.app(15)).foregroundStyle(T.muted).multilineTextAlignment(.center)
                            if s.beOnline { CardButton("Активные заявки") { shell.portfolioPath.append(.agent(.orders)) } }
                        }
                        .frame(maxWidth: .infinity).padding(.top, 80)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }

    private func seg(_ t: String, _ k: String) -> some View {
        Button { withAnimation(.easeOut(duration: 0.15)) { mode = k } } label: {
            Text(t).font(.app(15, .medium)).foregroundStyle(.white).frame(maxWidth: .infinity, minHeight: 30)
                .background(mode == k ? Color(hex: 0x636366) : Color.clear).clipShape(Capsule())
        }.buttonStyle(.plain)
    }

    private func chip(_ t: String) -> some View {
        Button { withAnimation(.easeOut(duration: 0.15)) { filter = t } } label: {
            Text(t).font(.app(14, .semibold)).foregroundStyle(filter == t ? Color.black : Color.white)
                .padding(.horizontal, 14).frame(height: 32).background(filter == t ? Color.white : T.card).clipShape(Capsule())
        }.buttonStyle(.plain)
    }

    private func opRow(_ o: Op) -> some View {
        HStack(alignment: .top, spacing: 16) {
            Group {
                if let id = o.bond { BondAva(b: B(id), size: 42) }
                else if o.kind == .topup || o.kind == .withdraw { Color.clear.frame(width: 42, height: 42) }
                else { AgentAva(size: 42) }
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(o.title).font(.app(17, .semibold)).lineLimit(1)
                Text(o.account).font(.app(14)).foregroundStyle(T.muted)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 3) {
                Text(signedRub(o.amount)).font(.app(17)).foregroundStyle(o.amount > 0 ? T.green : .white)
                if let n = o.note { Text(n).font(.app(14)).foregroundStyle(T.green) }
            }
        }
        .padding(.vertical, 12)
    }

    private func dayTitle(_ d: Date) -> String {
        let f = DateFormatter(); f.locale = Locale(identifier: "ru_RU"); f.dateFormat = "d MMMM yyyy"
        return f.string(from: d)
    }
}

// MARK: - Аналитика

struct AnalyticsView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @State private var scope = "all"
    @State private var period = "Месяц"

    var body: some View {
        let agentVal = s.metrics()?.val ?? 0
        let hasAgent = s.acc != nil
        let value = (scope == "broker" ? shell.broker : scope == "agent" ? agentVal : shell.broker + agentVal + s.tradingAccountTotal).rounded()
        let bars = series(agentVal: agentVal)
        let months = monthNames()
        let pays = payouts()
        VStack(spacing: 0) {
            BackBar {
                EmptyView()
            }
            .overlay {
                Menu {
                    Button("Все счета") { scope = "all" }
                    Button(HostStore.brokerName) { scope = "broker" }
                    if hasAgent { Button(AppStore.agentName) { scope = "agent" } }
                } label: {
                    HStack(spacing: 8) {
                        Text(scope == "broker" ? HostStore.brokerName : scope == "agent" ? AppStore.agentName : "Все счета").font(.app(14, .semibold))
                        Image(systemName: "arrowtriangle.down.fill").font(.system(size: 8))
                    }
                    .foregroundStyle(.white).padding(.horizontal, 16).frame(height: 36).background(T.card).clipShape(Capsule())
                }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    Text("Аналитика").font(.app(34, .bold))
                    Card(padding: 18, spacing: 16) {
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(rubT(value)).font(.app(20, .bold))
                                Text("Стоимость портфеля").font(.app(16))
                            }
                            Spacer()
                            Text("₽").font(.app(16, .bold)).foregroundStyle(Color(hex: 0x6FA6FF))
                                .frame(width: 34, height: 34).background(Circle().fill(T.card2))
                        }
                        chart(bars, value)
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                Image(systemName: "calendar").font(.system(size: 14, weight: .semibold)).frame(width: 38, height: 32).background(T.card2).clipShape(Capsule())
                                ForEach(["День", "Месяц", "6 мес", "12 мес", "2026"], id: \.self) { p in
                                    Button { withAnimation(.easeOut(duration: 0.2)) { period = p } } label: {
                                        Text(p).font(.app(14, .semibold)).foregroundStyle(period == p ? Color.black : Color.white)
                                            .padding(.horizontal, 14).frame(height: 32).background(period == p ? Color.white : T.card2).clipShape(Capsule())
                                    }.buttonStyle(.plain)
                                }
                            }
                        }
                        CardButton("Посмотреть все") { shell.portfolioPath.append(.operations) }
                    }

                    Card(spacing: 18) {
                        Text("Будущие выплаты").font(F.h3)
                        let total = pays.reduce(0, +)
                        if total > 0 {
                            let mx = max(pays.max() ?? 0, 1)
                            HStack(alignment: .bottom, spacing: 10) {
                                ForEach(Array(months.enumerated()), id: \.offset) { i, name in
                                    VStack(spacing: 8) {
                                        if pays[i] > 0 {
                                            Text(short(pays[i])).font(.app(11)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.7)
                                        }
                                        RoundedRectangle(cornerRadius: 6, style: .continuous)
                                            .fill(Color(hex: 0x5B9BF8))
                                            .frame(height: pays[i] > 0 ? 12 + 68 * pays[i] / mx : 3)
                                            .opacity(pays[i] > 0 ? 1 : 0.35)
                                        Text(name).font(.app(12)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.8)
                                    }
                                    .frame(maxWidth: .infinity)
                                }
                            }
                            .frame(height: 124, alignment: .bottom)
                            HStack { Text("Купоны за 7 месяцев, до налога").font(.app(16)); Spacer(); Text("≈ \(rub(total))").font(.app(16, .semibold)).foregroundStyle(T.green) }
                        } else {
                            HStack(spacing: 14) {
                                Image(systemName: "calendar.badge.clock").font(.system(size: 22, weight: .semibold)).foregroundStyle(T.muted)
                                    .frame(width: 44, height: 44).background(Circle().fill(T.card2))
                                VStack(alignment: .leading, spacing: 3) {
                                    Text("Выплат пока нет").font(.app(17, .semibold))
                                    Text(scope == "broker" ? "На брокерском счёте только рубли — купоны появятся, когда купите облигации."
                                                           : "Купоны появятся здесь, когда в портфеле будут облигации.")
                                        .font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                        Button { shell.tab = .buy; shell.buyPath = [.agent(.strategy)] } label: {
                            HStack(spacing: 14) {
                                HStack(spacing: -12) {
                                    ForEach(["ofz35", "sm11", "tlk1"], id: \.self) { BondAva(b: B($0), size: 38).overlay(Circle().stroke(T.card2, lineWidth: 2)) }
                                }
                                Text("Что купить, чтобы\nполучать купоны").font(.app(16)).multilineTextAlignment(.leading)
                                Spacer(minLength: 0)
                                Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted)
                            }
                            .foregroundStyle(.white).padding(16).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                        }.buttonStyle(PressStyle())
                    }

                    Card(spacing: 14) {
                        Text("Структура портфеля").font(F.h3)
                        if let a = s.acc, scope != "broker" { CompBars(hold: a.hold, mode: "a") }
                        if scope != "agent" {
                            HStack(spacing: 14) { FlagAva(size: 38); Text("Рубли").font(.app(17)); Spacer(); Text(rubT(shell.broker)).font(.app(17)) }
                        }
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }

    private func chart(_ bars: [Double], _ value: Double) -> some View {
        // Высота столбца пропорциональна стоимости от нуля: пополнения и покупки видны ступеньками.
        let mx = max(bars.max() ?? 1, 1)
        return GeometryReader { g in
            let h = g.size.height - 26
            ZStack(alignment: .bottomLeading) {
                HStack(alignment: .bottom, spacing: 2) {
                    ForEach(Array(bars.enumerated()), id: \.offset) { _, v in
                        RoundedRectangle(cornerRadius: 2, style: .continuous).fill(Color(hex: 0x5B9BF8))
                            .frame(height: max(3, h * v / mx))
                            .opacity(v > 0 ? 1 : 0.35)
                    }
                }
                Path { p in p.move(to: CGPoint(x: 0, y: 26)); p.addLine(to: CGPoint(x: g.size.width, y: 26)) }
                    .stroke(Color(hex: 0x8E8E93), style: StrokeStyle(lineWidth: 1, dash: [2, 3]))
                Text(rubT(mx.rounded())).font(.app(11)).foregroundStyle(T.muted)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topTrailing).padding(.top, 8)
            }
        }
        .frame(height: 250)
    }

    /// Моменты столбцов выбранного периода, последний — сейчас.
    private func barDates() -> [Date] {
        let cal = Calendar.current, now = Date()
        switch period {
        case "День": return (0..<24).map { now.addingTimeInterval(-Double(23 - $0) * 3600) }
        case "6 мес": return (0..<26).map { cal.date(byAdding: .weekOfYear, value: $0 - 25, to: now)! }
        case "12 мес": return (0..<12).map { cal.date(byAdding: .month, value: $0 - 11, to: now)! }
        case "2026":
            let m = cal.component(.month, from: now)
            return (1...m).map { i in i == m ? now : cal.date(from: DateComponents(year: cal.component(.year, from: now), month: i + 1, day: 1))!.addingTimeInterval(-1) }
        default: return (0..<30).map { cal.date(byAdding: .day, value: $0 - 29, to: now)! }
        }
    }

    /// Стоимость счетов на дату каждого столбца по истории операций:
    /// брокерский счёт — текущий остаток минус операции после этой даты;
    /// счёт агента — с даты первой операции, от вложенной суммы к текущей стоимости с колебаниями цен облигаций.
    private func series(agentVal: Double) -> [Double] {
        let dates = barDates()
        let brokerOps = shell.ops.filter { $0.account == HostStore.brokerName }
        let agentStart = shell.ops.filter { $0.account == AppStore.agentName }.map(\.date).min()
        let dep = s.acc?.dep ?? agentVal
        var rng = RNG(s: UInt64(dates.count) &* 7919 &+ 17)
        let span = max(dates.last!.timeIntervalSince(agentStart ?? dates.last!), 1)
        return dates.enumerated().map { i, t in
            var v = 0.0
            if scope != "agent" {
                v += shell.broker - brokerOps.filter { $0.date > t }.reduce(0) { $0 + $1.amount }
            }
            if scope != "broker", let start = agentStart, s.acc != nil, t >= start {
                let last = i == dates.count - 1
                let f = min(max(t.timeIntervalSince(start) / span, 0), 1)
                let wobble = last ? 0 : rng.gauss() * 0.0015 * dep
                v += last ? agentVal : dep + (agentVal - dep) * f + wobble
            }
            return max(v, 0)
        }
    }

    /// Подписи семи месяцев начиная с текущего: «Нояб.», «Дек.», …
    private func monthNames() -> [String] {
        let f = DateFormatter(); f.locale = Locale(identifier: "ru_RU"); f.dateFormat = "LLL"
        let cal = Calendar.current
        return (0..<7).map { i in
            let t = f.string(from: cal.date(byAdding: .month, value: i, to: Date())!).replacingOccurrences(of: ".", with: "")
            return t.prefix(1).uppercased() + t.dropFirst()
        }
    }

    private func short(_ v: Double) -> String { v >= 1000 ? "\(num(v / 1000, v >= 10_000 ? 0 : 1)) тыс" : "\(Int(v.rounded()))" }

    /// Купоны по месяцам из графика выплат счёта агента.
    private func payouts() -> [Double] {
        guard scope != "broker" else { return Array(repeating: 0, count: 7) }
        let cal = Calendar.current, now = Date()
        let base = cal.component(.year, from: now) * 12 + cal.component(.month, from: now)
        var out = Array(repeating: 0.0, count: 7)
        for p in s.payoutSchedule(months: 7) {
            let i = cal.component(.year, from: p.date) * 12 + cal.component(.month, from: p.date) - base
            if (0..<7).contains(i) { out[i] += p.amount }
        }
        return out
    }
}

// MARK: - Избранное

struct FavoritesView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    var body: some View {
        VStack(spacing: 0) {
            BackBar(title: "Избранное")
            if shell.favs.isEmpty {
                VStack(spacing: 14) {
                    ZStack {
                        Circle().fill(LinearGradient(colors: [Color(hex: 0x1F1F24), Color(hex: 0x3C3C46)], startPoint: .top, endPoint: .bottom)).frame(width: 168, height: 168)
                        Image(systemName: "folder.fill").font(.system(size: 78)).foregroundStyle(LinearGradient(colors: [Color(hex: 0xB9B9C6), Color(hex: 0x74748A)], startPoint: .topLeading, endPoint: .bottomTrailing))
                        Rectangle().fill(T.yellow).frame(width: 84, height: 8).rotationEffect(.degrees(14)).offset(x: 6, y: -14)
                        Image(systemName: "plus").font(.system(size: 30, weight: .heavy)).foregroundStyle(T.yellow).offset(x: -48, y: 22)
                    }
                    .padding(.bottom, 10)
                    Text("Здесь пока ничего нет").font(.app(17, .semibold))
                    Text("Отмечайте активы звездочкой, чтобы добавить\nв избранное").font(.app(15)).foregroundStyle(T.muted).multilineTextAlignment(.center)
                    Button { shell.tab = .buy; shell.buyPath = [.bonds] } label: {
                        Text("К активам").font(.app(16)).foregroundStyle(T.blue).padding(.horizontal, 20).frame(height: 46)
                            .background(T.card).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }.buttonStyle(PressStyle()).padding(.top, 10)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity).padding(.horizontal, 24)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(shell.favs, id: \.self) { key in
                            if key == "agent" {
                                Button { shell.tab = .buy; shell.buyPath = [.agent(.strategy)] } label: {
                                    HStack(spacing: 14) {
                                        AgentAva(size: 42)
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(AppStore.agentName).font(.app(17, .medium))
                                            Text("Агент по облигациям").font(.app(14)).foregroundStyle(T.muted)
                                        }
                                        Spacer()
                                        Text(s.profileName ?? "").font(.app(15)).foregroundStyle(T.muted)
                                    }
                                    .foregroundStyle(.white).padding(.vertical, 18).contentShape(Rectangle())
                                }.buttonStyle(PressStyle())
                            } else if UB[key] != nil {
                                Button { shell.tab = .buy; shell.buyPath = [.bond(key)] } label: { BondListRow(b: B(key)).padding(.vertical, 18) }.buttonStyle(PressStyle())
                            }
                        }
                    }
                    .padding(.horizontal, 16).padding(.top, 8)
                }
                .scrollIndicators(.hidden)
            }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }
}
