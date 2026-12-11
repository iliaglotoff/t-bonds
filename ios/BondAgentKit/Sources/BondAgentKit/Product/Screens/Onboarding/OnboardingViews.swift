import SwiftUI

// Настройка: анкета профиля → результат → сбор портфеля → покупка.

struct OnboardingFlow: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        NavigationStack(path: $s.obPath) {
            Group { if s.obStart == .fund { FundView() } else { QuestionnaireView() } }
                .navigationDestination(for: ObRoute.self) { r in
                    switch r {
                    case .result: ProfileResultView()
                    case .rules: RulesView()
                    case .fund: FundView()
                    case .proposal: ProposalView()
                    case .exec: ExecView()
                    }
                }
        }
        .preferredColorScheme(.dark)
    }
}

// MARK: - Ограничения профиля

enum RuleKey: String, CaseIterable, Identifiable {
    case amount, horizon, dd, rating, excl, issuer, issues, coupons, gov, buy, threshold
    var id: String { rawValue }
    /// Ограничения, которые клиент видит и меняет в «Моём профиле».
    static let profileKeys: [RuleKey] = [.horizon, .rating, .dd, .issuer, .issues, .excl, .gov, .coupons, .buy]
    var label: String {
        switch self {
        case .amount: return "Сумма"
        case .horizon: return "Срок"
        case .dd: return "Временное снижение"
        case .rating: return "Рейтинг бумаг"
        case .excl: return "Не покупать"
        case .issuer: return "Одна компания"
        case .issues: return "Выпусков"
        case .coupons: return "Купоны"
        case .gov: return "Доля ОФЗ"
        case .buy: return "Покупка"
        case .threshold: return "Порог выгоды"
        }
    }
    func value(_ d: Decl) -> String {
        switch self {
        case .amount: return rub(Double(d.amount_rub))
        case .horizon: return yearsTxt(d.horizon_months)
        case .dd: return "до \(num(d.max_drawdown_pct, 0))%"
        case .rating: return "от \(d.min_rating)"
        case .excl: return d.excluded_sectors.isEmpty ? "Все отрасли разрешены" : d.excluded_sectors.joined(separator: ", ")
        case .issuer: return d.max_issuer_share_pct == 100 ? "Без лимита" : "до \(num(d.max_issuer_share_pct, 0))%"
        case .issues: return "от \(d.min_issues)"
        case .coupons: return d.coupon_policy == "reinvest" ? "Реинвестировать" : "На счёт"
        case .gov: return GovShare.text(d)
        case .buy: return BuyMode.text(d)
        case .threshold: return "от \(rub(Double(d.switch_threshold_rub)))"
        }
    }
    var multi: Bool { self == .excl }
    struct Opt { let label: String; let selected: Bool; let apply: (inout Decl) -> Void }
    func options(_ d: Decl) -> [Opt] {
        switch self {
        case .amount: return [100_000, 300_000, 500_000, 1_000_000, 3_000_000].map { v in Opt(label: rub(Double(v)), selected: d.amount_rub == v) { $0.amount_rub = v } }
        case .horizon: return [12, 24, 36, 48, 60, 84].map { v in Opt(label: yearsTxt(v), selected: d.horizon_months == v) { $0.horizon_months = v } }
        case .dd: return [3.0, 5, 8, 12, 18, 25, 40].map { v in Opt(label: "до \(num(v, 0))%", selected: d.max_drawdown_pct == v) { $0.max_drawdown_pct = v } }
        case .rating: return ["AAA", "AA-", "A+", "A-", "BBB+", "BBB-", "BB-"].map { v in Opt(label: "от \(v)", selected: d.min_rating == v) { $0.min_rating = v } }
        case .excl: return SECTORS.map { v in Opt(label: capFirst(v), selected: d.excluded_sectors.contains(v)) { dd in
            if let i = dd.excluded_sectors.firstIndex(of: v) { dd.excluded_sectors.remove(at: i) } else { dd.excluded_sectors.append(v) } } }
        case .issuer: return Decl.issuerLimitChoices.map(Double.init).map { v in Opt(label: v == 100 ? Decl.unlimitedIssuerLabel : "до \(num(v, 0))%", selected: d.max_issuer_share_pct == v) { $0.max_issuer_share_pct = v } }
        case .issues: return [6, 8, 10, 12].map { v in Opt(label: "от \(v)", selected: d.min_issues == v) { $0.min_issues = v } }
        case .coupons: return [("reinvest", "Реинвестировать"), ("payout", "Оставлять на счёте")].map { v in Opt(label: v.1, selected: d.coupon_policy == v.0) { $0.coupon_policy = v.0 } }
        case .gov: return GovShare.choices.map { c in Opt(label: c.label, selected: GovShare.id(d) == c.id) { GovShare.apply(c.id, to: &$0) } }
        case .buy: return BuyMode.choices.map { c in Opt(label: c.label, selected: BuyMode.id(d) == c.id) { $0.buy_price_mode = c.id } }
        case .threshold: return [500, 1000, 3000, 5000].map { v in Opt(label: "от \(rub(Double(v)))", selected: d.switch_threshold_rub == v) { $0.switch_threshold_rub = v } }
        }
    }
}

