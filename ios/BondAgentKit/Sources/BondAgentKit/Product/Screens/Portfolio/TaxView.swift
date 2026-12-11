import SwiftUI

// Раздел «Налоги» в портфеле. Сверху — главный ответ: сколько налога возьмут с купонов за 12 месяцев и сколько
// останется на руки. Ниже — строки по делу: ставка, продажа, бумаги, уже удержанное. Пояснения закона и правил
// спрятаны в шторки: на экране цифры, а не абзацы.
// Суммы, купоны по годам и шкалу отдаёт сервер. Ставку с 2027 года определяет совокупный доход клиента:
// его клиент выбирает в шторке, выбор хранится только на телефоне, а налог по выбранной ставке считает код ниже.

struct TaxRow: Identifiable, Equatable {
    let id: String
    let position: BTaxPosition
    /// База налога: купоны за 12 месяцев или прибыль при продаже.
    let base: Double
    let tax: Double
}

/// Бумаги для списка: налог с купонов за 12 месяцев или налог при продаже, от большего к меньшему.
/// Налог с купонов — по ставке года выплаты, если сервер прислал купоны по годам.
/// Налог при продаже — доля налога saleTotal, которая приходится на прибыль бумаги: он уже учитывает убыточные
/// бумаги и убыток продаж года. Налог с прибыли уже сделанных продаж к бумагам на счёте не относится.
func taxRows(_ positions: [BTaxPosition], sale: Bool, plan: TaxPlan? = nil, saleTotal: Double? = nil) -> [TaxRow] {
    let gains = positions.reduce(0) { $0 + max($1.gain_rub, 0) }
    return positions.compactMap { p -> TaxRow? in
        if sale {
            guard let saleTotal else { return TaxRow(id: p.id, position: p, base: p.gain_rub, tax: p.gain_tax_rub) }
            let share = gains > 0 ? max(p.gain_rub, 0) / gains : 0
            return TaxRow(id: p.id, position: p, base: p.gain_rub, tax: (saleTotal * share * 100).rounded() / 100)
        }
        if let plan, let years = p.coupons_by_year {
            let split = plan.coupons(years)
            return TaxRow(id: p.id, position: p, base: split.coupons, tax: split.tax)
        }
        guard let coupons = p.coupons_rub, let tax = p.coupon_tax_rub else { return nil }
        return TaxRow(id: p.id, position: p, base: coupons, tax: tax)
    }
    .sorted { $0.tax != $1.tax ? $0.tax > $1.tax : $0.position.name < $1.position.name }
}

/// «2,4 млн ₽» из 2 400 000.
func taxThresholdText(_ rub: Double, unit: Bool = true) -> String {
    let m = rub / 1_000_000
    return "\(num(m, m == m.rounded() ? 0 : 1))\u{00A0}млн" + (unit ? "\u{00A0}₽" : "")
}

/// Подпись ступени шкалы: «до 2,4 млн», «2,4–5 млн», «от 50 млн».
func taxBracketLabel(_ b: BTaxBracket, unit: Bool = false) -> String {
    let tail = unit ? "\u{00A0}₽" : ""
    guard let to = b.to_rub else { return "от \(taxThresholdText(b.from_rub, unit: false))" + tail }
    if b.from_rub <= 0 { return "до \(taxThresholdText(to, unit: false))" + tail }
    let from = num(b.from_rub / 1_000_000, b.from_rub.truncatingRemainder(dividingBy: 1_000_000) == 0 ? 0 : 1)
    return "\(from)–\(taxThresholdText(to, unit: false))" + tail
}

/// Налог по году получения дохода. До перехода на шкалу — базовая ставка отдельной базы, после — ставка
/// ступени, которую выбрал клиент. Брокер удерживает базовую ставку всегда, остальное доначисляет ФНС.
struct TaxPlan: Equatable {
    let baseRate: Double
    let agentRate: Double
    let fromYear: Int
    let clientRate: Double

