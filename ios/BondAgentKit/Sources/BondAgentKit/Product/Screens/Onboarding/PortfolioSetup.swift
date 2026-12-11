import SwiftUI

// Сбор портфеля по профилю на счёте клиента: сумма → собранный портфель → покупка → результат.
// Портфель сначала только собирается; заявки уходят после «Купить» и подтверждения.

/// Сумма, на которую агент соберёт портфель.
struct FundViewOnline: View {
    @Environment(\.displayScale) private var displayScale
    @EnvironmentObject var s: AppStore
    @State private var amount = ""
    /// Сумма, которую подставило приложение; пока пользователь её не менял, она следует за свободными деньгами.
    @State private var prefilled = ""
    @State private var requestedRange = false
    @State private var topUp = false
    /// Шторка «что ограничивает максимум доходности».
    @State private var limits = false
    @FocusState private var focus: Bool
    @Environment(\.dismiss) private var dismiss

    private var value: Int { Int(amount.filter(\.isNumber)) ?? 0 }
    /// Профиль без сохранённой суммы: сумму покупки экран передаёт сам, а её запись в профиль при сборке
    /// пересчёт диапазона не запускает.
    private var profileKey: Decl? { s.constructorProfile }
    private struct RangeKey: Equatable { let profile: Decl?; let amount: Int?; let online: Bool; let revision: Int }
    /// Целые рубли с разделителем разрядов, без знака валюты: 10 041.
    private static func grouped(_ v: Int) -> String { String(rub(Double(v)).dropLast(2)) }
    private func fill(_ v: Double) { amount = v >= 1 ? Self.grouped(Int(v.rounded(.down))) : "" }
    private func prefill(_ v: Double) { fill(v); prefilled = amount }
    /// Шаг ползунка под размер счёта: около двухсот делений, но не мельче 100 ₽.
    nonisolated static func sliderStep(_ top: Double) -> Double {
        [100, 500, 1000, 5000, 10_000, 50_000, 100_000].first { $0 >= top / 200 } ?? 100_000
    }