/// Ограничения профиля читаемым списком. С `onEdit` строки нажимаются и открывают правку.
struct RulesList: View {
    let decl: Decl
    var keys: [RuleKey] = RuleKey.profileKeys
    var onEdit: ((RuleKey) -> Void)? = nil
    var body: some View {
        Card(padding: 20, spacing: 0) {
            ForEach(keys) { k in
                if let onEdit {
                    Button { onEdit(k) } label: { KVRow(label: k.label, value: k.value(decl), chevron: true) }.buttonStyle(.plain)
                } else {
                    KVRow(label: k.label, value: k.value(decl))
                }
                if k != keys.last { Divider2() }
            }
        }
    }
}

/// Правка ограничений во время сбора портфеля: после «Сохранить» портфель собирается заново.
struct RulesView: View {
    @EnvironmentObject var s: AppStore
    @State private var editKey: RuleKey?
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Ограничения профиля").font(F.large)
                RulesList(decl: s.draft) { editKey = $0 }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $editKey) { k in
            EditSheet(key: k).environmentObject(s)
                .fittedSheet(limit: SheetSize.tall)
                .presentationBackground(T.card)
        }
        .safeAreaInset(edge: .bottom) { Dock { PrimaryButton("Сохранить") { s.rulesOk() } } }
    }
}

struct EditSheet: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    let key: RuleKey
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(key.label).font(F.h2).padding(.top, 24)
            ScrollView {
                VStack(spacing: 10) {
                    ForEach(Array(key.options(s.draft).enumerated()), id: \.offset) { _, o in
                        OptionRow(title: o.label, selected: o.selected, bg: T.card2) {
                            o.apply(&s.draft)
                            if !key.multi { dismiss() }
                        }
                    }
                }
            }
            .scrollIndicators(.hidden)
            if key.multi { PrimaryButton("Готово") { dismiss() } }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}

// MARK: - Пополнение

/// Без аккаунта шага с суммой нет: портфель на демо-рынке собирается сразу по профилю.
/// Возврат сюда с предложения уводит на шаг назад, а не запускает сборку заново.
struct DemoBuildStep: View {
    @Environment(\.displayScale) private var displayScale
    @EnvironmentObject var s: AppStore
    @State private var built = false

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            BuildingPortfolio()
        }
        .navigationBarBackButtonHidden(true)
        .onAppear {
            if built { s.leaveDemoBuildStep(); return }
            built = true
            BuildingPortfolio.prewarm(scale: displayScale)
            s.fundGo()
        }
    }
}

// MARK: - Стартовый портфель