    init?(_ d: BTaxSummary, bracket: Int) {
        guard let scale = d.scale, !scale.isEmpty, let from = d.progressive_from_year else { return nil }
        baseRate = d.rate_pct
        agentRate = d.agent_rate_pct ?? d.rate_pct
        fromYear = from
        clientRate = scale[min(max(bracket, 0), scale.count - 1)].rate_pct
    }

    func rate(_ year: Int) -> Double { year >= fromYear ? clientRate : baseRate }

    struct Split: Equatable {
        var coupons = 0.0
        /// Налог всего.
        var tax = 0.0
        /// Из него удержит брокер в день выплаты.
        var withheld = 0.0
        var extra: Double { max(tax - withheld, 0) }
    }

    func coupons(_ years: [BTaxYearCoupons]) -> Split {
        years.reduce(into: Split()) { s, y in
            s.coupons += y.coupons_rub
            s.tax += round2(y.coupons_rub * rate(y.year) / 100)
            s.withheld += round2(y.coupons_rub * agentRate / 100)
        }
    }

    /// Итог года по продажам: результат уже сделанных продаж плюс прибыль от продажи того, что на счёте, сегодня.
    /// С него брокер и считает налог; у старого сервера результата продаж нет — остаётся прибыль на счёте.
    static func yearResult(gain: Double, realized: Double?) -> Double { gain + (realized ?? 0) }

    /// Часть этого итога, которая приходится на бумаги на счёте: убыток уже сделанных продаж её уменьшает,
    /// а их прибыль — нет. По ней налог делится между бумагами в списке.
    static func holdingsBase(gain: Double, realized: Double?) -> Double { max(gain + min(realized ?? 0, 0), 0) }

    /// Налог с прибыли от продажи в году year; с убытка налога нет.
    func sale(_ gain: Double, year: Int) -> Double { gain > 0 ? round2(gain * rate(year) / 100) : 0 }

    private func round2(_ x: Double) -> Double { (x * 100).rounded() / 100 }
}

/// Знак раздела: калькулятор-«листик». Форма и пропорции сняты с референса: у корпуса, экрана и клавиш
/// скруглены левый верхний и правый нижний углы. Цвета — нейтральные, как у иконок в строках «О портфеле»:
/// серый корпус и белые клавиши; сквозь экран и высокую клавишу корпус просвечивает на четверть.
struct TaxGlyph: View {
    var height: CGFloat = 48
    private static let aspect: CGFloat = 82.0 / 90.0
    private static let ink = Color.white

    var body: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            func leaf(_ x0: CGFloat, _ y0: CGFloat, _ x1: CGFloat, _ y1: CGFloat, _ radius: CGFloat) -> Path {
                UnevenRoundedRectangle(cornerRadii: .init(topLeading: radius * w, bottomLeading: 0.012 * w,
                                                          bottomTrailing: radius * w, topTrailing: 0.012 * w), style: .continuous)
                    .path(in: CGRect(x: x0 * w, y: y0 * h, width: (x1 - x0) * w, height: (y1 - y0) * h))
            }
            let shade = GraphicsContext.Shading.linearGradient(
                Gradient(colors: [Color(hex: 0x48484A), Color(hex: 0x333336)]),
                startPoint: .zero, endPoint: CGPoint(x: w, y: h))
            ctx.fill(leaf(0, 0, 1, 1, 0.21), with: shade)
            for (x0, x1) in [(0.146, 0.329), (0.415, 0.61)] as [(CGFloat, CGFloat)] {
                for (y0, y1) in [(0.511, 0.667), (0.711, 0.867)] as [(CGFloat, CGFloat)] {
                    ctx.fill(leaf(x0, y0, x1, y1, 0.07), with: .color(Self.ink))
                }
            }
            ctx.opacity = 0.75
            ctx.fill(leaf(0.146, 0.144, 0.854, 0.356, 0.07), with: .color(Self.ink))
            ctx.fill(leaf(0.695, 0.511, 0.854, 0.861, 0.07), with: .color(Self.ink))
        }
        .frame(width: height * Self.aspect, height: height)
        .accessibilityHidden(true)
    }
}

