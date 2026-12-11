import SwiftUI

// Изменение активной заявки, как в Т‑Инвестициях: предупреждение «отменим эту и выставим новую»,
// затем экран заявки с ценой и количеством, затем подтверждение. Заявка уходит только после подтверждения клиента.
// Размеры и цвета экрана заявки сняты со снимка Т‑Инвестиций.

/// Проверка и расчёты формы — отдельно от экрана, чтобы их проверяли тесты.
enum OrderChange {
    enum Problem: Equatable {
        case lots, price, step(String), unchanged
        var text: String? {
            switch self {
            case .lots: return "Укажите количество"
            case .price: return "Укажите цену"
            case .step(let step): return "Цена должна быть кратна шагу \(step)"
            case .unchanged: return nil   // кнопка просто недоступна: менять нечего
            }
        }
    }

    static func decimal(_ text: String) -> Decimal? {
        let cleaned = text.replacingOccurrences(of: ",", with: ".").replacingOccurrences(of: "\u{00A0}", with: "").trimmingCharacters(in: .whitespaces)
        guard !cleaned.isEmpty, let value = Decimal(string: cleaned, locale: Locale(identifier: "en_US_POSIX")) else { return nil }
        return value
    }

    /// Число для поля ввода и для подписи: запятая, без конечных нулей.
    static func text(_ value: Decimal) -> String {
        NSDecimalNumber(decimal: value).stringValue.replacingOccurrences(of: ".", with: ",")
    }

    static func problem(_ form: BOrderChangeForm, lots: Int, price: String) -> Problem? {
        guard lots >= 1, lots <= 1_000_000 else { return .lots }
        guard let value = decimal(price), value > 0 else { return .price }
        if let step = form.price_step.flatMap(decimal), step > 0 {
            var ratio = value / step, rounded = Decimal()
            NSDecimalRound(&rounded, &ratio, 0, .plain)
            if rounded * step != value { return .step(text(step)) }
        }
        if lots == form.lots, value == decimal(form.price) { return .unchanged }
        return nil
    }

    /// Цена на шаг вверх или вниз; ниже одного шага не опускается.
    static func stepped(_ form: BOrderChangeForm, price: String, up: Bool) -> String {
        guard let step = form.price_step.flatMap(decimal), step > 0 else { return price }
        let current = decimal(price) ?? decimal(form.price) ?? step
        return text(max(current + (up ? step : -step), step))
    }

    /// Облигацию можно показывать и вводить в рублях: проценты номинала пересчитываются через номинал.
    static func hasRubles(_ form: BOrderChangeForm) -> Bool { form.price_type == "PRICE_TYPE_POINT" && (form.nominal_rub ?? 0) > 0 }

    /// Цена из поля ввода в единицах заявки: у облигации это всегда проценты номинала.
    static func points(_ form: BOrderChangeForm, shown: String, rubles: Bool) -> String {
        guard rubles, hasRubles(form), let value = decimal(shown) else { return shown }
        return text(value / Decimal(form.nominal_rub ?? 0) * 100)
    }

    /// Цена заявки для поля ввода: в рублях или в единицах заявки.
    static func shown(_ form: BOrderChangeForm, points: String, rubles: Bool) -> String {
        guard let value = decimal(points) else { return points }
        return text(rubles && hasRubles(form) ? value / 100 * Decimal(form.nominal_rub ?? 0) : value)
    }

    /// Знак после цены: у облигации цена — проценты номинала, у остальных бумаг рубли.
    static func suffix(_ form: BOrderChangeForm) -> String { form.price_type == "PRICE_TYPE_POINT" ? "%" : "₽" }

    /// Цена одной бумаги в рублях.
    private static func unitRub(_ form: BOrderChangeForm, _ price: Decimal) -> Decimal {
        form.price_type == "PRICE_TYPE_POINT" ? price / 100 * Decimal(form.nominal_rub ?? 0) : price
    }

    /// Сумма заявки в рублях.
    static func amount(_ form: BOrderChangeForm, lots: Int, price: String) -> Double? {
        guard lots > 0, let value = decimal(price), value > 0 else { return nil }
        let total = NSDecimalNumber(decimal: unitRub(form, value) * Decimal(lots * form.lot_size)).doubleValue
        return total > 0 ? total : nil
    }

    /// Последняя цена рынка в рублях за бумагу — для шапки экрана.
    static func lastRub(_ form: BOrderChangeForm) -> Double? {
        guard let last = form.last_price.flatMap(decimal), last > 0 else { return nil }
        let value = NSDecimalNumber(decimal: unitRub(form, last)).doubleValue
        return value > 0 ? value : nil
    }