struct ProposalViewDemo: View {
    @EnvironmentObject var s: AppStore
    @State private var comp = "a"
    @State private var confirm = false
    var body: some View {
        if let d = s.decl, let p = s.plan {
            let m = metr(p.hold, p.cash, d, s.market)
            let pr = project(Double(d.amount_rub), m.net, d.horizon_months)
            let orders = p.hold.map { Order(side: .buy, bid: $0.id, qty: $0.qty, price: 0) }
            let cks = checks(d, p.hold, m, s.market, orders)
            let ok = cks.allSatisfy { $0.ok } && !p.hold.isEmpty
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("\(pct(m.net)) в год").font(.app(44, .bold))
                        Text("Ваш портфель").font(F.h2)
                        Text("после налога и комиссий \(byDat(d.horizon_months))").font(F.body).foregroundStyle(T.muted)
                    }
                    HStack(spacing: 12) {
                        Tile2(title: Text(srub(pr.agent)).foregroundColor(T.green), subtitle: "доход \(byDat(d.horizon_months))")
                        Tile2(title: Text(srub(pr.diff)), subtitle: "больше, чем вклад")
                    }
                    ForEach(Array(p.warn.enumerated()), id: \.offset) { _, w in
                        Card {
                            Text(w.text).font(F.body).foregroundStyle(T.orange).fixedSize(horizontal: false, vertical: true)
                            if w.fix > 0 { SecondaryButton("Оставить \(w.fix) \(plural(w.fix, ["выпуск", "выпуска", "выпусков"]))") { s.planFix(w.fix) } }
                            SecondaryButton("Изменить профиль") { s.openRulesFromProposal() }
                        }
                    }
                    Card(spacing: 0) {
                        Text("Параметры").font(F.h2).padding(.bottom, 4)
                        KVRow(label: "Средний рейтинг", value: m.avg)
                        KVRow(label: "Дюрация", value: "\(num(m.dur)) года")
                        KVRow(label: "Сумма покупки", value: rub(Double(d.amount_rub) - p.cash))
                        DisclosureGroup {
                            Text("\(pct(m.gross, 2)) × 0,87 − \(pct(CFG.agentFee)) − \(pct(CFG.comm * 100))/\(num(Double(d.horizon_months) / 12, 0)) = \(pct(m.net, 2))")
                                .font(.system(size: 13, design: .monospaced)).foregroundStyle(Color(hex: 0xC4C4C8)).padding(.top, 6)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        } label: { Text("Как посчитано").font(F.body).foregroundStyle(T.blue) }
                        .tint(T.blue).padding(.top, 8)
                    }
                    Card {
                        Text("Состав").font(F.h2)
                        ChipBar(items: [("a", "Активы"), ("s", "Отрасли"), ("c", "Компании")], selected: comp, equal: true) { comp = $0 }
                        CompBars(hold: p.hold, mode: comp)
                    }
                    Card(spacing: 0) {
                        Text("\(p.hold.count) \(plural(p.hold.count, ["облигация", "облигации", "облигаций"]))").font(F.h2).padding(.bottom, 8)
                        ForEach(p.hold) { BondRow(h: $0, val: m.val) }
                    }
                    Card {
                        Text("Проверки").font(F.h2)
                        ForEach(cks) { CheckRow(c: $0) }
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
            .background(Color.black)
            .navigationBarTitleDisplayMode(.inline)
            .safeAreaInset(edge: .bottom) {
                Dock { PrimaryButton(ok ? "Купить за \(rub(Double(d.amount_rub) - p.cash))" : "Сначала измените профиль", disabled: !ok) { confirm = true } }
            }
            .sheet(isPresented: $confirm) {
                ConfirmSheet(title: "Подтвердите покупку", rows: [("Заявок", "\(p.hold.count)"), ("Сумма", rub(Double(d.amount_rub) - p.cash)), ("Счёт", "T-Bonds")]) {
                    confirm = false
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.buyPlan() }
                }
                .confirmationSheet(rows: 3).presentationBackground(T.card)
            }
        } else {
            Color.black
        }
    }
}