/// Пояснение, которое открывается шторкой из блока «Что важно знать».
enum TaxTopic: String, Identifiable {
    case law, minimum, losses, holding
    var id: String { rawValue }
    var title: String {
        switch self {
        case .law: return "Что меняется с 2027 года"
        case .minimum: return "Минимум без налога"
        case .losses: return "Убыток уменьшает налог"
        case .holding: return "Льгота за три года владения"
        }
    }
    var sub: String {
        switch self {
        case .law: return "Доходы суммируются, ставка 13–22%"
        case .minimum: return "Только у банковских вкладов, у инвестиций нет"
        case .losses: return "Прибыль и убыток одного года суммируются"
        case .holding: return "Прибыль от продажи без налога, купоны с налогом"
        }
    }
    var text: String {
        switch self {
        case .law: return ""
        case .minimum:
            return "Минимум действует только для процентов по банковским вкладам и накопительным счетам. У инвестиций его нет. С купонов, прибыли от продажи ценных бумаг и дивидендов налог берут с первого рубля. Проценты по вкладам сверх минимума с 2027 года суммируются с остальными доходами."
        case .losses:
            return "Если в одном году продать одну бумагу с прибылью, а другую с убытком, налог возьмут только с разницы. Убыток, который не перекрыла прибыль, можно учесть в следующих годах через декларацию."
        case .holding:
            return "На купоны льгота не распространяется. Её применяет брокер при расчёте налога."
        }
    }
}

struct TaxView: View {
    @EnvironmentObject var s: AppStore
    @State private var data: BTaxSummary?
    @State private var error: String?
    @State private var sale = false
    @State private var allPapers = false
    @State private var allOperations = false
    @State private var pickRate = false
    @State private var topic: TaxTopic?
    /// Ступень шкалы по общему доходу за год. Только на телефоне: на сервер не уходит.
    @AppStorage("tbonds.tax.bracket") private var bracket = 0

