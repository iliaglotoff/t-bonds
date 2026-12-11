import SwiftUI
import UIKit

struct NewOrderPane: View {
    @EnvironmentObject var s: AppStore
    @State private var direction = "ORDER_DIRECTION_BUY"
    @State private var selected: BOrderInstrument?
    @State private var form: BOrderForm?
    @State private var lots = "1"
    @State private var price = ""
    @State private var priceEdited = false
    @State private var picker = false
    @State private var reviewID: String?
    @State private var review = false
    @State private var error: String?
    @State private var loading = false
    @State private var busy = false
    @State private var refresh = 0
    @FocusState private var editingPrice: Bool

    private var context: String { "\(s.tradingGeneration)|\(s.beSelected ?? "")|\(selected?.id ?? "")|\(direction)|\(refresh)" }
    private var quantity: Int { Int(lots) ?? 0 }
    private var limit: Double { Double(price.replacingOccurrences(of: ",", with: ".")) ?? 0 }
    private var sell: Bool { direction == "ORDER_DIRECTION_SELL" }
    private var approximate: Double? {
        guard let f = form, let nominal = f.nominal_rub, let accrued = f.accrued_rub, limit > 0, quantity > 0 else { return nil }
        return (limit / 100 * nominal + accrued) * Double(f.lot_size * quantity)
    }
    private var valid: Bool {
        guard let f = form, f.account_id == s.beSelected, quantity > 0, quantity <= 1_000_000, limit.isFinite, limit > 0 else { return false }
        if sell, let available = f.available_lots, quantity > available { return false }
        return !loading && !busy
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("Новая заявка").font(F.h3)
            Segments(items: [("ORDER_DIRECTION_BUY", "Купить"), ("ORDER_DIRECTION_SELL", "Продать")], selected: $direction)
                .disabled(busy)
            Button { picker = true } label: {
                HStack(spacing: 12) {
                    Image(systemName: "magnifyingglass").foregroundStyle(T.yellow)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(selected?.name ?? "Выберите облигацию").font(F.bodyB).foregroundStyle(.white)
                        Text(selected?.isin.isEmpty == false ? selected!.isin : "По названию или ISIN").font(F.xs).foregroundStyle(T.muted)
                    }
                    Spacer()
                    Image(systemName: "chevron.right").foregroundStyle(T.muted)
                }.padding(16).background(T.card).clipShape(RoundedRectangle(cornerRadius: 18))
            }.buttonStyle(.plain).disabled(busy)
            if loading { HStack { ProgressView().tint(T.yellow); Text("Загружаем котировку и доступные лоты…").font(F.sm).foregroundStyle(T.muted) } }
            if let f = form {
                HStack {
                    Text(f.environment == "sandbox" ? "Учебный счёт" : "Реальный счёт").font(F.sm).foregroundStyle(T.muted)
                    Spacer()
                    Text("Лимитная заявка").font(F.sm).foregroundStyle(T.yellow)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Field2(label: "Количество лотов", text: $lots, keyboard: .numberPad)
                    HStack(spacing: 16) {
                        Button { lots = String(max(1, quantity - 1)) } label: { Image(systemName: "minus.circle.fill").font(.title2) }
                            .accessibilityLabel("Уменьшить количество лотов")
                        Button { lots = String(min(1_000_000, quantity + 1)) } label: { Image(systemName: "plus.circle.fill").font(.title2) }
                            .accessibilityLabel("Увеличить количество лотов")
                        Text("\(max(0, quantity) * f.lot_size) шт. · 1 лот = \(f.lot_size) шт.").font(F.xs).foregroundStyle(T.muted)
                        Spacer()
                        if sell, let available = f.available_lots {
                            Button("Все: \(available)") { lots = String(available) }.font(F.sm)
                        }
                    }.foregroundStyle(T.blue)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Field2(label: sell ? "Минимальная цена, % номинала" : "Максимальная цена, % номинала", text: Binding(get: { price }, set: { price = $0; priceEdited = true }), keyboard: .decimalPad)
                        .focused($editingPrice)
                    Text(f.note).font(F.xs).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                    Button("Обновить цену из стакана") { priceEdited = false; refresh += 1 }.font(F.sm).foregroundStyle(T.blue)
                    if let step = f.price_step { Text("Шаг цены: \(step) п.").font(F.xs).foregroundStyle(T.muted) }
                }
                if let amount = approximate {
                    Card(spacing: 8) {
                        HStack { Text("Ориентировочно").foregroundStyle(T.muted); Spacer(); Text(String(format: "%.2f ₽", amount)).font(F.bodyB) }
                        Text("С НКД, без комиссии. Точный расчёт — на следующем шаге.").font(F.xs).foregroundStyle(T.muted)
                    }
                }
                Text("Реквизиты бумаги подставлены автоматически. Заявка действует до конца дня. До подтверждения ничего не отправляется.")
                    .font(F.xs).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            if let error { Text(error).font(F.sm).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true) }
            if sell, let available = form?.available_lots, quantity > available {
                Text("Доступно к продаже: \(available) лот.").font(F.sm).foregroundStyle(T.red)
            }
            PrimaryButton(busy ? "Рассчитываем…" : "Проверить заявку", disabled: !valid) { submit() }
            if let order = s.beOrder, ["pending", "failed", "submitting"].contains(order.status) {
                SecondaryButton("Открыть подготовленную заявку") { reviewID = order.request_id; review = true }
            }
        }
        .sheet(isPresented: $picker) {
            OrderInstrumentPicker { instrument in selected = instrument; priceEdited = false; lots = "1"; picker = false }
        }
        .sheet(isPresented: $review) { OrderReviewSheet(requestID: reviewID ?? "") }
        .task(id: context) { await loadForm() }
        .onChange(of: direction) { _ in priceEdited = false; lots = "1" }
        .onChange(of: s.beSelected) { _ in selected = nil; review = false; priceEdited = false }
        .onChange(of: s.tradingGeneration) { _ in selected = nil; review = false; priceEdited = false }
        .onAppear {
            if selected == nil, let order = s.beOrder, order.account_id == s.beSelected {
                selected = BOrderInstrument(id: order.instrument_id, name: order.instrument_name, isin: "")
            }
        }
    }
    @MainActor private func loadForm() async {
        form = nil; error = nil; loading = false
        guard let selected, s.beSelected != nil else { return }
        loading = true
        do {
            let value = try await s.call { try await $0.orderForm(selected.id, direction: direction) }
            guard !Task.isCancelled, value.account_id == s.beSelected else { return }
            form = value
            if !priceEdited { price = value.suggested_price ?? "" }
            loading = false
        } catch {
            guard !Task.isCancelled else { return }
            self.error = error.localizedDescription; loading = false
        }
    }
    private func submit() {
        guard valid, let f = form else { return }
        editingPrice = false; busy = true; error = nil
        let body: [String: Any] = ["instrument_id": f.instrument.id, "instrument_name": f.instrument.name,
            "quantity": quantity, "direction": direction, "order_type": "ORDER_TYPE_LIMIT",
            "price": price.replacingOccurrences(of: ",", with: "."), "price_type": "PRICE_TYPE_POINT",
            "time_in_force": "TIME_IN_FORCE_DAY", "rationale": "Лимитная заявка. Цена и количество проверены перед подтверждением."]
        Task {
            error = await s.beManualOrder(body); busy = false
            if error == nil, let order = s.beOrder { reviewID = order.request_id; review = true }
        }
    }
}

