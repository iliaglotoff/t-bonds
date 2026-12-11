import SwiftUI
import UIKit

extension BAgentEvent {
    /// Drafts saved by older servers still include the individual actions.
    var rebalanceHighlights: [String] {
        guard status == "new", title != "План продажи облигаций" else { return [] }
        var lines: [String] = []
        let parts = actions ?? []
        let sell = total_sell_rub ?? parts.filter { $0.side == "sell" }.compactMap(\.amount_rub).reduce(0, +)
        let buy = total_buy_rub ?? parts.filter { $0.side == "buy" }.compactMap(\.amount_rub).reduce(0, +)
        if sell > 0 { lines.append("Продать на \(rub2(sell))") }
        if buy > 0 { lines.append("Купить на \(rub2(buy))" + (sell == 0 ? " из свободных денег" : "")) }
        for fact in facts ?? [] { lines.append("\(fact.label) — \(fact.value)") }
        return lines
    }
}

struct ChatRebalanceCard: View {
    @EnvironmentObject var s: AppStore
    let plan: BRebalancePlan
    @State private var confirm = false
    private var event: BAgentEvent { s.beFeed.first { $0.id == plan.event.id } ?? plan.event }
    private var saleOnly: Bool { plan.event.title == "План продажи облигаций" }
    private var currentAccount: Bool { plan.account_id == s.beSelected }
    private var blocked: Bool { !currentAccount || s.beFeedBusy != nil || s.beOrderBusy || s.beBasketBusy != nil || s.beBusy }