/// Шторка с сообщением агента: подпись, крупное значение, строка поменьше, текст и одна кнопка — без значков и карточек.
/// Высота — по содержимому.
struct NoticeSheet: View {
    /// Подпись над крупным значением; без неё заголовок набирается обычным кеглем.
    var caption: String? = nil
    let title: Text
    /// Вторая строка меньшим кеглем: главное следствие из заголовка.
    var subtitle: String? = nil
    /// Строки «что — сколько» между заголовком и текстом.
    var rows: [BAgentEvent.Fact] = []
    var lines: [String] = []
    var button = "Понятно"
    let onClose: () -> Void

    init(caption: String? = nil, title: Text, subtitle: String? = nil, rows: [BAgentEvent.Fact] = [], lines: [String] = [],
         button: String = "Понятно", onClose: @escaping () -> Void) {
        self.caption = caption; self.title = title; self.subtitle = subtitle; self.rows = rows; self.lines = lines
        self.button = button; self.onClose = onClose
    }
    init(title: String, lines: [String], onClose: @escaping () -> Void) {
        self.init(title: Text(title), lines: lines, onClose: onClose)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 6) {
                if let caption { Text(caption).font(.app(14)).foregroundStyle(T.muted) }
                title.font(caption == nil ? F.h2 : .app(34, .bold))
                    .lineLimit(caption == nil ? 3 : 1).minimumScaleFactor(0.65).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            if let subtitle {
                Text(subtitle).font(.app(20, .semibold)).fixedSize(horizontal: false, vertical: true).padding(.top, 10)
            }
            if !rows.isEmpty {
                Card(padding: 16, spacing: 0, bg: T.card2) {
                    ForEach(rows, id: \.label) { row in KVRow(label: row.label, value: row.value) }
                }
                .padding(.top, 14)
            }
            if !lines.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(lines, id: \.self) { line in
                        Text(line).font(F.body).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.top, 12)
            }
            Spacer(minLength: 24)
            PrimaryButton(button, action: onClose)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 20).padding(.top, 30).padding(.bottom, 8)
        .fittedSheet()
        .presentationDragIndicator(.visible)
        .presentationBackground(T.card)
        .presentationCornerRadius(28)
    }
}

/// Шторка после сборки. Рейтинг, срок, лимит на компанию и долю ОФЗ сервер соблюдает всегда: бумаги вне профиля
/// в корзину не попадают. Отступить от профиля корзина может только числом облигаций — когда на них не хватает
/// денег на счёте или подходящих бумаг на рынке. Только тогда шторка и появляется.
struct BasketNotice: Equatable {
    var collected = 0
    var required = 0
    /// Выпуски, которые уже есть на счёте и не входят в корзину: при докупке они идут в минимум профиля.
    var held = 0
    /// Сколько добавить на счёт, чтобы набрать минимум; nil — дело не в деньгах.
    var topUp: Double? = nil

    var isEmpty: Bool { required <= 0 || collected >= required }
    var subtitle: String {
        let missing = required - collected
        return topUp.map { "Не хватает \(rub($0))" } ?? "Не хватает \(missing) \(plural(missing, ["облигации", "облигаций", "облигаций"]))"
    }
    var line: String {
        if let topUp { return "В профиле от \(required) облигаций. При необходимости пополните счёт на \(rub(topUp)) и соберите портфель заново." }
        if held > 0 { return "В профиле от \(required) облигаций. На счёте уже \(held), эта покупка добавит \(collected - held)." }
        return "В профиле от \(required) облигаций, а под его условия сейчас подходит только \(collected)."
    }

    init(basket: BBasket, decl: Decl?, held: Int = 0) {
        guard let decl, let legs = basket.legs, !legs.isEmpty else { return }
        self.held = max(0, held)
        collected = legs.count + self.held
        required = decl.min_issues
        topUp = basket.top_up_rub.flatMap { $0 > 0 ? $0 : nil }
    }

