import SwiftUI

// «Операции» счёта — экран повторяет раздел «Операции» Т‑Инвестиций: плашка счёта, переключатель
// «Операции / Активные заявки», фильтры в два ряда и дни с закреплённым заголовком.
// Один и тот же экран открывается с главной и стоит вкладкой в «Моём портфеле».
// Размеры и цвета сняты со снимков Т‑Инвестиций (экран 430 pt шириной).

// MARK: - Данные строки

/// Фильтр операций. Раздел строки присылает сервер; у старого сервера узнаём его по виду операции.
enum OperationFilter: String, CaseIterable, Identifiable {
    case all = "Все", trades = "Сделки", fees = "Комиссии", taxes = "Налоги", varmargin = "Вармаржа"
    case income = "Дивиденды и купоны", topUps = "Пополнения", withdrawals = "Выводы", other = "Другое"
    var id: String { rawValue }
    /// Два ряда плашек, как в Т‑Инвестициях.
    static let rows: [[OperationFilter]] = [[.all, .trades, .fees, .taxes, .varmargin], [.income, .topUps, .withdrawals, .other]]
    private var category: String? {
        switch self {
        case .all: return nil
        case .trades: return "trade"
        case .fees: return "fee"
        case .taxes: return "tax"
        case .varmargin: return "varmargin"
        case .income: return "income"
        case .topUps: return "money_in"
        case .withdrawals: return "money_out"
        case .other: return "other"
        }
    }
    func matches(_ d: BDeal) -> Bool { category.map { $0 == dealCategory(d) } ?? true }
}

/// Раздел операции: trade, fee, tax, varmargin, income, money_in, money_out, other.
func dealCategory(_ d: BDeal) -> String {
    if let category = d.category { return category }
    let kind = (d.kind ?? "").lowercased()
    if kind.hasPrefix("покупка") || kind.hasPrefix("продажа") { return "trade" }
    if kind.contains("купон") || kind.contains("дивиденд") || kind.contains("погашение") { return "income" }
    return dealIcon(d) ?? "other"
}

/// Заголовок строки: «Покупка 1 облигации ВИС ФИНАНС», «Продажа 10 акций Мечел», «Комиссия за операцию».
func operationTitle(_ d: BDeal) -> String {
    let category = dealCategory(d)
    switch category {
    case "money_in": return "Пополнение счета"
    case "money_out": return "Вывод средств"
    case "fee", "tax": return dealTitle(d, icon: category)
    default: break
    }
    let kind = d.kind ?? "Операция"
    guard let name = d.name, !name.isEmpty else { return kind }
    // У фонда считаем лоты, у остальных бумаг — штуки.
    let count = d.instrument_type == "etf" ? (d.lots ?? d.quantity ?? 0) : (d.quantity ?? 0)
    guard category == "trade", count > 0, let noun = operationNoun(d.instrument_type, count) else { return "\(kind) \(name)" }
    return "\(kind) \(count) \(noun) \(name)"
}

/// Родительный падеж после числа сделки: «1 облигации», «3 облигаций», «10 акций», «1 лота фонда».
private func operationNoun(_ type: String?, _ n: Int) -> String? {
    let one = n % 10 == 1 && n % 100 != 11
    switch type {
    case "bond": return one ? "облигации" : "облигаций"
    case "share": return one ? "акции" : "акций"
    case "etf": return one ? "лота фонда" : "лотов фонда"
    case "futures": return one ? "контракта" : "контрактов"
    default: return nil
    }
}

/// Результат продажи под суммой: «−4 ₽ · 1,06%». Процент без знака, знак несёт цвет.
func operationResultText(_ d: BDeal) -> String? {
    guard let result = d.result_rub else { return nil }
    return signedRub(result) + " · " + numT(abs(d.result_pct ?? 0), 2) + "%"
}

/// Заголовок дня: «Сегодня», «Вчера», «26 ноября», а для прошлых лет — «25 декабря 2025».
func operationDayTitle(_ day: Date, today: Date = Date(), calendar: Calendar = .current) -> String {
    if calendar.isDate(day, inSameDayAs: today) { return "Сегодня" }
    if let yesterday = calendar.date(byAdding: .day, value: -1, to: today), calendar.isDate(day, inSameDayAs: yesterday) { return "Вчера" }
    let f = DateFormatter()
    f.locale = Locale(identifier: "ru_RU"); f.calendar = calendar; f.timeZone = calendar.timeZone
    f.dateFormat = calendar.component(.year, from: day) == calendar.component(.year, from: today) ? "d MMMM" : "d MMMM yyyy"
    return f.string(from: day)
}