    var body: some View {
        let cash = s.beFreeCash
        let balanceResolved = s.beOverview != nil || s.bePortfolio != nil || s.beOverviewFailed || s.beOverviewUnsupported
        // Пока автозаполнение ещё не получило остаток, не начинаем подбор на условную сумму.
        let waitingForPrefill = amount.isEmpty && prefilled.isEmpty && (!balanceResolved || cash >= 1000)
        let rangeAmount: Int? = waitingForPrefill ? nil : value
        let short = Double(value) > cash + 0.5
        let missing = Double(value) - cash
        ZStack {
            ScrollView {
                // Отступы подобраны так, чтобы на iPhone 18 Pro Max экран помещался целиком, без прокрутки.
                VStack(alignment: .leading, spacing: 12) {
                    Text("Портфель по профилю").font(.app(30, .bold))
                    if s.beOnline, let d = s.decl {
                        ConstructorCards(decl: d, choice: $s.obChoice, response: s.constructorRange(amount: value), loading: s.obRangeLoading,
                                         onYieldInfo: { focus = false; limits = true }) {
                            s.loadConstructorRange(amount: value)
                        }
                    }
                    // Сумма — той же карточкой и той же высоты, что срок и доходность.
                    ParameterCard(title: "Сумма") {
                        TextField("0", text: $amount).keyboardType(.numberPad).focused($focus).font(.app(28, .bold))
                            .onChange(of: amount) { _, v in
                                let digits = String(v.filter(\.isNumber).prefix(10))
                                let shown = digits.isEmpty ? "" : Self.grouped(Int(digits) ?? 0)
                                if shown != v { amount = shown }
                            }
                    } glyph: {
                        Text("₽").font(.app(28, .bold))
                    } slider: {
                        // Ползунок от минимума до всей свободной суммы; правый край даёт её целиком.
                        let top = cash.rounded(.down)
                        if top > 1000 {
                            let step = Self.sliderStep(top)
                            Slider(value: Binding(
                                get: { min(max(Double(value), 1000), top) },
                                set: { v in focus = false; fill(v >= top - step / 2 ? top : max(1000, (v / step).rounded() * step)) }
                            ), in: 1000...top)
                            .accessibilityLabel("Сумма")
                            .accessibilityValue(rub(Double(value)))
                        } else {
                            IdleSlider()
                        }
                    }
                    if let d = s.decl {
                        FundProfileCard(decl: d, amount: value, cash: cash, accountTotal: s.beOverview?.total,
                                        issuerLimit: s.constructorRange(amount: value)?.limits?.first { $0.label == FundProfileCard.issuerLimitLabel }?.value)
                    }
                }
                .padding(.horizontal, 16).padding(.top, 2).padding(.bottom, 8)
            }
            .scrollDismissesKeyboard(.interactively)
            if s.busy {
                Color.black.ignoresSafeArea()
                BuildingPortfolio()
            }
        }
        .background(Color.black)
        // Своя стрелка вместо системной панели, как в профиле: без подложки вокруг значка.
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .top, spacing: 0) {
            HStack {
                if !s.busy {
                    // Открытый поверх профиля экран закрывается, открытый после правил возвращает к ним.
                    Button { if s.obStart == .fund { s.closeOnboarding(toCatalog: false) } else { dismiss() } } label: {
                        Image(systemName: "arrow.left").font(.system(size: 21, weight: .medium)).foregroundStyle(.white)
                            .frame(width: 44, height: 44, alignment: .leading)
                    }
                    .buttonStyle(.plain).accessibilityLabel("Назад")
                }
                Spacer()
            }
            .frame(height: 44).padding(.horizontal, 16).background(Color.black)
        }
        .safeAreaInset(edge: .bottom) {
            if !s.busy {
                // Одна главная кнопка: сначала пополнить, если денег не хватает, затем собрать.
                Dock {
                    if short {
                        PrimaryButton("Пополнить на \(rub(missing.rounded(.up)))") {
                            focus = false
                            if s.canFundTradingAccount { s.bePayIn(Int(missing.rounded(.up))) } else { topUp = true }
                        }
                    } else if cash < 1000 {
                        PrimaryButton("Пополнить счёт") { focus = false; topUp = true }
                    } else {
                        PrimaryButton(value >= 1000 ? "Собрать портфель на \(rub(Double(value)))" : "Собрать портфель", disabled: value < 1000) {
                            focus = false; s.fundGo(amount: value)
                        }
                        // Причина, по которой собрать нельзя, — под кнопкой, как на экране покупки.
                        if value > 0, value < 1000 {
                            Text("Минимум \(rub(1000))").font(F.sm).foregroundStyle(T.orange)
                                .frame(maxWidth: .infinity).padding(.top, 4)
                        }
                    }
                }
            }
        }
        .onAppear { if amount.isEmpty, cash >= 1000 { prefill(cash) } }
        // Объёмный знак ожидания готовим, когда экран уже выехал: сборка сцены посреди перехода давала рывок.
        .task {
            try? await Task.sleep(nanoseconds: 700_000_000)
            if !Task.isCancelled { BuildingPortfolio.prewarm(scale: displayScale) }
        }
        .onChange(of: cash) { _, c in if value == 0 || amount == prefilled, c >= 1000 { prefill(c) } }
        .task { if s.beOnline { await s.beRefreshOverview() } }
        // Диапазон доходности считается заново при открытии экрана, после правки профиля и когда клиент
        // перестал менять сумму: на несколько лотов достижимые доходности другие, чем на сто.
        .task(id: RangeKey(profile: profileKey, amount: rangeAmount, online: s.beOnline, revision: s.obRangeRevision)) {
            guard s.beOnline, let profile = profileKey, profile.confirmed != false, let rangeAmount else { return }
            if requestedRange {
                do { try await Task.sleep(nanoseconds: 600_000_000) } catch { return }
            }
            guard !Task.isCancelled else { return }
            requestedRange = true
            s.loadConstructorRange(amount: rangeAmount)
        }
        .sheet(isPresented: Binding(get: { s.obBuildNote != nil && !s.busy }, set: { if !$0 { s.obBuildNote = nil } })) {
            NoticeSheet(title: "Не получилось собрать портфель", lines: [s.obBuildNote ?? ""]) { s.obBuildNote = nil }
        }
        .sheet(isPresented: $topUp) {
            TradingAccountFundingView().environmentObject(s)
        }
        .sheet(isPresented: $limits) {
            // Потолок бегунка — не настройка: это то, что профиль и счёт позволяют на выбранные срок и сумму.
            let answer = s.constructorRange(amount: value)
            NoticeSheet(caption: "Максимум на этот срок и сумму",
                        title: Text(answer?.yield_max_pct.map { pct($0) } ?? "—"),
                        rows: answer?.limits ?? [], lines: [answer?.limits_hint].compactMap { $0 }) { limits = false }
        }
    }
}

/// Конструктор портфеля: срок размещения денег и доходность для этой покупки, каждый своим бегунком.
/// Карточки те же, что у суммы: название, крупное значение со знаком справа, бегунок.
/// Что на выбор, решает `PortfolioConstructor`.
struct ConstructorCards: View {
    let decl: Decl
    @Binding var choice: PortfolioConstructor.Choice
    /// Диапазон доходности с сервера; nil — ещё не пришёл или его нет.
    var response: BConstructorRange? = nil
    var loading = false
    /// Открыть объяснение, что ограничивает максимум доходности.
    var onYieldInfo: () -> Void = {}
    /// Клиент отпустил бегунок срока: пора пересчитать диапазон доходности.
    var onTermChosen: () -> Void = {}