private struct OrderInstrumentPicker: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var query = "ОФЗ"
    @State private var rows: [BOrderInstrument] = []
    @State private var loading = false
    @State private var error: String?
    let select: (BOrderInstrument) -> Void
    var body: some View {
        NavigationStack {
            List {
                if loading { ProgressView("Ищем облигации…").tint(T.yellow) }
                if let error { Text(error).foregroundStyle(T.red) }
                if !loading, error == nil, rows.isEmpty { Text("Введите название или ISIN облигации").foregroundStyle(T.muted) }
                ForEach(rows) { row in
                    Button { select(row) } label: {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(row.name).foregroundStyle(.white)
                            if !row.isin.isEmpty { Text(row.isin).font(F.xs).foregroundStyle(T.muted) }
                        }.padding(.vertical, 6)
                    }
                }
            }
            .navigationTitle("Выберите облигацию").navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, prompt: "Название или ISIN")
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Закрыть") { dismiss() } } }
            .task(id: "\(s.tradingGeneration)|\(query)") {
                rows = []; error = nil; loading = false
                guard query.trimmingCharacters(in: .whitespacesAndNewlines).count >= 2 else { return }
                loading = true
                do {
                    try await Task.sleep(for: .milliseconds(350))
                    let result = try await s.call { try await $0.orderInstruments(query) }
                    guard !Task.isCancelled else { return }
                    rows = result; loading = false
                    if rows.isEmpty { error = "Облигаций с таким названием не найдено" }
                } catch {
                    guard !Task.isCancelled else { return }
                    self.error = error.localizedDescription; loading = false
                }
            }
        }.preferredColorScheme(.dark)
    }
}