struct OperationDay: Identifiable {
    let day: Date
    let deals: [BDeal]
    var id: Date { day }
}

/// Операции по дням, новые сверху; порядок строк внутри дня — как прислал сервер.
func operationDays(_ deals: [BDeal], calendar: Calendar = .current) -> [OperationDay] {
    let fractional = ISO8601DateFormatter(); fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    let plain = ISO8601DateFormatter()
    var order: [Date] = [], groups: [Date: [BDeal]] = [:]
    for d in deals {
        guard let time = d.time, let date = fractional.date(from: time) ?? plain.date(from: time) else { continue }
        let day = calendar.startOfDay(for: date)
        if groups[day] == nil { order.append(day) }
        groups[day, default: []].append(d)
    }
    return order.sorted(by: >).map { OperationDay(day: $0, deals: groups[$0] ?? []) }
}

// MARK: - Цвета референса

private enum OpsColor {
    static let surface = Color(hex: 0x19191B)      // плашки фильтров, плашка счёта, карточка заявки
    static let control = Color(hex: 0x262628)      // фон переключателя
    static let controlOn = Color(hex: 0x525254)    // выбранная половина переключателя
    static let muted = Color(hex: 0x9A9EAA)
    static let green = Color(hex: 0x00D42D)
    static let red = Color(hex: 0xED4E4D)
    static let blue = Color(hex: 0x689EF5)
}

// MARK: - Экран

struct OperationsScreen: View {
    /// Внутри «Моего портфеля» шапка с «Назад» уже есть: показываем только переключатель и списки.
    var embedded = false
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var active = false
    @State private var pickAccount = false

    /// Операции показываем по выбранному счёту. Если счёт один, это и есть «все счета».
    private var accountTitle: String {
        guard s.beAccounts.count > 1, let name = s.beAccounts.first(where: { $0.id == s.beSelected })?.name else { return "Все счета" }
        return name
    }

    var body: some View {
        VStack(spacing: 0) {
            if !embedded { topBar }
            segments.padding(.horizontal, 16).padding(.top, embedded ? 12 : 21)
            if active { ActiveOrdersList() } else { OperationsList() }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .onAppear { if s.ordersStartActive { active = true; s.ordersStartActive = false } }
        .confirmationDialog("Счёт", isPresented: $pickAccount, titleVisibility: .visible) {
            ForEach(s.beAccounts) { account in Button(account.name) { s.beSelectAccount(account.id) } }
            Button("Отмена", role: .cancel) {}
        }
    }

    private var topBar: some View {
        ZStack {
            HStack {
                Button { dismiss() } label: {
                    Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 44, height: 44, alignment: .leading)
                }.buttonStyle(.plain).accessibilityLabel("Назад")
                Spacer()
            }
            Button { if s.beAccounts.count > 1 { pickAccount = true } } label: {
                HStack(spacing: 9) {
                    Text(accountTitle).font(.app(14, .medium)).lineLimit(1)
                    Image(systemName: "arrowtriangle.down.fill").font(.system(size: 7.5))
                }
                .foregroundStyle(.white).padding(.horizontal, 16.5).frame(height: 35)
                .background(OpsColor.surface).clipShape(Capsule())
            }.buttonStyle(.plain).accessibilityLabel("Счёт: \(accountTitle)")
        }
        .frame(height: 35).padding(.horizontal, 16).padding(.top, -1)
    }

    private var segments: some View {
        HStack(spacing: 0) { segment("Операции", on: false); segment("Активные заявки", on: true) }
            .padding(2).frame(height: 31.5).background(OpsColor.control).clipShape(Capsule())
    }

    private func segment(_ title: String, on: Bool) -> some View {
        Button { withAnimation(.easeOut(duration: 0.15)) { active = on } } label: {
            Text(title).font(.app(14.5)).foregroundStyle(.white).frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(active == on ? OpsColor.controlOn : Color.clear).clipShape(Capsule()).contentShape(Capsule())
        }
        .buttonStyle(.plain).accessibilityAddTraits(active == on ? .isSelected : [])
    }
}