    var body: some View {
        let horizon = decl.horizon_months
        let months = PortfolioConstructor.term(choice, horizon: horizon)
        ParameterCard(title: "Срок") {
            ParameterNumber(PortfolioConstructor.termText(months))
        } glyph: {
            Image(systemName: "clock").font(.system(size: 23, weight: .bold))
        } slider: {
            if PortfolioConstructor.hasTermChoice(horizon: horizon) {
                Slider(value: Binding(get: { Double(months) },
                                      set: { choice.termMonths = PortfolioConstructor.snapTerm($0, horizon: horizon) }),
                       in: Double(PortfolioConstructor.minTerm)...Double(horizon)) { editing in if !editing { onTermChosen() } }
                    .accessibilityLabel("Срок").accessibilityValue(PortfolioConstructor.termText(months))
            } else {
                IdleSlider()
            }
        }
        let range = PortfolioConstructor.range(response, termMonths: months)
        let fixed = PortfolioConstructor.fixedYield(response, termMonths: months)
        // Объяснение открывается, когда сервер прислал, что держит максимум.
        ParameterCard(title: "Доходность к погашению",
                      onInfo: (range != nil || fixed != nil) && response?.limits?.isEmpty == false ? onYieldInfo : nil) {
            // Доходность зависит от срока и суммы: пока сервер считает её заново, на месте числа крутится
            // индикатор. Прочерк — только когда на такой срок бумаг нет.
            if let range {
                ParameterNumber(num(PortfolioConstructor.yield(choice, range), 1))
            } else if let fixed, !loading {
                // Выбирать не из чего: одна доходность числом, бегунок неактивен, причина — по нажатию.
                ParameterNumber(num(fixed, 1))
            } else if loading {
                ProgressView().tint(.white).accessibilityLabel("Считаем доходность")
            } else {
                ParameterNumber("—")
            }
        } glyph: {
            PercentGlyph().frame(width: 22, height: 22)
        } slider: {
            if let range {
                let value = PortfolioConstructor.yield(choice, range)
                // Бегунок активен и пока уточняется диапазон на новую сумму: цель потом остаётся в новых границах.
                Slider(value: Binding(get: { value }, set: { choice.targetYield = PortfolioConstructor.snapYield($0, range) }),
                       in: range.min...range.max)
                    .accessibilityLabel("Доходность к погашению").accessibilityValue(pct(value))
            } else {
                IdleSlider()
            }
        }
    }
}

/// Параметр сборки: название, значение со знаком справа, бегунок. Срок, доходность и сумма — одной высоты.
struct ParameterCard<Value: View, Glyph: View, Control: View>: View {
    let title: String
    /// Нажатие на название и значение открывает объяснение; тогда у названия стоит стрелка.
    var onInfo: (() -> Void)? = nil
    @ViewBuilder var value: Value
    @ViewBuilder var glyph: Glyph
    @ViewBuilder var slider: Control

    private var head: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 5) {
                Text(title).font(.app(14)).lineLimit(1)
                if onInfo != nil { Image(systemName: "chevron.right").font(.system(size: 10, weight: .bold)) }
            }
            .foregroundStyle(T.muted)
            HStack(spacing: 6) {
                value
                Spacer(minLength: 8)
                glyph.foregroundStyle(T.muted).accessibilityHidden(true)
            }
            .frame(height: 34)
        }
        .contentShape(Rectangle())
    }

    var body: some View {
        Card(padding: 18, spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                if let onInfo {
                    Button(action: onInfo) { head }.buttonStyle(.plain)
                        .accessibilityHint("Открывает, что ограничивает максимум")
                } else {
                    head
                }
                slider.tint(T.yellow)
            }
            .padding(.vertical, -5)
        }
    }
}

/// Значение параметра крупной строкой.
struct ParameterNumber: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.app(28, .bold)).lineLimit(1).minimumScaleFactor(0.6) }
}

/// Бегунок на месте, когда выбирать нечего: карточка остаётся той же высоты.
struct IdleSlider: View {
    var body: some View { Slider(value: .constant(0.5)).disabled(true).opacity(0.4).accessibilityHidden(true) }
}

/// Рамка профиля в пересчёте на введённую сумму: лимиты в рублях меняются вместе с ней.
struct FundProfileCard: View {
    let decl: Decl
    let amount: Int
    /// Свободные деньги на счёте; nil — строки нет.
    var cash: Double? = nil
    /// Стоимость всего счёта: когда на нём уже есть бумаги, лимит на компанию сервер считает от неё, а не от суммы покупки.
    var accountTotal: Double? = nil
    /// Лимит на компанию, как его посчитал сервер; пока ответа нет, экран считает сам тем же правилом.
    var issuerLimit: String? = nil

    /// Название строки лимита: под ним же сервер отдаёт её в объяснении максимума доходности.
    static let issuerLimitLabel = "На одну компанию"

    /// Лимит на одну компанию в рублях: доля профиля от стоимости счёта, а на пустом счёте — от суммы покупки.
    nonisolated static func issuerLimit(amount: Int, accountTotal: Double?, sharePct: Double) -> Double {
        let base = (accountTotal ?? 0) > 0 ? accountTotal ?? 0 : Double(amount)
        return base * sharePct / 100
    }