    var body: some View {
        let e = event
        Card(spacing: 14) {
            Text(e.status == "new" ? (saleOnly ? "План продажи" : "План ребалансировки") : (saleOnly ? "Сводка продажи" : "Сводка ребалансировки")).font(F.h3)
            let highlights = e.rebalanceHighlights
            if !highlights.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(highlights.enumerated()), id: \.offset) { _, line in
                        HStack(alignment: .firstTextBaseline, spacing: 7) {
                            Text("•").foregroundStyle(T.muted).accessibilityHidden(true)
                            Text(line).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .font(F.sm)
                if let text = e.text, !text.isEmpty {
                    DisclosureGroup("Подробнее о расчёте") {
                        Text(text).font(F.sm).foregroundStyle(T.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.top, 6)
                    }.font(F.sm).tint(T.blue)
                }
            } else if let text = e.text {
                Text(text).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            // После отправки заявку с пояснением (не прошла) под «Показать все» не прячем.
            // У неотправленного плана пояснение — лимит цены каждой строки: его не показываем, и это не повод раскрывать список.
            let actions = e.actions ?? []
            let attention = e.status != "new" && actions.contains { $0.status != "submitted" && !($0.message ?? "").isEmpty }
            FoldedRows(actions, limit: attention ? actions.count : 3) { _, action in
                VStack(alignment: .leading, spacing: 6) {
                    BondLine(name: action.name ?? "Облигация", logo: action.logo, logoColor: action.logo_color,
                             // Статус в подписи: справа длинный текст сжимал название до «ОФЗ 262…».
                             sub: "\(action.side == "sell" ? "Продать" : "Купить") · \(Int(action.quantity ?? 0)) шт"
                                + (action.status == "submitted" ? " · отправлена" : ""),
                             top: rub(action.amount_rub ?? 0),
                             bottom: "")
                    if e.status != "new", action.status != "submitted", let message = action.message, !message.isEmpty {
                        Text(message).font(F.sm).foregroundStyle(T.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            if e.status == "new" {
                if saleOnly { Text("К продаже на \(rub2(e.total_sell_rub ?? 0))").font(F.sm) }
                if !currentAccount { Text("Для подтверждения выберите исходный счёт").font(F.sm).foregroundStyle(T.orange) }
                PrimaryButton(s.beFeedBusy == e.id ? "Отправляем…" : (saleOnly ? "Подтвердить продажу" : "Подтвердить ребалансировку"),
                              disabled: blocked) { confirm = true }
                SecondaryButton("Отменить план") { s.beDismissEvent(e.id) }.disabled(blocked)
            } else {
                TagView(text: e.status == "confirmed" ? "Заявки отправлены" : e.status == "dismissed" ? "План отменён" : "Проверьте результат заявок",
                        style: e.status == "confirmed" ? .green : .neutral, small: true)
                if ["partial", "failed"].contains(e.status ?? "") {
                    SecondaryButton("Закрыть план") { s.beDismissEvent(e.id) }.disabled(blocked)
                }
            }
        }
        .sheet(isPresented: $confirm) {
            let rows = ChatRebalanceCard.confirmRows(e, account: s.beAccounts.first { $0.id == plan.account_id }?.name ?? "T-Bonds")
            ConfirmSheet(title: saleOnly ? "Подтвердите продажу" : "Подтвердите ребалансировку", rows: rows) {
                confirm = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.beConfirmEvent(e.id) }
            }
            .confirmationSheet(rows: rows.count, extraLines: ConfirmSheet.extraLines(rows))
            .presentationBackground(T.card)
        }
    }

    /// Строки листа подтверждения. Состав плана уже показан в карточке, поэтому лист его не повторяет:
    /// это второй шаг перед отправкой — сколько заявок, на какие суммы и с какого счёта.
    /// Суммы обязательны: без них клиент подтверждал продажу, не видя итога (ручной тест 3 декабря 2026).
    static func confirmRows(_ e: BAgentEvent, account: String) -> [(String, String)] {
        var rows = [("Заявок", "\((e.actions ?? []).count)")]
        if (e.total_sell_rub ?? 0) > 0 { rows.append(("Сумма продажи", rub(e.total_sell_rub ?? 0))) }
        if (e.total_buy_rub ?? 0) > 0 { rows.append(("Сумма покупки", rub(e.total_buy_rub ?? 0))) }
        rows.append(("Счёт", account))
        return rows
    }
}

// Карточки в чате агента: таблица с выгрузкой, заявка и корзина на подтверждение, очередь.

// MARK: - Строка облигации

/// Буквенная оценка из рейтинга: «АКРА (АО) · AA(RU)», «ruAA-», «A.ru» → «AA», «AA-», «A». Без оценки — nil.
func ratingGrade(_ rating: String?) -> String? {
    guard let rating, let re = try? NSRegularExpression(pattern: "(?<![A-Za-z])(?:ru)?(AAA|AA|A|BBB|BB|B|CCC|CC|C)([+-]?)(?![A-Za-z])"),
          let m = re.firstMatch(in: rating, range: NSRange(rating.startIndex..., in: rating)),
          let g = Range(m.range(at: 1), in: rating), let sign = Range(m.range(at: 2), in: rating) else { return nil }
    return String(rating[g]) + String(rating[sign])
}

extension AppStore {
    /// Логотип для бумаги, у которой сервер его не прислал (карточки из старой истории):
    /// ищем ту же бумагу в портфеле счёта по тикеру или названию.
    func portfolioBrand(name: String?, instrumentId: String? = nil) -> BBrand? {
        guard let positions = beOverview?.positions else { return nil }
        let ticker = instrumentId?.split(separator: "_").first.map(String.init)
        let wanted = name.map(brandKey)
        guard let p = positions.first(where: { ($0.ticker != nil && $0.ticker == ticker) || ($0.name != nil && $0.name.map(brandKey) == wanted) }),
              p.logo != nil else { return nil }
        return BBrand(logo: p.logo, color: p.logo_color)
    }
}

/// Название выпуска для сравнения: «001P-06» латиницей и «001Р-06» кириллицей — одна бумага.
func brandKey(_ name: String) -> String {
    let twins: [Character: Character] = ["A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М", "O": "О", "P": "Р", "T": "Т", "X": "Х"]
    return String(name.uppercased().filter { !$0.isWhitespace }.map { twins[$0] ?? $0 })
}

/// Значок статуса заявки на логотипе бумаги.
enum BondBadge { case sent, failed }

/// Строка облигации в карточках чата — тот же вид, что в «Моих облигациях»:
/// логотип, название и подпись слева, два значения справа.
struct BondLine: View {
    let name: String
    var logo: String? = nil
    var logoColor: String? = nil
    var sub = ""
    var top = ""
    var topColor: Color = .white
    var bottom = ""
    var bottomColor: Color = T.muted
    var badge: BondBadge? = nil

    var body: some View {
        HStack(spacing: 12) {
            Group {
                // Бумага демо-рынка — со своим знаком эмитента; бумага T-Invest — с логотипом бренда.
                if logo == nil, let demo = UNIVERSE.first(where: { $0.name == name }) { BondAva(b: demo, size: 40) }
                else { BondLogo(logo: logo, color: logoColor, name: name, size: 40) }
            }
            .overlay(alignment: .bottomTrailing) { badgeView }
            VStack(alignment: .leading, spacing: 3) {
                Text(name).font(.app(16, .semibold)).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                if !sub.isEmpty { Text(sub).font(.app(13)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.8) }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 3) {
                if !top.isEmpty { Text(top).font(.app(16, .semibold)).foregroundStyle(topColor).lineLimit(1) }
                if !bottom.isEmpty { Text(bottom).font(.app(13)).foregroundStyle(bottomColor).lineLimit(1) }
            }
            .layoutPriority(1)
        }
        .foregroundStyle(.white)
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder private var badgeView: some View {
        if let badge {
            Image(systemName: badge == .sent ? "checkmark" : "xmark")
                .font(.system(size: 8, weight: .heavy)).foregroundStyle(.white)
                .frame(width: 16, height: 16)
                .background(badge == .sent ? T.green : T.red).clipShape(Circle())
                .overlay(Circle().stroke(T.card, lineWidth: 2))
                .offset(x: 3, y: 3)
                .accessibilityLabel(badge == .sent ? "заявка отправлена" : "заявка не отправлена")
        }
    }
}

// MARK: - Таблица

/// Таблица агента. Таблицу облигаций показываем списком бумаг, остальные — сеткой с прокруткой.
struct TableCard: View {
    @EnvironmentObject var s: AppStore
    let t: BTable
    /// Длинная таблица свёрнута до трёх строк; выгрузка — у полного списка.
    @State private var showAll = false
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(t.title).font(.app(18, .semibold)).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Text("\(t.rows.count)").font(.app(17)).foregroundStyle(T.muted)
            }
            if let layout = BondTableLayout(t.columns) { bonds(layout) } else { grid }
            // Пояснение сервера (`notes`) не показываем: карточка — только таблица и выгрузка в CSV.
            if t.csv != nil, showAll || !FoldedRows<Int, EmptyView>.folds(t.rows.count) { TableExport(t: t) }
        }
        .padding(18).frame(maxWidth: .infinity, alignment: .leading)
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }

    private func bonds(_ l: BondTableLayout) -> some View {
        // Состав счёта — теми же строками, что список активов на главной; им нужен тот же воздух между строк.
        FoldedRows(Array(t.rows.prefix(30)), spacing: l.gain == nil ? 14 : 26, expanded: $showAll) { i, row in
            VStack(alignment: .leading, spacing: 14) {
                if let g = l.group, row.indices.contains(g), i == 0 || t.rows[i - 1][g] != row[g] {
                    Text(row[g].description).font(.app(13, .semibold)).foregroundStyle(T.muted).padding(.top, i == 0 ? 0 : 4)
                }
                let v = l.values(row)
                let brand = t.brands.flatMap { $0.indices.contains(i) ? $0[i] : nil } ?? s.portfolioBrand(name: v.name)
                let line = Group {
                    if l.gain != nil {
                        AssetLine(title: v.name, sub: v.sub, value: v.top, gain: v.bottom, gainColor: v.bottomColor) {
                            BondLogo(logo: brand?.logo, color: brand?.color, name: v.name, size: 40)
                        }
                    } else {
                        BondLine(name: v.name, logo: brand?.logo, logoColor: brand?.color, sub: v.sub,
                                 top: v.top, topColor: v.topColor, bottom: v.bottom, bottomColor: v.bottomColor)
                    }
                }
                // Подборка (без количества и сумм): строку можно нажать и купить одну бумагу.
                if s.beOnline, l.qty == nil, l.amount == nil, l.value == nil {
                    Menu {
                        if let id = instrumentId(i) { Button { s.openAsset(id) } label: { Label("Карточка облигации", systemImage: "doc.text") } }
                        Button { s.chatSend("Купи 1 штуку \(v.name)") } label: { Label("Купить 1 шт.", systemImage: "cart") }
                        Button { s.chatSend("Купи 10 штук \(v.name)") } label: { Label("Купить 10 шт.", systemImage: "cart.badge.plus") }
                        Button { s.chatDraft = "Купи \(v.name) на " } label: { Label("Купить на сумму…", systemImage: "rublesign.circle") }
                    } label: {
                        // Стрелка стоит в поле карточки и не отнимает ширину у названия.
                        line
                            .overlay(alignment: .trailing) {
                                Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold))
                                    .foregroundStyle(Color(hex: 0x636366)).offset(x: 13)
                            }
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityHint("Открывает варианты покупки")
                } else if let id = instrumentId(i) {
                    Button { s.openAsset(id) } label: { line.contentShape(Rectangle()) }.buttonStyle(PressStyle())
                } else {
                    line
                }
            }
        }
    }

    private func instrumentId(_ row: Int) -> String? {
        guard let ids = t.instrument_ids, ids.indices.contains(row) else { return nil }
        return ids[row]
    }

    private var grid: some View {
      VStack(alignment: .leading, spacing: 14) {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 10) {
                GridRow { ForEach(t.columns, id: \.self) { Text($0).font(F.xs).foregroundStyle(T.muted) } }
                ForEach(Array(t.rows.prefix(showAll ? 30 : 3).enumerated()), id: \.offset) { _, row in
                    Divider2().gridCellUnsizedAxes(.horizontal)
                    GridRow {
                        ForEach(Array(row.enumerated()), id: \.offset) { _, c in
                            Group {
                                if let l = c.link { Link(l.text, destination: l.url).foregroundStyle(T.blue) }
                                else { Text(c.description) }
                            }
                            .font(F.sm).lineLimit(2).frame(maxWidth: 200, alignment: .leading)
                        }
                    }
                }
            }
        }
        if FoldedRows<Int, EmptyView>.folds(t.rows.count) {
            ShowAllButton(expanded: showAll) { withAnimation(.easeInOut(duration: 0.25)) { showAll.toggle() } }
        }
      }
    }
}