/// Заголовок дня или раздела. В списке операций закрепляется под переключателем, поэтому с чёрной подложкой.
private struct OperationsHeader: View {
    let title: String
    var body: some View {
        Text(title).font(.app(20, .bold)).lineLimit(1)
            .frame(maxWidth: .infinity, alignment: .leading).frame(height: 24)
            .padding(.top, 16.5).padding(.bottom, 1).padding(.horizontal, 16)
            .background(Color.black)
    }
}

/// Строка в одну линию, которая у правого края не обрывается многоточием, а растворяется.
struct FadingLine: View {
    let text: String
    let font: Font
    var body: some View {
        // Ширину задаёт невидимая строка-распорка: сам текст лежит поверх и не растягивает ряд, когда не помещается.
        Text(" ").font(font).frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .leading) { Text(text).font(font).lineLimit(1).fixedSize() }
            .clipped()
            .mask(HStack(spacing: 0) {
                Color.black
                LinearGradient(colors: [.black, .clear], startPoint: .leading, endPoint: .trailing).frame(width: 26)
            })
    }
}

// MARK: - Операции

private struct OperationsList: View {
    @EnvironmentObject var s: AppStore
    @State private var deals: [BDeal] = []
    @State private var loaded = false
    @State private var error: String?
    @State private var filter = OperationFilter.all
    @State private var opened: BDeal?
    private var context: String { ActiveOrdersModel.context(s) }
    private var account: String { s.beAccounts.first { $0.id == s.beSelected }?.name ?? "Брокерский счет" }

    var body: some View {
        let days = operationDays(deals.filter(filter.matches))
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                chips.padding(.top, 28.8).padding(.bottom, 21)
                if !loaded {
                    ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 60)
                } else if let error {
                    note(error)
                } else if days.isEmpty {
                    note(filter == .all ? "Операций пока нет" : "Таких операций пока нет")
                }
                ForEach(days) { day in
                    Section {
                        VStack(spacing: 0) {
                            ForEach(day.deals) { deal in
                                Button { opened = deal } label: { OperationRow(deal: deal, account: account).contentShape(Rectangle()) }
                                    .buttonStyle(.plain)
                            }
                        }
                            .padding(.top, 8.5).padding(.bottom, 15.5)
                    } header: {
                        OperationsHeader(title: operationDayTitle(day.day))
                    }
                }
            }
        }
        .refreshable { await load() }
        .task(id: context) { deals = []; loaded = false; opened = nil; await load() }
        .fullScreenCover(item: $opened) { deal in OperationDetailView(deal: deal, account: account) }
    }

    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 9) {
                ForEach(Array(OperationFilter.rows.enumerated()), id: \.offset) { _, row in
                    HStack(spacing: 10) { ForEach(row) { chip($0) } }
                }
            }
            .padding(.horizontal, 16)
        }
    }

    private func chip(_ f: OperationFilter) -> some View {
        Button { withAnimation(.easeOut(duration: 0.15)) { filter = f } } label: {
            Text(f.rawValue).font(.app(13.3, .medium)).foregroundStyle(filter == f ? Color.black : Color.white)
                .padding(.horizontal, 11.8).frame(height: 30)
                .background(filter == f ? Color.white : OpsColor.surface).clipShape(Capsule())
        }
        .buttonStyle(.plain).accessibilityAddTraits(filter == f ? .isSelected : [])
    }

    private func note(_ text: String) -> some View {
        Text(text).font(.app(15)).foregroundStyle(OpsColor.muted).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity).padding(.horizontal, 40).padding(.top, 60)
    }

    private func load() async {
        let started = context
        do {
            let history = try await s.call { try await $0.history() }
            guard started == context else { return }
            deals = history.deals; error = nil
        } catch {
            guard started == context else { return }
            if deals.isEmpty { self.error = "Не удалось загрузить операции. Потяните вниз, чтобы повторить." }
        }
        loaded = true
    }
}