    /// Сколько выпусков требует профиль: не меньше заданного числа и лимита на одну компанию.
    nonisolated static func issues(_ d: Decl) -> Int {
        let share = d.max_issuer_share_pct
        let byLimit = share > 0 && share < 100 ? Int((100 / share).rounded(.up)) : 1
        return max(d.min_issues, byLimit, 1)
    }

    var body: some View {
        let n = Self.issues(decl)
        // Поля по бокам как у карточек параметров выше: текст всех блоков стоит на одной линии.
        Card(padding: 18, spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                if let k = decl.kind {
                    HStack(spacing: 12) {
                        ArtImage(art: .medal(k), size: 36)
                        Text(k.name).font(F.bodyB)
                        Spacer(minLength: 0)
                    }
                    .padding(.bottom, 4)
                }
                // Срок и доходность клиент выбирает в конструкторе выше; здесь остаётся рамка профиля.
                if let cash { KVRow(label: "Свободно на счёте", value: rubT(cash)) }
                KVRow(label: "Выпусков", value: "от \(n)")
                if GovShare.id(decl) != GovShare.any { KVRow(label: "ОФЗ", value: GovShare.text(decl)) }
                if amount >= 1000 {
                    if decl.max_issuer_share_pct > 0, decl.max_issuer_share_pct < 100 {
                        KVRow(label: Self.issuerLimitLabel, value: issuerLimit
                              ?? "до \(rub(Self.issuerLimit(amount: amount, accountTotal: accountTotal, sharePct: decl.max_issuer_share_pct)))")
                    }
                    KVRow(label: "Временное снижение", value: "до \(rub(Double(amount) * decl.max_drawdown_pct / 100))")
                }
            }
            .padding(.vertical, -5)
        }
    }
}

private extension BBasket.Leg {
    var isOFZ: Bool {
        PortfolioFacts.isOFZ(name: name, code: instrument_id)
    }
}

/// Собранный портфель до покупки — в виде карточки инструмента: что это, что входит, показатели.
struct ProposalViewOnline: View {
    @EnvironmentObject var s: AppStore
    @State private var confirm = false
    /// Корзина, оговорки по которой клиент уже видел: окно показывается один раз на каждую сборку.
    @State private var noticed: String?
    @State private var notice = false
    @State private var asset: AssetRef?
    /// Сервер ответил на отправку заявок: можно показывать результат.
    @State private var answered = false
    /// Состав свёрнут до трёх бумаг, как список активов на главной; полоса структуры показывает все.
    @State private var showAll = false