    // Цвета долей — из общей палитры структуры: на руки, брокеру, доплата в ФНС.
    private static let netColor = ProposalSummary.color(3)
    private static let brokerColor = ProposalSummary.color(0)
    private static let extraColor = ProposalSummary.color(2)

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let d = data {
                    let plan = TaxPlan(d, bracket: bracket)
                    if let plan, let years = d.forecast_years, !years.isEmpty, let scale = d.scale {
                        // Налог с купонов и с прибыли при продаже — один блок из двух одинаковых частей,
                        // следом в том же виде уже удержанный. Ставка, от которой они зависят, — строкой ниже.
                        Card(padding: 20, spacing: 18) {
                            hero(plan: plan, years: years)
                            if !d.positions.isEmpty {
                                Divider2()
                                saleCard(d, plan: plan)
                            }
                        }
                        paid(d)
                        rateRow(scale, plan: plan)
                        if !d.positions.isEmpty { papers(d, plan: plan) }
                    } else {
                        // Старый сервер без шкалы и купонов по годам.
                        paidHero(d)
                        if let coupons = d.forecast_coupons_rub, let tax = d.forecast_tax_rub { flatForecast(d, coupons: coupons, tax: tax) }
                        if !d.positions.isEmpty {
                            flatSaleCard(d)
                            papers(d, plan: plan)
                        }
                        if !d.operations.isEmpty { operationsCard(d) }
                    }
                    guide(law: plan != nil)
                } else if let error {
                    Card(spacing: 12) {
                        Text(error).font(F.body).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                        CardButton("Повторить") { Task { await load() } }
                    }
                } else {
                    ProgressView().tint(.white).frame(maxWidth: .infinity).padding(.top, 140)
                }
            }
            .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .refreshable { await load(force: true) }
        // overviewGeneration меняется после сделки и обновления счёта: прерванная загрузка начинается заново.
        .task(id: [AnyHashable(s.screenReadScope), AnyHashable(s.overviewGeneration)]) { data = s.rememberedTaxes; await load() }
        .sheet(isPresented: $pickRate) {
            if let d = data, let scale = d.scale, let plan = TaxPlan(d, bracket: bracket) {
                TaxRateSheet(scale: scale, fromYear: plan.fromYear, bracket: $bracket)
                    .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
            }
        }
        .sheet(item: $topic) { t in
            TaxTopicSheet(topic: t, data: data, bracket: bracket)
                .fittedSheet().presentationBackground(T.card)
                .presentationDragIndicator(.visible)
        }
    }

    private func load(force: Bool = false) async {
        guard s.beSelected != nil else { return }
        error = nil
        do {
            var fresh = try await s.loadTaxes(force: force)
            // Купоны ещё едут от брокера: показываем, что есть, и один раз спрашиваем снова.
            if !fresh.isComplete, !fresh.positions.isEmpty {
                if data == nil { data = fresh }
                try await Task.sleep(nanoseconds: 3_000_000_000)
                fresh = try await s.loadTaxes(force: true)
            }
            // Неполный ответ не заменяет полный, который уже на экране.
            if fresh.isComplete || data?.isComplete != true { data = fresh }
        } catch is CancellationError {
        } catch { if data == nil { self.error = "Не удалось загрузить налоги" } }
    }

    // MARK: главное

    /// Главный ответ вкладки: налог с купонов за 12 месяцев и на что делится купон.
    private func hero(plan: TaxPlan, years: [BTaxYearCoupons]) -> some View {
        let split = plan.coupons(years)
        let net = max(split.coupons - split.tax, 0)
        // Налог — двумя строками по году уплаты: что удержит брокер с купонов окна (13%) и что ФНС
        // доначислит в следующем году за купоны, полученные по новой шкале.
        let first = years.map(\.year).min() ?? plan.fromYear, last = years.map(\.year).max() ?? plan.fromYear
        let withheldYears = first == last ? String(first) : "\(String(first))–\(String(last))"
        let parts: [TaxSplitSection.Part] = [
            ("На руки", net, Self.netColor),
            ("Налог в \(withheldYears) · \(pct(plan.agentRate, 0))", min(split.withheld, split.tax), Self.brokerColor),
            ("Налог в \(String(last + 1)) · \(pct(plan.clientRate - plan.agentRate, 0))", split.extra, Self.extraColor),
        ].filter { $0.1 >= 0.005 }
        return TaxSplitSection(title: "Налог с купонов за 12 месяцев", amount: split.tax,
                               caption: "Купоны \(rubT(split.coupons))", parts: parts, glyph: true)
    }

    /// Ставка клиента одной строкой; доход выбирается в шторке.
    private func rateRow(_ scale: [BTaxBracket], plan: TaxPlan) -> some View {
        let mine = scale[min(max(bracket, 0), scale.count - 1)]
        return Button { pickRate = true } label: {
            Card {
                HStack(spacing: 0) {
                    IconRow(icon: "percent", color: T.card2, title: "Ваша ставка — \(pct(plan.clientRate, 0))",
                            sub: "Доход \(taxBracketLabel(mine, unit: true)) в год")
                    Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted)
                }
            }
        }
        .buttonStyle(PressStyle()).accessibilityHint("Открывает выбор дохода за год")
    }

    /// Налог с прибыли, если продать все облигации сегодня: та же часть блока, что у купонов.
    /// Налог, если продать всё сегодня, и сколько из него удержит брокер.
    /// До перехода на шкалу налог считает сервер; после — по ставке клиента, 13% из них удержит брокер.
    private func saleToday(_ d: BTaxSummary, plan: TaxPlan) -> (tax: Double, withheld: Double) {
        let scaled = d.year >= plan.fromYear
        // Налог берут с итога года по продажам; то, что уже удержано с продаж, из него вычитается.
        let base = max(TaxPlan.yearResult(gain: d.unrealized_gain_rub, realized: d.realized_gain_rub), 0)
        let paid = d.sale_tax_paid_rub ?? 0
        let tax = scaled ? max(plan.sale(base, year: d.year) - paid, 0) : d.unrealized_tax_rub
        return (tax, scaled ? min(tax, max((base * plan.agentRate).rounded() / 100 - paid, 0)) : tax)
    }

    /// Налог, который приходится на бумаги на счёте: его делим между ними в списке «При продаже».
    private func holdingsTax(_ d: BTaxSummary, plan: TaxPlan) -> Double {
        min(plan.sale(TaxPlan.holdingsBase(gain: d.unrealized_gain_rub, realized: d.realized_gain_rub), year: d.year),
            saleToday(d, plan: plan).tax)
    }

    private func saleCard(_ d: BTaxSummary, plan: TaxPlan) -> some View {
        let gain = d.unrealized_gain_rub
        // База — итог года по продажам: с него считается налог, его и делит полоса.
        let total = TaxPlan.yearResult(gain: gain, realized: d.realized_gain_rub)
        let (tax, withheld) = saleToday(d, plan: plan)
        let parts: [TaxSplitSection.Part] = [
            ("На руки", max(total - (d.sale_tax_paid_rub ?? 0) - tax, 0), Self.netColor),
            ("Налог в \(String(d.year)) · \(pct(plan.agentRate, 0))", withheld, Self.brokerColor),
            ("Налог в \(String(d.year + 1)) · \(pct(plan.clientRate - plan.agentRate, 0))", max(tax - withheld, 0), Self.extraColor),
        ].filter { total > 0 && $0.1 >= 0.005 }   // та же полоса с легендой, что у купонов; при убытке делить нечего
        // Под суммой налога — с чего он считается; из чего этот итог сложился, показывают строки ниже.
        let caption = total < 0 ? "Убыток \(rubT(-total))" : "Прибыль \(rubT(total))"
        return VStack(alignment: .leading, spacing: 14) {
            TaxSplitSection(title: "Налог с прибыли при продаже", amount: tax, caption: caption, parts: parts)
            // Из чего сложился итог года под суммой налога: уже сделанные продажи и продажа сегодня.
            if let realized = d.realized_gain_rub, abs(realized) >= 0.005 {
                if !parts.isEmpty { Divider2() }
                VStack(spacing: 8) {
                    // Подпись называет, что это за деньги: прибыль или убыток, от уже сделанных продаж
                    // или от продажи того, что на счёте, сегодня.
                    resultRow("\(realized < 0 ? "Убыток" : "Прибыль") от продаж в \(String(d.year))", realized)
                    resultRow("\(gain < 0 ? "Убыток" : "Прибыль"), если продать сегодня", gain)
                }
            }
        }
    }

    private func resultRow(_ title: String, _ value: Double) -> some View {
        HStack(spacing: 8) {
            Text(title).font(.app(15)).lineLimit(1)
            Spacer(minLength: 8)
            Text(abs(value) < 0.005 ? rubT(0) : signedRub(value)).font(.app(15, .semibold)).lineLimit(1)
                .foregroundStyle(abs(value) < 0.005 ? .white : gainColor(value))
        }
    }

    private func flatSaleCard(_ d: BTaxSummary) -> some View {
        Card(spacing: 0) {
            Text("Налог с прибыли при продаже").font(F.h3).padding(.bottom, 4)
            KVRow(label: d.unrealized_gain_rub < 0 ? "Убыток" : "Прибыль", value: rubT(abs(d.unrealized_gain_rub)),
                  valueColor: gainColor(d.unrealized_gain_rub))
            KVRow(label: "Налог в \(String(d.year)) · \(pct(d.rate_pct, 0))", value: rubT(d.unrealized_tax_rub))
        }
    }

    private func papers(_ d: BTaxSummary, plan: TaxPlan?) -> some View {
        let rows = taxRows(d.positions, sale: sale, plan: plan, saleTotal: plan.map { holdingsTax(d, plan: $0) })
        let folded = rows.count > 3 && !allPapers
        return Card(spacing: 14) {
            Text("По бумагам").font(F.h3)
            HStack(spacing: 8) {
                chip("С купонов", on: !sale) { sale = false }
                chip("При продаже", on: sale) { sale = true }
            }
            VStack(spacing: 16) {
                ForEach(folded ? Array(rows.prefix(3)) : rows) { r in
                    Button { s.openAsset(r.position.instrument_id) } label: {
                        HStack(spacing: 12) {
                            BondLogo(logo: r.position.logo, color: r.position.logo_color, name: r.position.name, size: 44)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(r.position.name).font(.app(16, .semibold)).foregroundStyle(.white).lineLimit(1)
                                Text("\(r.position.quantity) шт · \(sale ? (r.base < 0 ? "убыток" : "прибыль") : "купоны") \(rubT(abs(r.base)))")
                                    .font(.app(14)).foregroundStyle(T.muted).lineLimit(1)
                            }
                            Spacer(minLength: 8)
                            Text(rubT(r.tax)).font(.app(16, .semibold)).foregroundStyle(.white).fixedSize()
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(PressStyle())
                }
            }
            if rows.count > 3 {
                ShowAllButton(expanded: allPapers) { withAnimation(.easeInOut(duration: 0.25)) { allPapers.toggle() } }
            }
        }
    }

    private func chip(_ title: String, on: Bool, _ action: @escaping () -> Void) -> some View {
        Button { withAnimation(.easeOut(duration: 0.2)) { action() } } label: {
            Text(title).font(.app(15, .semibold)).foregroundStyle(on ? Color.black : .white)
                .padding(.horizontal, 16).frame(height: 36)
                .background(on ? Color.white : T.card2).clipShape(Capsule())
        }
        .buttonStyle(PressStyle())
    }

    /// Что уже удержано в этом году: итоговая сумма налога, под ней сами удержания. Делить её нечего — без полосы.
    private func paid(_ d: BTaxSummary) -> some View {
        // Доход года: купоны и прибыль от продаж и погашений; убыток продаж доход не уменьшает.
        let income = d.coupons_received_rub + max(d.realized_gain_rub ?? 0, 0)
        return TaxSplitCard(title: "Удержано в \(String(d.year))", amount: d.withheld_rub,
                            caption: "Доход \(rubT(income))", parts: []) {
            if !d.operations.isEmpty {
                Divider2()
                operationRows(d)
            }
        }
    }

    @ViewBuilder private func operationRows(_ d: BTaxSummary) -> some View {
        let folded = d.operations.count > 3 && !allOperations
        VStack(spacing: 14) {
            ForEach(Array((folded ? Array(d.operations.prefix(3)) : d.operations).enumerated()), id: \.offset) { _, o in
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(o.title).font(.app(16)).foregroundStyle(.white).lineLimit(2)
                        if let date = shortDate(o.date) { Text(date).font(.app(14)).foregroundStyle(T.muted) }
                    }
                    Spacer(minLength: 8)
                    Text(signedRub(-o.amount_rub)).font(.app(16, .semibold))
                        .foregroundStyle(o.amount_rub < 0 ? T.green : .white)
                }
            }
            if d.operations.count > 3 {
                ShowAllButton(expanded: allOperations) { withAnimation(.easeInOut(duration: 0.25)) { allOperations.toggle() } }
            }
        }
        .padding(.top, 4)
    }

    /// Правила коротко: заголовок и суть строкой, подробности — в шторке.
    private func guide(law: Bool) -> some View {
        QACard(title: "Что важно знать", about: "о налогах", onAsk: { s.askOwnQuestion() }) {
            ForEach(law ? [TaxTopic.law, .minimum, .losses, .holding] : [.minimum, .losses, .holding]) { t in
                Button { topic = t } label: { QARow(title: t.title, sub: t.sub) }.buttonStyle(.plain)
            }
        }
    }

    // MARK: старый сервер без шкалы и купонов по годам

    private func paidHero(_ d: BTaxSummary) -> some View {
        Card(padding: 20, spacing: 14) {
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Удержано в \(String(d.year))").font(.app(17)).foregroundStyle(T.muted)
                    Text(rubT(d.withheld_rub)).font(.app(34, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                }
                Spacer(minLength: 0)
                TaxGlyph(height: 48)
            }
            if d.coupons_received_rub > 0 {
                VStack(spacing: 0) {
                    KVRow(label: "Купоны за год", value: rubT(d.coupons_received_rub))
                    KVRow(label: "Налог с купонов", value: rubT(d.coupon_tax_paid_rub))
                    KVRow(label: "На руки", value: rubT(d.coupons_received_rub - d.coupon_tax_paid_rub), bold: true)
                }
            }
        }
    }

    private func flatForecast(_ d: BTaxSummary, coupons: Double, tax: Double) -> some View {
        Card(spacing: 0) {
            Text("Налог с купонов за 12 месяцев").font(F.h3).padding(.bottom, 4)
            KVRow(label: "Купоны", value: rubT(coupons))
            KVRow(label: "Налог \(pct(d.rate_pct, 0))", value: rubT(tax))
            KVRow(label: "На руки", value: rubT(coupons - tax), bold: true)
        }
    }

    private func operationsCard(_ d: BTaxSummary) -> some View {
        Card(spacing: 10) {
            Text("Удержания").font(F.h3)
            operationRows(d)
        }
    }
}