private struct OperationRow: View {
    let deal: BDeal
    let account: String
    var body: some View {
        let amount = deal.amount ?? 0
        HStack(alignment: .top, spacing: 0) {
            icon
            // Две независимые строки: название тянется до суммы, даже если результат под ней длиннее.
            VStack(alignment: .leading, spacing: 2.8) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    // Две строки вместо затухания: в одну не помещалось название бумаги — «Продажа 19 облигаций (…»
                    // (ручной тест 3 декабря 2026).
                    Text(operationTitle(deal)).font(.app(17.3, .semibold)).lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
                    Text(deal.amount.map(signedRub) ?? "").font(.app(17)).foregroundStyle(amount > 0 ? OpsColor.green : .white)
                        .lineLimit(1).fixedSize()
                }
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(account).font(.app(13)).foregroundStyle(OpsColor.muted).lineLimit(1)
                    Spacer(minLength: 0)
                    if let result = operationResultText(deal) {
                        Text(result).font(.app(14)).foregroundStyle((deal.result_rub ?? 0) > 0 ? OpsColor.green : OpsColor.red)
                            .lineLimit(1).fixedSize()
                    }
                }
            }
            .padding(.leading, 16.5)
        }
        .padding(.top, 20).padding(.bottom, 14).frame(maxWidth: .infinity, alignment: .leading)
        .frame(minHeight: 82, alignment: .top).padding(.horizontal, 20.5)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var icon: some View {
        let category = dealCategory(deal)
        if deal.logo != nil || !["money_in", "money_out", "fee", "tax"].contains(category) {
            BondLogo(logo: deal.logo, color: deal.logo_color, name: deal.name ?? deal.kind ?? "", size: 41)
        } else {
            OperationIcon(kind: category, size: 41)
        }
    }
}

// MARK: - Активные заявки

private struct ActiveOrdersList: View {
    @EnvironmentObject var s: AppStore
    @StateObject private var model = ActiveOrdersModel()
    @State private var cancelling: BActiveOrder?
    @State private var warning: BActiveOrder?
    @State private var info: BActiveOrder?
    @State private var stopNotice = false
    @State private var ticket: BActiveOrder?
    @State private var confirmationContext = ""
    private var context: String { ActiveOrdersModel.context(s) }

    /// Разделы по виду заявки: «Лимитные», «Рыночные».
    private var groups: [(title: String, orders: [BActiveOrder])] {
        var order: [String] = [], map: [String: [BActiveOrder]] = [:]
        for row in model.rows {
            let title = OrderInfo.section(row)
            if map[title] == nil { order.append(title) }
            map[title, default: []].append(row)
        }
        return order.map { ($0, map[$0] ?? []) }
    }
    private var account: String { s.beAccounts.first { $0.id == s.beSelected }?.name ?? "Брокерский счет" }