    var body: some View {
        if let id = s.obBasketID, let b = s.beBaskets[id] {
            let legs = b.legs ?? []
            let total = b.total_rub ?? legs.reduce(0) { $0 + ($1.amount_rub ?? 0) }
            // Докупка: облигации выбранного счёта входят в минимум профиля вместе с корзиной.
            let account = s.bePortfolio?.account_id == s.beSelected ? s.bePortfolio : nil
            let info = BasketNotice(basket: b, decl: s.decl, held: BasketNotice.heldIssues(account, besides: b))
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Портфель по профилю").font(.app(30, .bold))
                    ProposalSummary(total: total, basket: b, decl: s.decl, held: info.held) { s.openRulesFromProposal() }
                    Card(spacing: 14) {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text("Состав портфеля").font(F.h3)
                            Spacer(minLength: 8)
                            Text("\(legs.count)").font(.app(17)).foregroundStyle(T.muted)
                        }
                        // Полоса структуры, как в «Структуре портфеля» на экране портфеля: у каждой облигации свой цвет, тот же — у точки в списке.
                        GeometryReader { g in
                            let widths = ProposalSummary.segments(legs.map { $0.amount_rub ?? 0 }, room: g.size.width)
                            HStack(spacing: ProposalSummary.gap) {
                                ForEach(Array(legs.enumerated()), id: \.offset) { i, _ in
                                    Capsule().fill(ProposalSummary.color(i)).frame(width: widths[i])
                                }
                            }
                        }
                        .frame(height: 8).accessibilityHidden(true)
                        let folds = FoldedRows<Int, EmptyView>.folds(legs.count)
                        VStack(spacing: 0) {
                            ForEach(Array((folds && !showAll ? Array(legs.prefix(3)) : legs).enumerated()), id: \.offset) { i, l in
                                let name = l.name ?? "Облигация"
                                let brand = s.portfolioBrand(name: name, instrumentId: l.instrument_id)
                                let share = pct((l.amount_rub ?? 0) / max(total, 1) * 100)
                                Button { asset = l.instrument_id.map(AssetRef.init) } label: {
                                    HStack(spacing: 12) {
                                        // Рейтинг — значком на краю логотипа; в строке под названием только доходность.
                                        BondLogo(logo: l.logo ?? brand?.logo, color: l.logo_color ?? brand?.color, name: name, size: 40)
                                            .overlay(alignment: .bottomTrailing) {
                                                // По правому краю логотипа, чуть выступая за круг.
                                                if let grade = ratingGrade(l.rating) { RatingBadge(grade: grade).offset(x: 6, y: 4) }
                                            }
                                        VStack(alignment: .leading, spacing: 3) {
                                            Text(name).font(.app(16, .semibold)).lineLimit(1)
                                            HStack(spacing: 6) {
                                                Circle().fill(ProposalSummary.color(i)).frame(width: 8, height: 8)
                                                Text(ProposalSummary.caption(yield: l.yield_pct)).font(.app(13)).foregroundStyle(T.muted).lineLimit(1)
                                            }
                                        }
                                        Spacer(minLength: 8)
                                        VStack(alignment: .trailing, spacing: 3) {
                                            Text(rub(l.amount_rub ?? 0)).font(.app(16, .semibold)).lineLimit(1)
                                            Text(share).font(.app(13)).foregroundStyle(T.muted).lineLimit(1)
                                        }
                                        .layoutPriority(1)
                                    }
                                    .foregroundStyle(.white).padding(.vertical, 9).contentShape(Rectangle())
                                }
                                .buttonStyle(PressStyle())
                                .accessibilityElement(children: .combine)
                                .accessibilityHint("Открывает страницу облигации")
                            }
                        }
                        .padding(.vertical, -4)
                        if folds {
                            ShowAllButton(expanded: showAll) { withAnimation(.easeInOut(duration: 0.25)) { showAll.toggle() } }
                        }
                    }
                }
                .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
            .background(Color.black)
            // Своя стрелка и крупный заголовок в содержимом, как на экране суммы.
            .toolbar(.hidden, for: .navigationBar)
            .safeAreaInset(edge: .top, spacing: 0) {
                HStack { HeroBack(); Spacer() }.frame(height: 44).background(Color.black)
            }
            .safeAreaInset(edge: .bottom) {
                Dock {
                    PrimaryButton("Купить портфель на \(rub(total))", disabled: legs.isEmpty || b.status != "pending" || s.obMarketClosed) { confirm = true }
                    // Причина, по которой купить сейчас нельзя, — под кнопкой.
                    if b.status == "stale" {
                        Text("Профиль изменился. Соберите новую корзину.").font(F.sm).foregroundStyle(T.orange)
                            .multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.top, 4)
                    } else if s.obMarketClosed {
                        Text("Биржа закрыта. Купить можно в будни с 10:00 до 18:40 МСК").font(F.sm).foregroundStyle(T.orange)
                            .multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.top, 4)
                    }
                }
            }
            .onAppear {
                guard noticed != id, !info.isEmpty else { return }
                noticed = id
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { notice = true }
            }
            .sheet(isPresented: $notice) {
                NoticeSheet(caption: "Собрано облигаций",
                            title: Text("\(info.collected)").foregroundColor(T.orange) + Text(" из \(info.required)"),
                            subtitle: info.subtitle, lines: [info.line]) { notice = false }
            }
            .sheet(item: $asset) { a in
                NavigationStack { AssetCardView(instrumentId: a.id) }.environmentObject(s).preferredColorScheme(.dark)
            }
            .sheet(isPresented: $confirm) {
                ConfirmSheet(title: "Подтвердите покупку",
                             rows: [("Заявок", "\(legs.count)"), ("Сумма", rub(total)), ("Покупка", BuyMode.text(basket: b, decl: s.decl)),
                                    ("Счёт", s.beAccounts.first { $0.id == s.beSelected }?.name ?? "T-Bonds")],
                             work: { answered = await s.beConfirmBasketNow(id, quiet: true) }) {
                    // Заявки уже отправлены, пока шторка ждала: экрана ожидания нет, сразу результат.
                    confirm = false
                    guard answered else { return }
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.obPath.append(.exec) }
                }
                .confirmationSheet(rows: 4).presentationBackground(T.card)
            }
        } else {
            Color.black
        }
    }
}

/// Рейтинг облигации значком на краю логотипа: обводка цветом карточки отделяет его от круга.
struct RatingBadge: View {
    let grade: String
    var body: some View {
        Text(grade).font(.app(10, .bold)).foregroundStyle(.white).fixedSize()
            .padding(.horizontal, 4).frame(height: 16)
            .background(Capsule().fill(Color(hex: 0x3A3A3C)))
            .overlay(Capsule().stroke(T.card, lineWidth: 2))
            .accessibilityLabel("рейтинг \(grade)")
    }
}

/// Сводка собранного портфеля: сумма покупки и его показатели обычными строками «что — сколько».
/// Значение, которое вышло за рамку профиля, выделяется оранжевым.
struct ProposalSummary: View {
    let total: Double
    let basket: BBasket
    let decl: Decl?
    /// Выпуски на счёте помимо корзины: при докупке число облигаций сверяется с профилем вместе с ними.
    var held = 0
    let openProfile: () -> Void