/// Какие столбцы таблицы облигаций что значат. Таблица подходит, если в ней есть «Выпуск» и хотя бы доходность, цена или погашение.
struct BondTableLayout {
    let name: Int
    var yield: Int?, price: Int?, maturity: Int?, rating: Int?, coupon: Int?, qty: Int?, amount: Int?, group: Int?
    /// Расчёт по счёту: стоимость позиции, купоны за год после налога, ближайшая оферта.
    var value: Int?, income: Int?, offer: Int?
    /// Состав счёта: цена одной бумаги без НКД и доход позиции — как в списке активов на главной.
    var unit: Int?, gain: Int?, gainPct: Int?
    /// Календарь купонов: дата выплаты под названием, сумма по позиции справа.
    var payout: Int?

    init?(_ columns: [String]) {
        let cols = columns.map { $0.lowercased() }
        func idx(_ prefixes: String...) -> Int? { cols.firstIndex { c in prefixes.contains { c.hasPrefix($0) } } }
        guard let n = idx("выпуск", "облигация", "бумага") else { return nil }
        name = n
        yield = idx("доходность"); price = idx("цена"); maturity = idx("погашение"); rating = idx("рейтинг")
        qty = idx("штук", "количество"); amount = idx("сумма"); group = idx("список")
        value = idx("стоимость"); income = idx("после налога"); offer = idx("ближайшая оферта")
        coupon = cols.firstIndex { $0 == "купон" }
        unit = idx("цена за штуку"); gain = idx("доход, ₽"); gainPct = idx("доход, %")
        payout = idx("дата выплаты")
        if yield == nil && price == nil && maturity == nil && value == nil && payout == nil { return nil }
    }