    /// Изменить заявку: отложенные приложение не выставляет, поэтому и не меняет.
    private func change(_ order: BActiveOrder) {
        confirmationContext = context
        if OrderInfo.isStop(order) { stopNotice = true }
        else if OrderChangeWarning.enabled { warning = order } else { ticket = order }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Color.clear.frame(height: 14)
                if model.loading && model.rows.isEmpty {
                    ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 60)
                }
                if let error = model.error {
                    Text(error).font(.app(14)).foregroundStyle(OpsColor.red).fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 16).padding(.top, 16)
                }
                if model.loaded && model.rows.isEmpty && model.error == nil { empty }
                ForEach(groups, id: \.title) { group in
                    OperationsHeader(title: group.title)
                    VStack(spacing: 12) {
                        ForEach(group.orders) { order in
                            ActiveOrderCard(order: order, busy: model.loading || model.cancellingID != nil || !s.beOnline,
                                            onOpen: { info = order }, onChange: { change(order) },
                                            onCancel: { confirmationContext = context; cancelling = order })
                        }
                    }
                    .padding(.top, 19).padding(.horizontal, 16)
                }
            }
            .padding(.bottom, 24)
        }
        .refreshable { await model.load(s) }
        .task(id: context) { cancelling = nil; warning = nil; ticket = nil; info = nil; await model.load(s) }
        .sheet(item: $info) { order in
            // Шторка закрывается, и только потом открывается следующий шаг: две шторки сразу iOS не показывает.
            OrderInfoSheet(order: order, account: account,
                           onChange: { info = nil; DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { change(order) } },
                           onCancel: {
                               info = nil
                               DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { confirmationContext = context; cancelling = order }
                           })
            .environmentObject(s)
        }
        .sheet(isPresented: $stopNotice) {
            NoticeSheet(title: "Отложенную заявку здесь изменить нельзя",
                        lines: ["T-Bonds выставляет только лимитные заявки. Отмените эту заявку здесь и выставьте новую в Т-Инвестициях."]) { stopNotice = false }
        }
        .sheet(item: $warning) { order in
            OrderChangeWarning {
                warning = nil
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { ticket = order }
            }
        }
        .fullScreenCover(item: $ticket) { order in
            let expected = confirmationContext
            OrderTicketView(order: order) { lots, price, priceType in
                await model.replace(order, lots: lots, price: price, priceType: priceType, expectedContext: expected, store: s)
            }
            .environmentObject(s)
        }
        // Сообщение встаёт поверх шапки экрана, как в Т‑Инвестициях.
        .overlay(alignment: .top) {
            if let notice = model.notice {
                OrderNotice(text: notice).offset(y: -84).transition(.move(edge: .top).combined(with: .opacity))
                    .task(id: notice) {
                        try? await Task.sleep(nanoseconds: 3_000_000_000)
                        if !Task.isCancelled { withAnimation(.easeOut(duration: 0.25)) { model.notice = nil } }
                    }
            }
        }
        .animation(.spring(response: 0.4, dampingFraction: 0.85), value: model.notice)
        .alert("Хотите отменить заявку?", isPresented: Binding(get: { cancelling != nil }, set: { if !$0 { cancelling = nil } })) {
            Button("Нет, оставить", role: .cancel) { cancelling = nil }
            Button("Да, отменить", role: .destructive) {
                guard let order = cancelling else { return }
                let expected = confirmationContext
                Task { await model.cancel(order, expectedContext: expected, store: s) }
                cancelling = nil
            }
        }
    }

    private var empty: some View {
        VStack(spacing: 24.5) {
            Text("Активные заявки отображаются здесь, пока не будут исполнены либо отменены")
                .font(.app(15.2)).lineSpacing(-1.2).foregroundStyle(OpsColor.muted).multilineTextAlignment(.center)
                .frame(maxWidth: 292).fixedSize(horizontal: false, vertical: true)
            Button { s.openAgentChat() } label: {
                Text("Начать торговать").font(.app(15.2)).foregroundStyle(OpsColor.blue)
                    .padding(.horizontal, 25).frame(height: 45)
                    .background(OpsColor.surface).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            }.buttonStyle(PressStyle())
        }
        .frame(maxWidth: .infinity).padding(.top, 153)
    }
}

/// Сообщение об успехе: зелёная галочка и текст в тёмной плашке.
private struct OrderNotice: View {
    let text: String
    var body: some View {
        HStack(spacing: 9.5) {
            Image(systemName: "checkmark").font(.system(size: 11, weight: .heavy)).foregroundStyle(Color(hex: 0x0B3D14))
                .frame(width: 22.4, height: 22.4).background(Circle().fill(Color(hex: 0x1FD03F)))
            Text(text).font(.app(15)).foregroundStyle(.white).lineLimit(2).multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.leading, 13.5).padding(.trailing, 18).frame(minHeight: 61).frame(maxWidth: 292, alignment: .leading)
        .background(Color(hex: 0x2A2A2C)).clipShape(RoundedRectangle(cornerRadius: 28, style: .continuous))
        .accessibilityElement(children: .combine)
    }
}

/// Корзина Т‑Инвестиций: сплошной стакан и крышка с ручкой, без прорезей.
private struct TrashGlyph: View {
    var body: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            var p = Path()
            p.addRoundedRect(in: CGRect(x: w * 0.3, y: 0, width: w * 0.4, height: h * 0.2), cornerSize: CGSize(width: w * 0.12, height: w * 0.12))
            p.addRoundedRect(in: CGRect(x: 0, y: h * 0.07, width: w, height: h * 0.155), cornerSize: CGSize(width: w * 0.13, height: w * 0.13))
            var body = Path()
            body.move(to: CGPoint(x: w * 0.09, y: h * 0.295)); body.addLine(to: CGPoint(x: w * 0.91, y: h * 0.295))
            body.addLine(to: CGPoint(x: w * 0.86, y: h * 0.88))
            body.addQuadCurve(to: CGPoint(x: w * 0.7, y: h), control: CGPoint(x: w * 0.85, y: h))
            body.addLine(to: CGPoint(x: w * 0.3, y: h))
            body.addQuadCurve(to: CGPoint(x: w * 0.14, y: h * 0.88), control: CGPoint(x: w * 0.15, y: h))
            body.closeSubpath(); p.addPath(body)
            ctx.fill(p, with: .linearGradient(Gradient(colors: [Color(hex: 0xF2F2F2), Color(hex: 0xC4C4C6)]),
                                              startPoint: CGPoint(x: w * 0.2, y: 0), endPoint: CGPoint(x: w, y: h)))
        }
    }
}