    typealias Row = PortfolioFacts.Row

    /// Показатели портфеля по порядку: доходность, число облигаций, рейтинг, погашение — общие с портфелем на счёте,
    /// затем способ покупки и остаток на счёте.
    nonisolated static func rows(basket: BBasket, decl: Decl?, held: Int = 0, today: Date = Date()) -> [Row] {
        let papers = (basket.legs ?? []).map { PortfolioFacts.Paper(rating: $0.rating, isOFZ: $0.isOFZ, maturity: $0.maturity) }
        var rows = PortfolioFacts.rows(papers: papers, yield: basket.avg_yield_pct, decl: decl, held: held, today: today)
        rows.append(Row(label: "Покупка", value: BuyMode.text(basket: basket, decl: decl)))
        rows.append(Row(label: "Останется на счёте", value: rub(basket.cash_left_rub ?? 0)))
        return rows
    }

    /// Подпись облигации в составе — доходность к погашению; рейтинг стоит значком на логотипе.
    nonisolated static func caption(yield: Double?) -> String {
        yield.map { "\(pct($0)) годовых" } ?? ""
    }

    // MARK: полоса структуры

    static let gap: CGFloat = 2
    /// Цвета категорий с экрана «Операции» Т‑Банка: переводы, рестораны, фастфуд, медицина, услуги, такси,
    /// наличные, красота, супермаркеты, авиабилеты. Соседние по порядку — разного тона.
    private static let palette: [UInt32] = [0x4DC6E1, 0xFE9696, 0xFE8F28, 0x5CD6AA, 0xB9A2EE, 0xFEC728, 0x4CACB4, 0xE78AB5,
                                            0xFD9574, 0x68DFF1]
    /// Цвет облигации на полосе и у точки в списке.
    static func color(_ index: Int) -> Color { Color(hex: palette[index % palette.count]) }

    /// Ширины долей на полосе: мелкие не уже 4 pt; если из-за этого полоса не помещается — все сжимаются пропорционально.
    nonisolated static func segments(_ amounts: [Double], room: CGFloat) -> [CGFloat] {
        guard !amounts.isEmpty else { return [] }
        let free = max(room - CGFloat(amounts.count - 1) * 2, 0)
        let sum = max(amounts.reduce(0, +), 0.01)
        let raw = amounts.map { max(free * CGFloat($0 / sum), 4) }
        let fit = min(1, free / max(raw.reduce(0, +), 1))
        return raw.map { $0 * fit }
    }

    var body: some View {
        Card(padding: 18, spacing: 0) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Сумма покупки").font(.app(14)).foregroundStyle(T.muted)
                Text(rub(total)).font(.app(34, .bold)).lineLimit(1).minimumScaleFactor(0.65)
            }
            .accessibilityElement(children: .combine)
            .padding(.bottom, 8)
            ForEach(Self.rows(basket: basket, decl: decl, held: held)) { row in
                KVRow(label: row.label, value: row.value, valueColor: row.outside ? T.orange : .white)
            }
            if let decl {
                Button(action: openProfile) {
                    HStack(spacing: 8) {
                        Text("Профиль").font(F.body)
                        Spacer(minLength: 12)
                        if let k = decl.kind {
                            ArtImage(art: .medal(k), size: 22)
                            Text(k.name).font(F.body).lineLimit(1)
                        }
                        Image(systemName: "chevron.right").font(.system(size: 13, weight: .semibold)).foregroundStyle(T.muted)
                    }
                    .foregroundStyle(.white).padding(.vertical, 14).contentShape(Rectangle())
                }
                .buttonStyle(PressStyle())
                .accessibilityLabel("Мой профиль: \(decl.kind?.name ?? "профиль"). Открыть параметры")
            }
        }
    }
}

/// «О портфеле»: те же показатели, что клиент видел при сборке, — по бумагам, которые сейчас на счёте.
/// Рамки профиля стоят отдельным блоком: «от BBB+» в портфеле и «не ниже BB-» в профиле не путаются.
struct PortfolioAbout: View {
    let decl: Decl
    /// Облигации на счёте.
    var positions: [BOverviewPosition] = []
    /// Средняя доходность к погашению по счёту; nil — ещё не посчитана.
    var yield: Double? = nil
    var openProfile: () -> Void = {}