    /// На сколько процентов цена заявки отличается от последней цены рынка.
    static func changePct(_ form: BOrderChangeForm, price: String) -> Double? {
        guard let last = form.last_price.flatMap(decimal), last > 0, let value = decimal(price), value > 0 else { return nil }
        return NSDecimalNumber(decimal: (value - last) / last * 100).doubleValue
    }

    /// Сколько штук доступно: у покупки — на свободные деньги вместе с деньгами этой заявки, у продажи — бумаги на счёте.
    static func available(_ form: BOrderChangeForm, price: String) -> Int? {
        if form.direction == "ORDER_DIRECTION_SELL" {
            return form.sell_max_lots.map { ($0 + form.lots) * form.lot_size }
        }
        guard let money = form.buy_money_rub, let own = decimal(form.price), let value = decimal(price), value > 0 else { return nil }
        let piece = unitRub(form, value)
        guard piece > 0 else { return nil }
        let budget = Decimal(money) + unitRub(form, own) * Decimal(form.lots * form.lot_size)
        let lots = NSDecimalNumber(decimal: budget / (piece * Decimal(form.lot_size))).doubleValue.rounded(.down)
        return lots.isFinite && lots >= 0 ? Int(lots) * form.lot_size : nil
    }

    /// Строки при переносе по словам, если в строку помещается perLine знаков.
    static func wrappedLines(_ text: String, perLine: Int) -> Int {
        var lines = 1, used = 0
        for word in text.split(separator: " ").map(\.count) {
            if used > 0, used + 1 + word <= perLine { used += 1 + word; continue }
            if used > 0 { lines += 1 }
            lines += max(word - 1, 0) / perLine
            used = word > perLine ? (word - 1) % perLine + 1 : word
        }
        return lines
    }

    static func priceText(_ form: BOrderChangeForm, price: String) -> String {
        let value = decimal(price).map(text) ?? price
        return form.price_unit == "₽" ? "\(value)\u{00A0}₽" : "\(value)\(form.price_unit.hasPrefix("%") ? "" : " ")\(form.price_unit)"
    }
}

/// Шторка перед изменением: заявку отменят и выставят новую.
struct OrderChangeWarning: View {
    static let warnKey = "tbonds.orders.warnBeforeChange"
    static var enabled: Bool { UserDefaults.standard.object(forKey: warnKey) as? Bool ?? true }
    let onContinue: () -> Void
    @AppStorage(OrderChangeWarning.warnKey) private var warn = true

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Чтобы изменить заявку, отменим эту и выставим новую")
                .font(.app(20, .bold)).fixedSize(horizontal: false, vertical: true).padding(.top, 38)
            Text("Внесите изменения — они сохранятся в новой заявке")
                .font(.app(17)).fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            Toggle(isOn: $warn) { Text("Предупреждать каждый раз").font(.app(17)) }
                .tint(T.blue).padding(.horizontal, 16).frame(height: 57)
                .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                .padding(.top, 12)
            Spacer(minLength: 21)
            PrimaryButton("Продолжить", action: onContinue)
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
    }
}

/// Экран заявки: направление, бумага и её цена, счёт, поля цены и количества, кнопка.
struct OrderTicketView: View {
    let order: BActiveOrder
    /// Отправка изменения: её делает модель списка, она же покажет результат и обновит заявки.
    let submit: (_ lots: Int, _ price: String, _ priceType: String) async -> Void

    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var form: BOrderChangeForm?
    @State private var loadError: String?
    @State private var lots = 1
    /// Цена в поле ввода — в тех единицах, которые сейчас показаны (рубли или проценты номинала).
    @State private var price = ""
    /// Облигация показывается в рублях, как в Т‑Инвестициях; стрелки у цены переключают на проценты номинала.
    @State private var rubles = true
    @State private var confirming = false
    @State private var width: CGFloat = 402
    /// Почему заявку нельзя отправить; появляется после нажатия на кнопку и гаснет при правке.
    @State private var hint: String?
    @FocusState private var editingPrice: Bool

    private enum Tone {
        static let page = Color(hex: 0x020308)
        static let panel = Color(hex: 0x1C1C1E)
        static let field = Color(hex: 0x2C2C2E)
        static let chip = Color(hex: 0x323234)
        static let key = Color(hex: 0x4D4D4D)
        static let muted = Color(hex: 0x9EA0A4)
        static let yellow = Color(hex: 0xFEDD2D)
        static let ink = Color(hex: 0x332F0C)
    }