/// Один налог: подпись, сумма налога, под ней база, с которой он взят, полоса долей с легендой.
/// Купоны и продажа стоят двумя такими частями в одном блоке, «Удержано» — третьей в своём.
struct TaxSplitSection: View {
    typealias Part = (String, Double, Color)
    let title: String
    let amount: Double
    let caption: String
    let parts: [Part]
    var glyph = false

    var body: some View {
        AnswerSection(title: title, answer: rubT(amount), caption: caption,
                      parts: parts.map { .init(label: $0.0, value: rubT($0.1), weight: $0.1, color: $0.2) }) {
            if glyph { TaxGlyph(height: 48) }
        }
    }
}

/// Часть налога в собственной карточке, с дополнением под ней.
struct TaxSplitCard<Extra: View>: View {
    let title: String
    let amount: Double
    let caption: String
    let parts: [TaxSplitSection.Part]
    @ViewBuilder var extra: () -> Extra

    var body: some View {
        Card(padding: 20, spacing: 18) {
            TaxSplitSection(title: title, amount: amount, caption: caption, parts: parts)
            extra()
        }
    }
}

/// Шкала строками: ступень дохода и ставка; ступень клиента выделена.
private struct TaxScaleRows: View {
    let scale: [BTaxBracket]
    let mine: Int
    var pick: ((Int) -> Void)? = nil
    var body: some View {
        Card(padding: 16, spacing: 0, bg: T.card2) {
            ForEach(Array(scale.enumerated()), id: \.offset) { i, b in
                if i > 0 { Divider2() }
                let row = HStack(spacing: 8) {
                    Text(taxBracketLabel(b, unit: true)).font(i == mine ? F.bodyB : F.body)
                    Spacer(minLength: 8)
                    Text(pct(b.rate_pct, 0)).font(i == mine ? F.bodyB : F.body)
                    if pick != nil {
                        Image(systemName: "checkmark").font(.system(size: 14, weight: .bold))
                            .foregroundStyle(T.yellow).opacity(i == mine ? 1 : 0)
                    }
                }
                .foregroundStyle(i == mine ? Color.white : T.muted)
                .padding(.vertical, 12).contentShape(Rectangle())
                if let pick {
                    Button { pick(i) } label: { row }.buttonStyle(.plain)
                        .accessibilityAddTraits(i == mine ? .isSelected : [])
                } else { row }
            }
        }
    }
}