    var body: some View {
        VStack(spacing: 16) {
            if !positions.isEmpty {
                Card(padding: 18, spacing: 0) {
                    Text("О портфеле").font(F.h3).padding(.bottom, 4)
                    ForEach(PortfolioFacts.rows(papers: positions.map(\.fact), yield: yield, decl: decl)) { row in
                        KVRow(label: row.label, value: row.value, valueColor: row.outside ? T.orange : .white)
                    }
                    Button(action: openProfile) {
                        HStack(spacing: 8) {
                            Text("Профиль").font(F.body)
                            Spacer(minLength: 12)
                            if let k = decl.kind {
                                ArtImage(art: .medal(k), size: 22)
                                Text(k.name).font(F.body).lineLimit(1)
                            }
                            Image(systemName: "chevron.right").font(.system(size: 13, weight: .semibold)).foregroundStyle(T.muted)
                        }
                        .foregroundStyle(.white).padding(.vertical, 14).contentShape(Rectangle())
                    }
                    .buttonStyle(PressStyle())
                    .accessibilityLabel("Мой профиль: \(decl.kind?.name ?? "профиль"). Открыть параметры")
                }
            }
            Card(spacing: 18) {
                Text("Условия профиля").font(F.h3)
                IconRow(icon: "star.leadinghalf.filled", color: T.card2, title: "Рейтинг не ниже \(decl.min_rating)",
                        sub: decl.max_issuer_share_pct == 100 ? Decl.unlimitedIssuerLabel : "На одну компанию до \(num(decl.max_issuer_share_pct, 0))%")
                IconRow(icon: "calendar", color: T.card2, title: "Срок до \(yearsTxt(decl.horizon_months))",
                        sub: "Погашение не позже \(ruDate(Calendar.current.date(byAdding: .month, value: decl.horizon_months, to: Date()) ?? Date(), "dd.MM.yyyy"))")
                IconRow(icon: "percent", color: T.card2, title: "Купоны", sub: decl.coupon_policy == "reinvest" ? "Реинвестировать" : "Остаются на счёте")
            }
        }
    }
}

/// «2027-03-15» → «15.03.2027».
func dmy(_ iso: String) -> String {
    let p = iso.prefix(10).split(separator: "-")
    return p.count == 3 ? "\(p[2]).\(p[1]).\(p[0])" : iso
}

/// Что показать после отправки заявок: заголовок, сумма и подсказка следующего шага.
struct ExecResult: Equatable {
    enum Kind { case sent, failed, stale }
    var kind = Kind.failed
    var title = ""
    var subtitle = ""
    var bannerTitle = ""
    var bannerText = ""
    /// Лимитные заявки ждут своей цены: подсказка и ссылка ведут в активные заявки.
    var limit = false

    nonisolated init(basket: BBasket?) {
        let legs = basket?.legs ?? []
        let sent = legs.filter { $0.status == "submitted" }
        limit = basket?.price_policy == BuyMode.weekVWAP
        if basket?.status == "stale" {
            kind = .stale; title = "Профиль изменился"; subtitle = "Соберите новую корзину"
        } else if sent.isEmpty {
            kind = .failed; title = "Заявки не прошли"
        } else {
            kind = .sent
            let n = sent.count
            // «Отправлена 1 заявка», «Отправлено 2 заявки», «Отправлено 10 заявок».
            let one = n % 10 == 1 && n % 100 != 11
            let verb = limit ? (one ? "Выставлена" : "Выставлено") : (one ? "Отправлена" : "Отправлено")
            title = "\(verb) \(n) \(plural(n, ["заявка", "заявки", "заявок"]))"
            subtitle = "на \(rub(sent.reduce(0) { $0 + ($1.amount_rub ?? 0) }))"
        }
        if limit {
            bannerTitle = "Заявки ждут своей цены"
            bannerText = "Что не исполнится за день, предложим купить по рынку"
        } else {
            bannerTitle = "Когда придут купоны?"
            bannerText = "Спросите агента о выплатах"
        }
    }
}

/// Результат покупки в виде экрана Т-Инвестиций: карточка с логотипами бумаг, подсказка следующего шага,
/// ссылка и кнопка «Закрыть» на фоне с размытым свечением в цветах эмитентов.
struct ExecViewOnline: View {
    @EnvironmentObject var s: AppStore