struct OrderReviewSheet: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    let requestID: String
    var body: some View {
        NavigationStack {
            ScrollView {
                if let order = s.beOrder, order.request_id == requestID {
                    OrderCard(o: order).padding(16)
                } else {
                    Text("Заявка изменилась. Закройте окно и проверьте новый расчёт.").foregroundStyle(T.muted).padding(24)
                }
            }.background(Color.black)
                .navigationTitle("Проверьте заявку").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Закрыть") { dismiss() } } }
        }
        .presentationDetents([.large]).presentationDragIndicator(.visible).preferredColorScheme(.dark)
        .interactiveDismissDisabled(s.beOrderBusy)
    }
}

@MainActor
final class ActiveOrdersModel: ObservableObject {
    @Published private(set) var rows: [BActiveOrder] = []
    @Published private(set) var loading = false
    @Published private(set) var loaded = false
    @Published private(set) var cancellingID: String?
    @Published private(set) var error: String?
    /// Сообщение об успехе над списком: «Отменили заявку …». Гаснет само.
    @Published var notice: String?
    private var currentContext = ""
    static func context(_ store: AppStore) -> String {
        "\(store.sessionGeneration)|\(store.tradingGeneration)|\(store.beSelected ?? "")"
    }
    func load(_ store: AppStore) async {
        let context = Self.context(store)
        if currentContext != context {
            currentContext = context; rows = []; loaded = false; loading = false; cancellingID = nil; error = nil
        }
        guard !loading, store.beSelected != nil else { return }
        loading = true; error = nil
        defer { if currentContext == context { loading = false } }
        do {
            let result = try await store.call { try await $0.activeOrders() }
            guard Self.context(store) == context, currentContext == context, !Task.isCancelled else { return }
            rows = result.filter(\.isActive); loaded = true
        } catch {
            guard Self.context(store) == context, currentContext == context, !Task.isCancelled else { return }
            self.error = "Не удалось загрузить заявки: \(error.localizedDescription)"
        }
    }
    /// Изменение заявки: биржа отменяет её и выставляет новую. Запрос уходит один раз и после сбоя не повторяется:
    /// при ошибке клиент сначала видит обновлённый список.
    func replace(_ order: BActiveOrder, lots: Int, price: String, priceType: String, expectedContext: String, store: AppStore) async {
        guard expectedContext == Self.context(store), currentContext == expectedContext,
              cancellingID == nil, !loading, rows.contains(order), order.isActive else { return }
        cancellingID = order.id; error = nil
        defer { if currentContext == expectedContext { cancellingID = nil } }
        var failure: String?
        do {
            _ = try await store.call { try await $0.replaceOrder(order.id, quantity: lots, price: price, priceType: priceType) }
        } catch {
            failure = "Не удалось изменить заявку: \(error.localizedDescription). Проверьте список заявок перед повторной попыткой."
        }
        guard Self.context(store) == expectedContext, currentContext == expectedContext else { return }
        store.invalidatePortfolioReads()
        if failure == nil { notice = "Изменили заявку \(order.instrument)" }
        cancellingID = nil
        await load(store)
        if let failure { self.error = failure }
    }
    func cancel(_ order: BActiveOrder, expectedContext: String, store: AppStore) async {
        guard expectedContext == Self.context(store), currentContext == expectedContext,
              cancellingID == nil, !loading, rows.contains(order), order.isActive else { return }
        cancellingID = order.id; error = nil
        defer { if currentContext == expectedContext { cancellingID = nil } }
        do {
            // Отложенная заявка отменяется своим запросом: на бирже её ещё нет.
            _ = try await store.call { try await OrderInfo.isStop(order) ? $0.cancelStopOrder(order.id) : $0.cancelActive(order.id) }
            guard Self.context(store) == expectedContext, currentContext == expectedContext else { return }
            store.invalidatePortfolioReads()
            notice = OrderInfo.cancelled(order)
            await load(store)
            await store.beReloadOrder()
        } catch {
            guard Self.context(store) == expectedContext, currentContext == expectedContext else { return }
            self.error = "Не удалось отменить заявку: \(error.localizedDescription). Обновите список перед повторной отменой."
        }
    }
}