    private var glow: Color? {
        guard let color = logoColor, !color.isEmpty, color.lowercased() != "#000000" else { return nil }
        return brandTint(color)
    }
    private var sell: Bool { order.direction == "ORDER_DIRECTION_SELL" }
    private var name: String { form?.instrument ?? order.instrument }
    private var logoColor: String? { form?.logo_color ?? order.logo_color ?? s.portfolioBrand(name: order.instrument)?.color }
    private var inRubles: Bool { form.map { rubles && OrderChange.hasRubles($0) } ?? false }
    /// Цена в единицах заявки: с ней идут проверка, расчёты и сама заявка.
    private var points: String { form.map { OrderChange.points($0, shown: price, rubles: inRubles) } ?? price }
    private var problem: OrderChange.Problem? { form.flatMap { OrderChange.problem($0, lots: lots, price: points) } }
    private var unitSuffix: String { inRubles ? "₽" : form.map(OrderChange.suffix) ?? "₽" }
    private func shownPrice(_ form: BOrderChangeForm, _ points: String) -> String {
        "\(OrderChange.shown(form, points: points, rubles: inRubles))\(unitSuffix == "%" ? "%" : "\u{00A0}₽")"
    }
    private var problemText: String? {
        guard let form, let problem else { return nil }
        if case .step(let step) = problem { return "Цена должна быть кратна шагу \(shownPrice(form, step))" }
        return problem.text ?? "Измените цену или количество"
    }
    private var accountLine: String {
        let account = s.beAccounts.first { $0.id == s.beSelected }?.name ?? "Брокерский счет"
        guard let cash = s.beOverview?.cash else { return account }
        return "\(rub(cash.rounded(.down))) · \(account)"
    }

    var body: some View {
        // Клавиатура ложится поверх экрана и не сдвигает его: размер берём у GeometryReader, который её не замечает.
        GeometryReader { geo in
            content(Self.squeeze(geo.size.height)).frame(width: geo.size.width, height: geo.size.height)
                .onAppear { width = geo.size.width }
        }
        .ignoresSafeArea(.keyboard, edges: .bottom)
        .background(alignment: .top) {
            ZStack(alignment: .top) {
                Tone.page
                // Мягкое свечение цвета бумаги в шапке, как на экране заявки Т‑Инвестиций.
                // У бумаги без своего цвета (чёрный бренд) свечение серое, а не придуманное по названию.
                if let glow {
                    RadialGradient(colors: [glow.opacity(0.26), .clear], center: UnitPoint(x: 0.2, y: 0.12), startRadius: 0, endRadius: 330)
                } else {
                    RadialGradient(colors: [Color(hex: 0x343434), .clear], center: UnitPoint(x: 0.5, y: 0.02), startRadius: 0, endRadius: 270)
                }
            }
            .ignoresSafeArea()
        }
        .contentShape(Rectangle()).onTapGesture { editingPrice = false }
        .sheet(isPresented: $confirming) { confirmation }
        .task { await load() }
        .onChange(of: price) { hint = nil }
        .onChange(of: lots) { hint = nil }
        .preferredColorScheme(.dark)
    }

    /// Доля промежутков, которая помещается на экран: на больших 1, на маленьких промежутки сжимаются,
    /// а кнопка «Назад» и кнопка заявки всегда остаются на экране.
    private static func squeeze(_ height: CGFloat) -> CGFloat { min(max((height - 560) / 255, 0.28), 1) }

    private func content(_ k: CGFloat) -> some View {
        VStack(spacing: 0) {
            topBar.padding(.top, k < 1 ? 4 : -3)
            header.padding(.top, 37 * k).padding(.horizontal, 29)
            accountPill.padding(.horizontal, 16.5).padding(.top, 29.8 * k)
            Text(currentLine).font(.app(13.7)).foregroundStyle(Color(hex: 0xB9BABE)).multilineTextAlignment(.center)
                .frame(maxWidth: .infinity).frame(height: 20 + 58.5 * k).padding(.horizontal, 40)
            panel(k)
        }
    }

    /// Что сейчас стоит в заявке: остаток и цена.
    private var currentLine: String {
        guard let form else { return loadError ?? "" }
        return "Сейчас в заявке \(form.lots * form.lot_size) шт по \(shownPrice(form, form.price))"
    }

    // MARK: Шапка