    struct Values {
        var name = "", sub = "", top = "", bottom = ""
        var topColor: Color = .white, bottomColor: Color = T.muted
    }

    func values(_ row: [JSONCell]) -> Values {
        func cell(_ i: Int?) -> JSONCell? { i.flatMap { row.indices.contains($0) ? row[$0] : nil } }
        func rubles(_ text: String) -> String {
            text.contains("₽") ? text : text + "\u{00A0}₽"
        }
        var v = Values()
        v.name = cell(name)?.description ?? "Облигация"
        if let day = cell(payout)?.description, !day.isEmpty {
            // «09.12.2026 · 2 шт» и сумма купона по позиции; у необъявленного купона суммы нет.
            let pieces = cell(qty)?.number.map { "\(Int($0.rounded())) шт" }
            v.sub = [day, pieces].compactMap { $0 }.joined(separator: " · ")
            if let a = cell(amount)?.number { v.top = rubT(a) } else { v.top = "—"; v.topColor = T.muted }
            return v
        }
        var sub: [String] = []
        if let q = cell(qty)?.number { sub.append("\(Int(q.rounded())) шт") }
        if let g = ratingGrade(cell(rating)?.description) { sub.append(g) }
        if let raw = cell(maturity)?.description, raw != "—", !raw.isEmpty { sub.append("до " + (shortDate(raw) ?? raw)) }
        if cell(coupon)?.description.lowercased().hasPrefix("плава") == true { sub.append("флоатер") }
        v.sub = sub.joined(separator: " · ")
        if let raw = cell(offer)?.description, raw.count == 10 {
            // Оферта важнее количества и должна помещаться целиком: «оферта 30.12.26».
            v.sub = "оферта " + raw.prefix(6) + raw.suffix(2)
        }
        if let total = cell(value)?.description, !total.isEmpty {
            // Расчёт по счёту: стоимость позиции и купоны за год после налога.
            v.top = rubles(total)
            if let c = cell(income)?.description, c != "0", !c.isEmpty { v.bottom = "купоны " + rubles(c) }
            if gain != nil {
                // «1 шт · 1 001,7 ₽» и «−0,2 ₽ · 0,02%» — те же подписи, что у строки актива на главной.
                let pieces = cell(qty)?.number.map { "\(Int($0.rounded())) шт" }
                v.sub = [pieces, cell(unit)?.number.map(rubT)].compactMap { $0 }.joined(separator: " · ")
                if let g = cell(gain)?.number {
                    v.bottom = gainBadge(g, cell(gainPct)?.number ?? 0)
                    v.bottomColor = abs(g) < 0.005 ? T.muted : gainColor(g)
                }
            }
            return v
        }
        let y = cell(yield)?.number.map { pct($0) }
        if let a = cell(amount)?.number {
            v.top = rub(a)
            if let y { v.bottom = y }
        } else {
            v.top = y ?? "—"
            v.topColor = y == nil ? T.muted : .white
            if let p = cell(price)?.number { v.bottom = "цена \(pct(p))" }
        }
        return v
    }
}