/// Выбор дохода за год: от него с 2027 года зависит ставка на купоны и прибыль от продажи.
private struct TaxRateSheet: View {
    let scale: [BTaxBracket]
    let fromYear: Int
    @Binding var bracket: Int
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Ваш совокупный доход").font(F.h2).padding(.top, 34)
            Text("С \(String(fromYear)) года купоны и прибыль от продажи суммируются с зарплатой. Выберите совокупный доход за год с учётом инвестиций и банковских вкладов — посчитаем налог по вашей ставке.")
                .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            TaxScaleRows(scale: scale, mine: min(max(bracket, 0), scale.count - 1)) { i in
                withAnimation(.easeOut(duration: 0.15)) { bracket = i }
            }
            Spacer(minLength: 0)
            PrimaryButton("Готово") { dismiss() }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}

/// Пояснение правила. У закона — шкала с отметкой дохода клиента.
private struct TaxTopicSheet: View {
    let topic: TaxTopic
    let data: BTaxSummary?
    let bracket: Int
    @Environment(\.dismiss) private var dismiss

    private func minimumRow(_ title: String, _ sub: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(F.body)
                Text(sub).font(.app(13)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            Text(value).font(F.bodyB)
        }
        .padding(.vertical, 12)
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(topic.title).font(F.h2).fixedSize(horizontal: false, vertical: true).padding(.top, 34)
            if topic == .law, let d = data, let scale = d.scale {
                Text("Купоны, прибыль от продажи и проценты по вкладам сверх необлагаемого минимума суммируются с зарплатой и облагаются по шкале. Ставка действует на часть дохода внутри ступени.")
                    .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                TaxScaleRows(scale: scale, mine: min(max(bracket, 0), scale.count - 1))
                // Брокер видит только доход на своём счёте, поэтому с 2027 года удерживает базовую ставку,
                // а налог по шкале с учётом всех доходов считает ФНС. В 2026 году брокер сам удерживает и 15% сверх порога.
                Text("С \(String(d.year + 1)) года брокер удерживает \(pct(d.agent_rate_pct ?? d.rate_pct, 0)). Если ваша ставка выше, разницу ФНС посчитает по итогам года и пришлёт уведомление. Для доходов \(String(d.year)) года действуют прежние ставки \(pct(d.rate_pct, 0)) до \(taxThresholdText(d.threshold_rub)) и \(pct(d.high_rate_pct, 0)) выше, их удерживает брокер.")
                    .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            } else if topic == .minimum {
                // Только вклады и накопительные счета; цифры строками, как в пояснении о лимите.
                // Минимум = 1 млн ₽ × максимальная ключевая ставка года. Пример только за 2026 год:
                // его максимум уже известен (16% на 1 января), а ставку за 2027 год мы не знаем.
                Card(padding: 16, spacing: 0, bg: T.card2) {
                    minimumRow("За 2026 год", "1 млн ₽ × 16%, максимальная ставка ЦБ", "160 000 ₽")
                }
                Text(topic.text).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            } else if topic == .holding {
                // Льгота на долгосрочное владение: 3 млн ₽ прибыли без налога за каждый полный год владения.
                Card(padding: 16, spacing: 0, bg: T.card2) {
                    minimumRow("Срок владения", "Со дня покупки, без перерыва", "от 3 лет")
                    Divider2()
                    minimumRow("Прибыль без налога", "При продаже или погашении, за каждый год", "3 млн ₽")
                    Divider2()
                    minimumRow("За три года", "3 млн ₽ × 3 полных года", "9 млн ₽")
                }
                Text(topic.text).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            } else {
                Text(topic.text).font(F.body).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            PrimaryButton("Понятно") { dismiss() }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}