    private var topBar: some View {
        ZStack {
            HStack {
                Button { dismiss() } label: {
                    Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).foregroundStyle(.white)
                        .frame(width: 44, height: 44, alignment: .leading)
                }.buttonStyle(.plain).accessibilityLabel("Назад")
                Spacer()
            }
            .padding(.leading, 24)
            // Направление у заявки менять нельзя: выбранная половина показывает, что это за заявка.
            HStack(spacing: 0) { side("Купить", on: !sell); side("Продать", on: sell) }
                .padding(2.4).frame(width: 183.5, height: 36.7)
                .background(Color.white.opacity(0.1)).clipShape(Capsule())
        }
        .frame(height: 36.7)
    }

    private func side(_ title: String, on: Bool) -> some View {
        Text(title).font(.app(13.9, .semibold)).foregroundStyle(on ? Color.black : Color.white)
            .frame(maxWidth: .infinity, maxHeight: .infinity).background(on ? Color.white : Color.clear).clipShape(Capsule())
            .accessibilityAddTraits(on ? .isSelected : [])
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8.5) {
                let brand = s.portfolioBrand(name: order.instrument)
                BondLogo(logo: form?.logo ?? order.logo ?? brand?.logo, color: logoColor, name: order.instrument, size: 24.5)
                Text(name).font(.app(14, .semibold)).lineLimit(1)
            }
            HStack(alignment: .firstTextBaseline, spacing: 9) {
                Text(headerPrice).font(.app(31, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                if let form, OrderChange.hasRubles(form) {
                    Button {
                        let current = points
                        rubles.toggle()
                        price = OrderChange.shown(form, points: current, rubles: rubles)
                    } label: {
                        Image(systemName: "arrow.up.arrow.down").font(.system(size: 13, weight: .bold)).foregroundStyle(Color(hex: 0xC7C7CC))
                            .frame(width: 30, height: 30, alignment: .leading).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).accessibilityLabel(inRubles ? "Показать в процентах номинала" : "Показать в рублях")
                }
            }
            if let sub = headerSub {
                Text(sub).font(.app(13.6)).foregroundStyle(Color(hex: 0xD1D1D6)).lineLimit(1).padding(.top, -1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// Рыночная цена бумаги; пока её нет — цена из заявки.
    private var headerPrice: String {
        if let form, OrderChange.hasRubles(form), !inRubles, let last = form.last_price.flatMap(OrderChange.decimal) {
            return "\(OrderChange.text(last))%"
        }
        if let form, let last = OrderChange.lastRub(form) { return rubT(last) }
        if let total = Double(order.price), let pieces = order.quantity ?? Int(order.lots), pieces > 0 { return rubT(total / Double(pieces)) }
        return " "
    }

    /// Вторая строка под ценой облигации: та же цена в других единицах.
    private var headerSub: String? {
        guard let form, OrderChange.hasRubles(form), let last = form.last_price.flatMap(OrderChange.decimal) else { return nil }
        return inRubles ? "\(OrderChange.text(last))% от номинала" : OrderChange.lastRub(form).map(rubT)
    }

    private var accountPill: some View {
        HStack(spacing: 10) {
            Text(accountLine).font(.app(13.6, .semibold)).lineLimit(1)
            Spacer(minLength: 8)
            Image(systemName: "arrowtriangle.down.fill").font(.system(size: 7.5))
        }
        .foregroundStyle(.white).padding(.horizontal, 14.8).frame(height: 36.5)
        .background(Color.white.opacity(0.09)).clipShape(Capsule())
    }

    // MARK: Нижняя панель

    private func panel(_ k: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Capsule().fill(Color(hex: 0x616063)).frame(width: 33, height: 3.5).frame(maxWidth: .infinity).padding(.top, 9.7)
            HStack(spacing: 10) {
                Text("Лимитная").font(.app(13.9, .semibold))
                Image(systemName: "arrowtriangle.down.fill").font(.system(size: 7.5))
            }
            .foregroundStyle(.white).padding(.horizontal, 14.8).frame(height: 36.7).background(Tone.chip).clipShape(Capsule())
            .padding(.top, 23 * k)
            if let form {
                ScrollView { fields(form, k).padding(.top, 24.8 * k).padding(.bottom, 12 * k) }
                    .scrollIndicators(.hidden).scrollBounceBehavior(.basedOnSize).scrollDismissesKeyboard(.interactively)
                if let hint {
                    Text(hint).font(.app(13.7)).foregroundStyle(T.orange).frame(maxWidth: .infinity).padding(.bottom, 10)
                }
                // Кнопка всегда жёлтая, как в Т‑Инвестициях: если отправлять нечего, нажатие объясняет почему.
                Button {
                    editingPrice = false
                    if let problemText { hint = problemText } else { hint = nil; confirming = true }
                } label: {
                    Text(sell ? "Продать" : "Купить").font(.app(17)).foregroundStyle(Tone.ink)
                        .frame(maxWidth: .infinity).frame(height: 61.5)
                        .background(Tone.yellow).clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                }
                .buttonStyle(PressStyle())
                Text("Точную сумму и комиссию\nрассчитаем в момент сделки").font(.app(13.7)).foregroundStyle(Color(hex: 0x9CA0A8))
                    .multilineTextAlignment(.center).frame(maxWidth: .infinity).padding(.top, 17 * k).padding(.bottom, 16 * k)
            } else if loadError != nil {
                Spacer()
            } else {
                ProgressView().tint(.white).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding(.horizontal, 16.5)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(Tone.panel.clipShape(UnevenRoundedRectangle(topLeadingRadius: 28, topTrailingRadius: 28, style: .continuous))
            .ignoresSafeArea(edges: .bottom))
    }

    private func fields(_ form: BOrderChangeForm, _ k: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: max(12.4 * k, 6)) {
            HStack(spacing: 12) {
                field(sell ? "Продать не дешевле" : "Купить не дороже") {
                    HStack(spacing: 3) {
                        TextField("", text: $price).font(.app(16)).keyboardType(.decimalPad).focused($editingPrice).fixedSize()
                        Text(unitSuffix).font(.app(16))
                    }
                }
                .contentShape(Rectangle()).onTapGesture { editingPrice = true }
                if let change = OrderChange.changePct(form, price: points) {
                    field("Изменение") { Text("\(numT(change, 2))\u{202F}%").font(.app(16)) }
                }
            }
            field("Сумма заявки") { Text(OrderChange.amount(form, lots: lots, price: points).map(rubT) ?? "—").font(.app(16)) }
            HStack(spacing: 10.3) {
                HStack(spacing: 5.7) {
                    Text("\(lots * form.lot_size)").font(.app(16)).frame(maxWidth: .infinity, alignment: .leading).padding(.leading, 14.8)
                    key("minus") { lots = max(lots - 1, 1) }
                    key("plus") { lots = min(lots + 1, 1_000_000) }
                }
                .padding(.trailing, 5.4).frame(height: 57.2).background(Tone.field)
                .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                Text("шт").font(.app(16)).frame(width: 60, height: 57.2).background(Tone.chip)
                    .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            }
            if let available = OrderChange.available(form, price: points) {
                Text(sell ? "Доступно \(available) шт" : "Хватит на \(available) шт").font(.app(13.9, .semibold))
                    .padding(.horizontal, 14.8).frame(height: 36.3).background(Tone.chip).clipShape(Capsule())
            }
        }
    }

    private func field<Value: View>(_ label: String, @ViewBuilder value: () -> Value) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).font(.app(13.5)).foregroundStyle(Tone.muted).lineLimit(1)
            value().foregroundStyle(.white)
        }
        .padding(.horizontal, 12.4).frame(maxWidth: .infinity, alignment: .leading).frame(height: 57.2)
        .background(Tone.field).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func key(_ symbol: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 23, weight: .heavy)).foregroundStyle(.white)
                .frame(width: 45.3, height: 44.8).background(Tone.key).clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
        .buttonStyle(PressStyle()).accessibilityLabel(symbol == "plus" ? "Больше" : "Меньше")
    }

    // MARK: Подтверждение

    @ViewBuilder private var confirmation: some View {
        if let form {
            let rows: [(String, String)] = [
                ("Бумага", form.instrument), ("Количество", "\(lots * form.lot_size) шт"), ("Цена", shownPrice(form, points)),
                ("Сумма", OrderChange.amount(form, lots: lots, price: points).map(rubT) ?? "—"),
            ]
            ConfirmSheet(title: "Подтвердите изменение", rows: rows,
                         work: { await submit(lots, points.replacingOccurrences(of: ",", with: "."), form.price_type) }) {
                confirming = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { dismiss() }
            }
            .environmentObject(s)
            .confirmationSheet(rows: rows.count, extraLines: nameLines(form.instrument)).presentationBackground(T.card)
        }
    }

    /// Сколько строк сверх одной займёт название: оно стоит в правой половине карточки подтверждения.
    private func nameLines(_ name: String) -> Int {
        OrderChange.wrappedLines(name, perLine: max(Int((width - 76) / 20), 1)) - 1
    }

    private func load() async {
        guard form == nil else { return }
        do {
            let loaded = try await s.call { try await $0.orderChangeForm(order.id) }
            form = loaded; lots = loaded.lots
            price = OrderChange.shown(loaded, points: loaded.price, rubles: rubles)
        } catch {
            loadError = "Не удалось открыть заявку: \(error.localizedDescription)"
        }
    }
}