// MARK: - Заявка

struct OrderCard: View {
    @EnvironmentObject var s: AppStore
    let o: BOrder
    @State private var reviewedOrder: BOrder?
    var body: some View {
        Card(padding: 18, spacing: 14) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(o.directionText).font(.app(15)).foregroundStyle(T.muted)
                    Spacer(minLength: 8)
                    if o.status == "failed" { TagView(text: "Не отправлена", style: .red, small: true) }
                    else if o.status == "submitting" { TagView(text: "Отправляется", style: .yellow, small: true) }
                    else if o.withdrawn { TagView(text: "Снята", small: true) }
                    else if o.status == "submitted" { TagView(text: "Отправлена", style: .green, small: true) }
                    else if o.status == "cancelled" { TagView(text: "Отменена", small: true) }
                }
                Button { s.openAsset(o.instrument_id) } label: {
                    HStack(spacing: 6) {
                        Text(o.instrument_name).font(.app(22, .bold)).fixedSize(horizontal: false, vertical: true).multilineTextAlignment(.leading)
                        Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted)
                    }
                }
                .buttonStyle(.plain).foregroundStyle(.white)
                Text("\(o.quantity) \(plural(o.quantity, ["лот", "лота", "лотов"])) · \(o.modeText.lowercased()) · \(o.priceText)").font(.app(14)).foregroundStyle(T.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !o.rationale.isEmpty {
                Text(o.rationale).font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            if o.status == "cancelled" {
                Text("Заявка отменена и не отправлялась.").font(F.sm).foregroundStyle(T.muted)
            } else if o.withdrawn {
                Text("Заявка отправлена, затем снята в «Активных заявках». Исполненная до снятия часть видна в «Портфель → Операции».")
                    .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            } else if o.status == "submitted" {
                Text("Исполнение можно проверить в разделе «Портфель → Операции».").font(F.sm).foregroundStyle(T.muted)
            } else if o.status == "submitting" {
                Note(text: "Заявка подтверждена и отправляется.", icon: "hourglass", color: T.orange)
            } else {
                if o.status == "failed" {
                    Note(text: "Заявка не отправлена", icon: "xmark.octagon.fill", color: T.red)
                }
                if s.beEstimateFor == o.request_id, let e = s.beEstimate {
                    if let total = estimatedTotalRub(e) {
                        Text("\(o.order_type == "ORDER_TYPE_LIMIT" ? "Сумма" : "Ориентир суммы") по расчёту T‑Invest: \(rub2(total))")
                            .font(.app(15, .semibold)).fixedSize(horizontal: false, vertical: true)
                    }
                    DisclosureGroup { JSONText(v: e) } label: { Text("Расчёт T-Invest").font(F.sm).foregroundStyle(T.blue) }
                        .tint(T.blue)
                } else if s.beEstimateFor == o.request_id, let err = s.beEstimateError {
                    Text(err).font(F.sm).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true)
                    if s.beEstimateNeedsRebuild {
                        SecondaryButton("Пересоздать заявку", color: T.blue) { s.beRebuildOrder(o) }
                            .disabled(s.beBusy || s.beOrderBusy || s.beOrder?.request_id != o.request_id)
                    } else {
                        SecondaryButton("Проверить ещё раз") { s.beEstimateFor = nil; s.beEstimateOrder() }
                    }
                } else {
                    HStack(spacing: 8) { ProgressView().tint(.white); Text("Проверяю цену и доступные лоты…").font(F.sm).foregroundStyle(T.muted) }
                }
                let ready = s.beEstimateFor == o.request_id && s.beEstimate != nil
                PrimaryButton(s.beOrderBusy ? "Отправляем…" : "Подтвердить \(o.isSell ? "продажу" : "покупку")", disabled: s.beOrderBusy || !ready) { reviewedOrder = o }
                SecondaryButton("Отменить") { s.beCancelOrder(o.request_id) }
                    .disabled(s.beOrderBusy)
            }
        }
        .onAppear { s.beEstimateOrder() }
        .onChange(of: o.request_id) { s.beEstimateOrder() }
        .sheet(item: $reviewedOrder) { order in
            let rows = OrderCard.reviewRows(order, total: s.beEstimateFor == order.request_id ? estimatedTotalRub(s.beEstimate) : nil)
            ConfirmSheet(title: order.isSell ? "Подтвердите продажу" : "Подтвердите покупку", rows: rows) {
                reviewedOrder = nil
                s.beConfirmOrder(order.request_id)
            }
            .confirmationSheet(rows: rows.count).presentationBackground(T.card)
        }
    }

    /// Строки листа подтверждения: сумма — из расчёта T‑Invest; у рыночной заявки это ориентир по стакану.
    static func reviewRows(_ order: BOrder, total: Double?) -> [(String, String)] {
        var rows = [("Бумага", order.instrument_name), ("Лотов", "\(order.quantity)"), ("Цена", order.priceText)]
        if let total {
            rows.append((order.order_type == "ORDER_TYPE_LIMIT" ? "Сумма" : "Сумма, ориентир", rub2(total)))
        }
        return rows
    }
}