    var body: some View {
        let b = s.obBasketID.flatMap { s.beBaskets[$0] }
        let legs = b?.legs ?? []
        let sent = legs.filter { $0.status == "submitted" }
        let failed = legs.filter { $0.status == "failed" }
        let result = ExecResult(basket: b)
        let shown = sent.isEmpty ? legs : sent
        VStack(spacing: 16) {
            Spacer(minLength: 0).frame(maxHeight: 150)
            VStack(spacing: 0) {
                Group {
                    if result.kind == .sent { logos(shown) }
                    else {
                        Image(systemName: "xmark").font(.system(size: 30, weight: .bold)).foregroundStyle(.white)
                            .frame(width: 80, height: 80).background(Circle().fill(Color(hex: 0x48484A)))
                    }
                }
                .frame(height: 80)
                Text(result.title).font(.app(22, .bold)).multilineTextAlignment(.center).padding(.top, 22)
                if !result.subtitle.isEmpty { Text(result.subtitle).font(.app(17)).foregroundStyle(T.muted).padding(.top, 4) }
            }
            .padding(.top, 60).padding(.bottom, 40).padding(.horizontal, 16).frame(maxWidth: .infinity)
            .background(Color(hex: 0x2C2C2E), in: RoundedRectangle(cornerRadius: 28, style: .continuous))
            .accessibilityElement(children: .combine)
            if result.kind == .sent {
                Button {
                    if result.limit { s.obFinishOnline(open: .orders) } else {
                        s.obFinishOnline()
                        s.chatDraft = "Покажи, когда придут купоны и сколько я получу по портфелю"
                        s.portfolioTab = "Чат"
                    }
                } label: { banner(result) }
                .buttonStyle(PressStyle())
            }
            if !failed.isEmpty {
                VStack(alignment: .leading, spacing: 10) {
                    Text("Не отправлены · \(failed.count)").font(.app(17, .semibold))
                    ForEach(Array(failed.prefix(4).enumerated()), id: \.offset) { _, l in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(l.name ?? "Облигация").font(.app(15))
                            Text(l.message ?? "не отправлена").font(.app(13)).foregroundStyle(T.orange).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading).padding(20)
                .background(Color(hex: 0x2C2C2E), in: RoundedRectangle(cornerRadius: 24, style: .continuous))
            }
            Spacer(minLength: 0)
            Button(result.limit ? "Активные заявки" : "История операций") { s.ordersStartActive = result.limit; s.obFinishOnline(open: .orders) }
                .font(.app(17)).foregroundStyle(T.blue).frame(height: 44)
            Button { s.obFinishOnline() } label: {
                Text("Закрыть").font(F.body).foregroundStyle(T.blue).frame(maxWidth: .infinity, minHeight: 56)
                    .background(Color(hex: 0x3A3A3C).opacity(0.72), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            }
            .buttonStyle(PressStyle())
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .background { ExecBackdrop(colors: shown.prefix(3).map { GeneratedLogo.tint(name: $0.name ?? "", color: $0.logo_color ?? s.portfolioBrand(name: $0.name ?? "", instrumentId: $0.instrument_id)?.color) }) }
        .navigationBarBackButtonHidden(true)
        .toolbar(.hidden, for: .navigationBar)
    }

    /// До трёх логотипов купленных бумаг внахлёст; одна бумага — один крупный логотип, как в референсе.
    private func logos(_ legs: [BBasket.Leg]) -> some View {
        let first = Array(legs.prefix(3))
        let size: CGFloat = first.count == 1 ? 80 : 64
        return HStack(spacing: -18) {
            ForEach(Array(first.enumerated()), id: \.offset) { i, l in
                let name = l.name ?? "Облигация"
                let brand = s.portfolioBrand(name: name, instrumentId: l.instrument_id)
                BondLogo(logo: l.logo ?? brand?.logo, color: l.logo_color ?? brand?.color, name: name, size: size)
                    .overlay(Circle().stroke(Color(hex: 0x2C2C2E), lineWidth: first.count == 1 ? 0 : 3))
                    .zIndex(Double(first.count - i))
            }
        }
    }

    private func banner(_ r: ExecResult) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 5) {
                Text(r.bannerTitle).font(.app(17, .bold)).lineLimit(1).minimumScaleFactor(0.8)
                Text(r.bannerText).font(.app(14)).opacity(0.92).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
            .foregroundStyle(.white).multilineTextAlignment(.leading)
            Spacer(minLength: 8)
            ZStack {
                Circle().fill(.white.opacity(0.22)).frame(width: 60, height: 60)
                Image(systemName: r.limit ? "clock.fill" : "calendar").font(.system(size: 26, weight: .semibold)).foregroundStyle(.white)
            }
        }
        .padding(.leading, 20).padding(.trailing, 14).frame(height: 84)
        .background(LinearGradient(colors: [Color(hex: 0x7CD3E6), Color(hex: 0xA6E0B4), Color(hex: 0xDDEB8C)],
                                   startPoint: .bottomLeading, endPoint: .topTrailing),
                    in: RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

/// Фон экрана результата: тёмный, с размытым свечением в цветах купленных бумаг сверху и жёлтым — у кнопок.
private struct ExecBackdrop: View {
    let colors: [Color]
    var body: some View {
        GeometryReader { g in
            ZStack {
                Color(hex: 0x1B1C1E)
                Circle().fill(Color.white.opacity(0.16)).frame(width: 190, height: 110)
                    .position(x: g.size.width * 0.42, y: 90)
                Circle().fill((colors.first ?? T.blue).opacity(0.13)).frame(width: 220, height: 220)
                    .position(x: g.size.width * 0.08, y: 150)
                Circle().fill((colors.dropFirst().first ?? Color.black).opacity(0.11)).frame(width: 200, height: 200)
                    .position(x: g.size.width * 0.86, y: 200)
                Ellipse().fill(T.yellow.opacity(0.26)).frame(width: g.size.width * 0.9, height: 150)
                    .position(x: g.size.width * 0.36, y: g.size.height - 125)
            }
            .blur(radius: 46)
        }
        .ignoresSafeArea()
    }
}

/// Бумага, карточку которой открыли шторкой поверх настройки.
struct AssetRef: Identifiable, Hashable { let id: String }