    /// Сколько разных облигаций на счёте не входит в корзину. Бумаги сверяются по тикеру:
    /// идентификатор заявки — «ТИКЕР_РЕЖИМ».
    nonisolated static func heldIssues(_ portfolio: BPortfolio?, besides basket: BBasket) -> Int {
        let buying = Set((basket.legs ?? []).compactMap { $0.instrument_id?.split(separator: "_").first.map(String.init) })
        let held = (portfolio?.positions ?? []).filter { $0.instrument_type == "bond" && $0.quantity > 0 }
        return Set(held.compactMap { $0.ticker ?? $0.figi }).subtracting(buying).count
    }
}

struct ConfirmSheet: View {
    let title: String
    let rows: [(String, String)]
    var rowColors: [Color] = []
    /// Работа после подтверждения, которой шторка дожидается с занятой кнопкой: отдельного экрана ожидания нет.
    var work: (() async -> Void)? = nil
    let onConfirm: () -> Void
    @EnvironmentObject private var store: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var checking = false
    @State private var working = false
    @State private var authorizationFailed = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(title).font(F.h2).padding(.top, 24)
            ScrollView {
                Card(padding: 16, spacing: 0, bg: T.card2) {
                    ForEach(Array(rows.enumerated()), id: \.offset) { i, r in
                        HStack(alignment: .top, spacing: 12) {
                            Text(r.0).foregroundStyle(T.muted)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .fixedSize(horizontal: false, vertical: true)
                            Text(r.1).foregroundStyle(i < rowColors.count ? rowColors[i] : .white)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .font(F.body).padding(.vertical, 12)
                        if i < rows.count - 1 { Divider2() }
                    }
                }
            }
            if authorizationFailed {
                Text("Подтверждение не выполнено. Попробуйте ещё раз.")
                    .font(F.xs).foregroundStyle(T.orange).fixedSize(horizontal: false, vertical: true)
            }
            Button {
                guard !checking else { return }
                checking = true; authorizationFailed = false
                Task {
                    let accepted = await store.authorizeTradeConfirmation()
                    guard accepted else { checking = false; authorizationFailed = true; return }
                    if let work {
                        working = true
                        await work()
                        working = false
                    }
                    checking = false
                    onConfirm()
                }
            } label: {
                HStack(spacing: 10) {
                    if checking { ProgressView().tint(T.ytext) }
                    else if store.biometricKind != .none { Image(systemName: store.biometricKind.symbol).font(.system(size: 20)) }
                    Text(buttonTitle).font(F.body)
                }
                .foregroundStyle(T.ytext).frame(maxWidth: .infinity, minHeight: 56).background(T.yellow)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            }
            .buttonStyle(PressStyle()).disabled(checking)
            SecondaryButton("Отмена") { dismiss() }.disabled(working).opacity(working ? 0.4 : 1)
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .interactiveDismissDisabled(working)
        .onAppear { store.refreshBiometryAvailability() }
    }

    /// Сколько лишних строк займут длинные названия слева: по ним шторка подтверждения добавляет высоту.
    /// Ширина подписи — экран без полей шторки и карточки, промежутка и значения справа.
    @MainActor static func extraLines(_ rows: [(String, String)]) -> Int {
        let room = UIScreen.main.bounds.width - 16 * 2 - 16 * 2 - 12
        return rows.reduce(0) { sum, row in
            let label = room - CGFloat(row.1.count) * 9
            return sum + OrderChange.wrappedLines(row.0, perLine: max(Int(label / 9), 1)) - 1
        }
    }

    private var buttonTitle: String {
        if working { return "Отправляем заявки" }
        if checking { return store.biometricKind == .none ? "Подтверждаем" : "Проверяем \(store.biometricKind.title)" }
        return store.biometricKind == .none ? "Подтвердить" : "Подтвердить с \(store.biometricKind.title)"
    }
}