// MARK: - Корзина

/// Корзина облигаций: несколько покупок, которые пользователь подтверждает одним нажатием.
/// Вид — как у карточки счёта: сумма крупно, ниже бумаги с логотипами.
/// После отправки та же карточка показывает статус каждой заявки значком на логотипе.
struct BasketCard: View {
    @EnvironmentObject var s: AppStore
    let b: BBasket

    private var status: String { b.status ?? "pending" }
    private var busy: Bool { s.beBasketBusy == b.request_id }

    var body: some View {
        Card(padding: 18, spacing: 16) {
            header
            // Заявку, которая не прошла, под «Показать все» не прячем: её причина должна быть видна сразу.
            let legs = b.legs ?? []
            FoldedRows(legs, limit: legs.contains { $0.status == "failed" } ? legs.count : 3) { _, l in leg(l) }
            footer
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(b.title ?? "Корзина облигаций").font(.app(15)).foregroundStyle(T.muted).lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                if let tag { TagView(text: tag.0, style: tag.1, small: true) }
            }
            if let v = b.total_rub {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(rub2(v)).font(.app(26, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                    Spacer(minLength: 8)
                    // Список свёрнут до трёх строк, поэтому число бумаг в покупке стоит рядом с суммой.
                    let count = b.legs?.count ?? 0
                    if FoldedRows<Int, EmptyView>.folds(count) {
                        Text("\(count) \(plural(count, ["бумага", "бумаги", "бумаг"]))").font(.app(15)).foregroundStyle(T.muted).lineLimit(1)
                    }
                }
            }
            if let other = BasketCard.otherMode(b.environment, current: s.beTradingMode?.selected) {
                Text(other).font(F.sm).foregroundStyle(T.muted)
            }
            if b.order_type == "ORDER_TYPE_LIMIT" {
                Text("Лимитные заявки · цены указаны в % номинала")
                    .font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }

    /// Чат общий для песочницы и реального счёта: корзину из другого режима подписываем, чтобы её не приняли за текущий счёт.
    static func otherMode(_ environment: String?, current: String?) -> String? {
        guard let environment, let current, environment != current else { return nil }
        switch environment {
        case "sandbox": return "Песочница"
        case "production": return "Реальный счёт"
        default: return nil
        }
    }

    /// Кнопка повтора: сколько заявок не прошло. nil — повторять нечего.
    static func retryTitle(_ legs: [BBasket.Leg]) -> String? {
        let failed = legs.filter { $0.status == "failed" }.count
        guard failed > 0 else { return nil }
        return failed == 1 ? "Повторить заявку" : "Повторить \(failed) \(failed % 10 >= 2 && failed % 10 <= 4 && !(12...14).contains(failed % 100) ? "заявки" : "заявок")"
    }

    /// Пока корзина ждёт подтверждения, статус — сама жёлтая кнопка; метка нужна только для остальных состояний.
    private var tag: (String, TagStyle)? {
        switch status {
        case "submitting": return ("Отправляется", .yellow)
        case "submitted": return ("Отправлено", .green)
        case "partial": return ("Частично", .yellow)
        case "failed": return ("Не отправлено", .red)
        case "cancelled": return ("Отменена", .neutral)
        case "stale": return ("Устарела", .yellow)
        default: return nil
        }
    }

    @ViewBuilder private var footer: some View {
        switch status {
        case "pending":
            VStack(spacing: 10) {
                PrimaryButton(busy ? "Отправляем заявки…" : "Подтвердить покупку", disabled: s.beBasketBusy != nil) { s.beConfirmBasket(b.request_id) }
                SecondaryButton("Отменить") { s.beCancelBasket(b.request_id) }
                    .disabled(s.beBasketBusy != nil).opacity(s.beBasketBusy != nil ? 0.4 : 1)
            }
        case "stale":
            Text("Профиль изменился. Соберите новую корзину.").font(.app(14)).foregroundStyle(T.orange)
        case "submitting":
            HStack(spacing: 10) {
                ProgressView().tint(.white)
                Text("Отправляем заявки").font(.app(14)).foregroundStyle(T.muted)
            }
        case "partial", "failed":
            VStack(alignment: .leading, spacing: 10) {
                Text(status == "partial" ? "Часть заявок не прошла" : "Заявки не прошли").font(.app(14))
                    .foregroundStyle(status == "partial" ? T.orange : T.red)
                    .fixedSize(horizontal: false, vertical: true)
                if let title = BasketCard.retryTitle(b.legs ?? []),
                   BasketCard.otherMode(b.environment, current: s.beTradingMode?.selected) == nil {
                    // Сервер сначала сверяет каждую заявку со счётом и отправляет только те, которых у брокера нет.
                    PrimaryButton(busy ? "Отправляем заявки…" : title, disabled: s.beBasketBusy != nil) { s.beConfirmBasket(b.request_id) }
                }
            }
        default:
            EmptyView()
        }
    }

    private func leg(_ l: BBasket.Leg) -> some View {
        let name = l.name ?? l.isin ?? l.instrument_id ?? "Облигация"
        var sub: [String] = []
        if let q = l.quantity { sub.append("\(Int(q.rounded())) шт") }
        if let g = ratingGrade(l.rating) { sub.append(g) }
        if let d = shortDate(l.maturity) { sub.append("до \(d)") }
        let brand = l.logo != nil ? BBrand(logo: l.logo, color: l.logo_color) : s.portfolioBrand(name: name, instrumentId: l.instrument_id)
        return VStack(alignment: .leading, spacing: 6) {
            Button { s.openAsset(l.instrument_id) } label: {
                BondLine(name: name, logo: brand?.logo, logoColor: brand?.color, sub: sub.joined(separator: " · "),
                         top: l.amount_rub.map { rub($0) } ?? "",
                         bottom: l.yield_pct.map { pct($0) } ?? "",
                         badge: l.status == "submitted" ? .sent : l.status == "failed" ? .failed : nil)
                    .contentShape(Rectangle())
            }
            .buttonStyle(PressStyle())
            .opacity(status == "cancelled" ? 0.5 : 1)
            if b.order_type == "ORDER_TYPE_LIMIT", let price = l.price_pct {
                Text("Лимит покупки: \(pct(price)) номинала")
                    .font(F.sm).foregroundStyle(T.muted).padding(.leading, 52)
            }
            if l.status == "failed", let m = l.message, !m.isEmpty {
                Text(m).font(.app(13)).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true).padding(.leading, 52)
            }
        }
    }
}

// MARK: - Выгрузка таблицы

enum TempFiles {
    static func write(_ name: String, _ content: String) -> URL? {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(name)
        do { try content.write(to: url, atomically: true, encoding: .utf8); return url } catch { return nil }
    }
}

struct TableExport: View {
    let t: BTable
    var body: some View {
        // Одна кнопка выгрузки во всю ширину карточки.
        if let c = t.csv, let u = TempFiles.write(t.csv_name ?? "table.csv", c) {
            ShareLink(item: u) { exportLabel(title) }.frame(maxWidth: .infinity)
        }
    }
    var title = "Скачать CSV"
    var bg = T.card2
    private func exportLabel(_ t: String) -> some View {
        Label(t, systemImage: "square.and.arrow.up").font(.app(15)).foregroundStyle(T.blue)
            .frame(maxWidth: .infinity, minHeight: 44).background(bg).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

// MARK: - Очередь

struct QueueCard: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        ScrollView {
          VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(s.beQueue.enumerated()), id: \.offset) { i, q in
                HStack(spacing: 8) {
                    Image(systemName: "arrow.turn.down.right").font(.app(12)).foregroundStyle(T.muted)
                    Text(q).font(F.sm).lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
                    Spacer(minLength: 4)
                    if i > 0 {
                        Button { s.beQueueNext(i) } label: { Image(systemName: "arrow.up.to.line").foregroundStyle(T.blue) }
                            .accessibilityLabel("Следующим")
                    }
                    Button { s.beQueueRemove(i) } label: { Image(systemName: "xmark").font(.app(13, .semibold)).foregroundStyle(T.muted).frame(width: 28, height: 32) }
                        .accessibilityLabel("Отменить отправку")
                }
                .buttonStyle(.plain)
            }
          }.padding(.horizontal, 12).padding(.vertical, 4)
        }
        .frame(height: CGFloat(min(s.beQueue.count, 3)) * 40)
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

// MARK: - Центр заявок


/// Поручение, как его понял агент. Пока клиент не нажал «Сохранить», в профиле ничего не меняется.
struct InstructionCard: View {
    @EnvironmentObject var s: AppStore
    let card: BInstructionCard
    /// nil — ждёт решения; saving, saved, cancelled.
    let state: String?
    let onSave: () -> Void
    let onCancel: () -> Void