/// Значок операции без бумаги: рубли — для пополнения и вывода, жёлтый круг — для комиссии и налога.
struct OperationIcon: View {
    let kind: String
    var size: CGFloat = 40
    var body: some View {
        switch kind {
        case "money_in", "money_out":
            VStack(spacing: 0) { Color(hex: 0xF0F0F0); Color(hex: 0x0052B4); Color(hex: 0xD80026) }
                .frame(width: size, height: size).clipShape(Circle())
        default:
            Group {
                // Процент — тот же знак, что в «Налогах», а не системный.
                if kind == "tax" { PercentGlyph().fill(T.ytext).frame(width: size * 0.42, height: size * 0.42) }
                else { Image(systemName: "rublesign").font(.system(size: size * 0.42, weight: .bold)).foregroundStyle(T.ytext) }
            }
            .frame(width: size, height: size).background(Circle().fill(T.yellow))
        }
    }
}

// Значок и заголовок строки истории — свободные функции, а не члены экрана: их вызывают и тесты,
// а члены View в Swift 6 привязаны к главному потоку.

private let dealMoneyTitles = ["money_in": "Пополнение счёта", "money_out": "Вывод средств"]

/// Значок строки. Сервер старой версии его не присылает: тогда строку узнаём по виду операции.
func dealIcon(_ d: BDeal) -> String? {
    if let icon = d.icon { return icon }
    let kind = (d.kind ?? "").lowercased()
    if kind.contains("комисс") { return "fee" }
    if kind.contains("налог") { return "tax" }
    guard (d.name ?? "").isEmpty else { return nil }
    if kind.contains("вывод") { return "money_out" }
    return kind.contains("пополн") || (d.amount ?? 0) >= 0 ? "money_in" : "money_out"
}

/// Заголовок строки без бумаги: «Пополнение счёта», «Комиссия за операцию».
func dealTitle(_ d: BDeal, icon: String) -> String {
    if let t = dealMoneyTitles[icon] { return t }
    let kind = d.kind ?? "Операция"
    if kind.lowercased().hasPrefix("удержание комиссии") { return "Комиссия" + kind.dropFirst("Удержание комиссии".count) }
    return kind
}