// MARK: - Исполнение

struct ExecViewDemo: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        let e = s.exec
        let done = e?.finished == true
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(done ? "Готово" : "Выставляем заявки").font(F.large).padding(.top, 24)
                    .contentTransition(.opacity)
                Card(spacing: 4) {
                    ForEach(e?.orders ?? []) { o in
                        HStack(spacing: 14) {
                            StatusDot(st: o.st)
                            VStack(alignment: .leading, spacing: 3) {
                                Text("\(o.order.side == .sell ? "Продажа" : "Покупка") · \(B(o.order.bid).name)").font(F.body).fixedSize(horizontal: false, vertical: true)
                                Text(o.st == .partial ? "\(Int(Double(o.order.qty) * 0.7)) из \(o.order.qty) шт." : "\(o.order.qty) шт.").font(F.sm).foregroundStyle(T.muted)
                            }
                            Spacer(minLength: 0)
                        }
                        .padding(.vertical, 6)
                    }
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .navigationBarBackButtonHidden(true)
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .bottom) {
            if done { Dock { PrimaryButton(e?.forOnboarding == true ? "Перейти к портфелю" : "Готово") { s.execFinish() } } }
        }
        .interactiveDismissDisabled(!done)
    }
}

struct StatusDot: View {
    let st: ExecSt
    var body: some View {
        ZStack {
            Circle().fill(st == .filled ? T.green : st == .partial ? T.orange : Color(hex: 0x3A3A3C))
            switch st {
            case .filled: Image(systemName: "checkmark").font(.system(size: 13, weight: .bold)).foregroundStyle(.black)
            case .partial: Text("½").font(.app(14, .bold)).foregroundStyle(.black)
            case .queued: ProgressView().scaleEffect(0.6).tint(.white)
            }
        }
        .frame(width: 30, height: 30)
    }
}

// MARK: - Те же шаги на счёте клиента (сервер и T-Invest)

/// С сервером шаги «деньги → портфель → заявки» идут по счёту клиента; без него — по демо-рынку.
/// Вошедший клиент без связи демо-денег не видит: экран ждёт сервер и сам переключается, когда связь есть.
enum SetupSource: Equatable {
    case account, waitingForServer, demo

    static func of(online: Bool, serverAccount: Bool) -> SetupSource {
        online ? .account : serverAccount ? .waitingForServer : .demo
    }
}

struct FundView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        switch SetupSource.of(online: s.beOnline, serverAccount: s.usesServerAccount) {
        case .account: FundViewOnline()
        case .waitingForServer: ServerOfflineView()
        case .demo: DemoBuildStep()
        }
    }
}
struct ProposalView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        switch SetupSource.of(online: s.beOnline, serverAccount: s.usesServerAccount) {
        case .account: ProposalViewOnline()
        case .waitingForServer: ServerOfflineView()
        case .demo: ProposalViewDemo()
        }
    }
}

/// Нет связи с сервером у клиента со счётом: без выдуманных сумм, только повтор подключения.
struct ServerOfflineView: View {
    @EnvironmentObject var s: AppStore

    var body: some View {
        let connecting = s.beState == .connecting
        VStack(spacing: 20) {
            Spacer()
            Image(systemName: "wifi.exclamationmark").font(.system(size: 40, weight: .medium)).foregroundStyle(T.muted)
            Text("Нет связи с сервером").font(F.h3)
            Spacer()
            PrimaryButton(connecting ? "Подключаемся…" : "Повторить", disabled: connecting) { Task { await s.beConnect() } }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .frame(maxWidth: .infinity)
        .background(Color.black)
        .navigationBarTitleDisplayMode(.inline)
        .task { if !s.beOnline, s.beState != .connecting { await s.beConnect() } }
    }
}
struct ExecView: View {
    @EnvironmentObject var s: AppStore
    var body: some View { if s.exec == nil, s.obBasketID != nil { ExecViewOnline() } else { ExecViewDemo() } }
}