    var body: some View {
        Card(padding: 18, spacing: 14) {
            HStack(spacing: 12) {
                Image(systemName: DeclInstruction.icon(card.kind)).font(.system(size: 15, weight: .semibold)).foregroundStyle(.white)
                    .frame(width: 40, height: 40).background(Circle().fill(T.card2))
                VStack(alignment: .leading, spacing: 2) {
                    Text("Поручение").font(.app(17, .semibold))
                    Text(state == "saved" ? card.effect.replacingOccurrences(of: "Изменит ", with: "Изменило ") : card.effect)
                        .font(.app(13)).foregroundStyle(T.muted)
                }
                Spacer(minLength: 0)
            }
            VStack(spacing: 0) {
                KVRow(label: card.title, value: card.kind == "text" ? "" : card.value)
                if card.kind == "text" {
                    Text(card.text).font(F.body).frame(maxWidth: .infinity, alignment: .leading).fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 12)
                }
            }
            .padding(.horizontal, 14).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            switch state {
            case "saved":
                HStack {
                    TagView(text: "Сохранено", style: .green, small: true)
                    Spacer()
                    Button("Мой профиль") { s.openRulesEdit() }.font(.app(15)).foregroundStyle(T.blue)
                }
            case "cancelled":
                TagView(text: "Не сохранено", small: true)
            default:
                HStack(spacing: 10) {
                    SecondaryButton("Отмена", action: onCancel)
                    PrimaryButton(state == "saving" ? "Сохраняем…" : "Сохранить", disabled: state == "saving", action: onSave)
                }
            }
        }
    }
}