/// Карточка заявки: бумага и направление, сумма и «10 шт по 32 ₽», кнопки «Изменить» и «Отменить».
private struct ActiveOrderCard: View {
    @EnvironmentObject var s: AppStore
    let order: BActiveOrder
    let busy: Bool
    let onOpen: () -> Void
    let onChange: () -> Void
    let onCancel: () -> Void

    private var name: String { order.instrument == "—" ? "Заявка \(order.id.suffix(8))" : order.instrument }
    private var side: String {
        order.direction == "ORDER_DIRECTION_BUY" ? "Покупка" : order.direction == "ORDER_DIRECTION_SELL" ? "Продажа" : order.mode
    }
    private var pieces: Int? { OrderInfo.pieces(order) }
    private var executed: Int { Int(order.executed) ?? 0 }

    var body: some View {
        let brand = s.portfolioBrand(name: order.instrument)
        VStack(spacing: 12.2) {
            HStack(alignment: .top, spacing: 0) {
                BondLogo(logo: order.logo ?? brand?.logo, color: order.logo_color ?? brand?.color, name: order.instrument, size: 41)
                VStack(alignment: .leading, spacing: 1.5) {
                    // Сумма — с накопленным купоном, цена за штуку — без него, как в Т‑Инвестициях.
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        FadingLine(text: name, font: .app(17, .medium))
                        Text(OrderInfo.total(order).map(rubT) ?? order.price).font(.app(17, .semibold)).lineLimit(1).fixedSize()
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(side).font(.app(14)).foregroundStyle(OpsColor.muted).lineLimit(1)
                        Spacer(minLength: 0)
                        if let unit = OrderInfo.unitPrice(order), let pieces {
                            Text("\(pieces) шт по \(rubT(unit))").font(.app(14)).foregroundStyle(OpsColor.muted).lineLimit(1).fixedSize()
                        }
                    }
                }
                .padding(.leading, 17)
            }
            HStack(spacing: 12) {
                // Отложенная заявка: метка SL и цена, которую она ждёт.
                if let stop = OrderInfo.stopPrice(order) {
                    HStack(spacing: 4.5) {
                        Text(OrderInfo.chip(order)).font(.app(11.5, .bold)).foregroundStyle(Color(hex: 0xE85D63))
                            .padding(.horizontal, 4).frame(height: 16.5).background(Color(hex: 0x633A3A)).clipShape(Capsule())
                        Text(rubT(stop)).font(.app(13.6, .medium)).foregroundStyle(.white)
                    }
                    .padding(.leading, 7).padding(.trailing, 11).frame(height: 29.7).background(T.card2).clipShape(Capsule())
                }
                // Частично исполненная заявка: сколько лотов уже купили или продали.
                if executed > 0 {
                    ViewThatFits(in: .horizontal) {
                        Text("Исполнено \(order.executed) из \(order.lots)").fixedSize()
                        Text("\(order.executed) из \(order.lots)").fixedSize()
                    }
                    .font(.app(14, .medium)).foregroundStyle(.white)
                        .padding(.horizontal, 10).frame(height: 29).background(T.card2).clipShape(Capsule())
                }
                Spacer(minLength: 0)
                Button(action: onChange) {
                    Text("Изменить").font(.app(14.5, .medium)).foregroundStyle(.white)
                        .padding(.horizontal, 11).frame(height: 29.7).background(T.card2).clipShape(Capsule())
                }.buttonStyle(PressStyle()).disabled(busy)
                Button(action: onCancel) {
                    TrashGlyph().frame(width: 9.8, height: 13.4)
                        .frame(width: 30.5, height: 30.5).background(T.card2).clipShape(Circle())
                }.buttonStyle(PressStyle()).disabled(busy).accessibilityLabel("Отменить заявку")
            }
        }
        .padding(20.5).background(OpsColor.surface).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        .contentShape(RoundedRectangle(cornerRadius: 24, style: .continuous)).onTapGesture(perform: onOpen)
    }
}
