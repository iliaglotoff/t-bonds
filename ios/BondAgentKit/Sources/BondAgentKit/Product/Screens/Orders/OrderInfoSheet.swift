import SwiftUI

// Шторка активной заявки — как в Т‑Инвестициях: что это за заявка и чего она ждёт, схема с ценами,
// бумага и кнопки «Изменить» и «Отменить». Размеры и цвета сняты со снимка Т‑Инвестиций.

/// Тексты и числа шторки — отдельно от экрана, чтобы их проверяли тесты.
enum OrderInfo {
    static func isStop(_ o: BActiveOrder) -> Bool { o.kind == "stop" }
    /// Тейк-профит ждёт выгодной цены: продажа — роста, покупка — снижения. Стоп-заявки — наоборот.
    static func isTakeProfit(_ o: BActiveOrder) -> Bool { o.mode.lowercased().hasPrefix("тейк") }
    static func isStopLimit(_ o: BActiveOrder) -> Bool { o.mode.lowercased().hasPrefix("стоп-лимит") }
    static func chip(_ o: BActiveOrder) -> String { isTakeProfit(o) ? "TP" : "SL" }
    /// Цена на схеме идёт вниз: стоп на продажу, тейк-профит и лимитная заявка на покупку.
    static func falling(_ o: BActiveOrder) -> Bool { isStop(o) && !isTakeProfit(o) ? sell(o) : !sell(o) }
    static func sell(_ o: BActiveOrder) -> Bool { o.direction == "ORDER_DIRECTION_SELL" }
    static func pieces(_ o: BActiveOrder) -> Int? { (o.quantity ?? Int(o.lots)).flatMap { $0 > 0 ? $0 : nil } }
    /// Сумма заявки без накопленного купона.
    static func amount(_ o: BActiveOrder) -> Double? { Double(o.price).flatMap { $0.isFinite && $0 > 0 ? $0 : nil } }
    /// Сумма в карточке — вместе с накопленным купоном, как в Т‑Инвестициях.
    static func total(_ o: BActiveOrder) -> Double? { amount(o).map { $0 + (o.accrued_rub ?? 0) } }
    static func unitPrice(_ o: BActiveOrder) -> Double? {
        guard let amount = amount(o), let pieces = pieces(o) else { return nil }
        return amount / Double(pieces)
    }
    static func stopPrice(_ o: BActiveOrder) -> Double? { o.stop_price.flatMap(Double.init).flatMap { $0 > 0 ? $0 : nil } }

    /// Раздел списка: «Отложенные», «Лимитные», «Рыночные».
    static func section(_ o: BActiveOrder) -> String {
        if isStop(o) { return "Отложенные" }
        let mode = o.mode.lowercased()
        if mode.hasPrefix("лимит") { return "Лимитные" }
        if mode.hasPrefix("рыноч") { return "Рыночные" }
        return "Заявки"
    }

    /// «Стоп-лимит. Ждем 8 000 ₽», «Лимитная заявка. Ждем 800 ₽».
    static func title(_ o: BActiveOrder) -> String {
        let waiting = isStop(o) ? stopPrice(o) : unitPrice(o)
        let name = isStop(o) ? o.mode : "\(o.mode) заявка"
        return waiting.map { "\(name). Ждем \(rubT($0))" } ?? name
    }

    /// Что произойдёт, когда цена дойдёт до нужной.
    static func text(_ o: BActiveOrder, account: String) -> String {
        let sell = sell(o)
        let volume = [pieces(o).map { "\($0) шт" }, unitPrice(o).map { "по \(rubT($0))" }].compactMap { $0 }.joined(separator: " ")
        if isStop(o) {
            let move = falling(o) ? "упадет" : "вырастет"
            if isStopLimit(o) {
                return "Если цена \(move), выставим лимитную заявку на \(sell ? "продажу" : "покупку") \(volume) на \(account)"
            }
            // Тейк-профит бывает и рыночным, и лимитным: вид дочерней заявки сервер не сообщает, поэтому его не называем.
            if isTakeProfit(o) {
                return "Если цена \(move), выставим заявку на \(sell ? "продажу" : "покупку") \(pieces(o).map { "\($0) шт" } ?? "бумаг") на \(account)"
            }
            return "Если цена \(move), \(sell ? "продадим" : "купим") \(pieces(o).map { "\($0) шт" } ?? "бумаги") по рыночной цене на \(account)"
        }
        return "\(sell ? "Продадим" : "Купим") \(volume) на \(account), когда на бирже появится такая цена"
    }

    /// «Отменили стоп-лимит ВИС ФИНАНС БО-П13», «Отменили заявку …».
    static func cancelled(_ o: BActiveOrder) -> String {
        "Отменили \(isStop(o) ? o.mode.lowercased() : "заявку") \(o.instrument)"
    }
}

struct OrderInfoSheet: View {
    let order: BActiveOrder
    let account: String
    let onChange: () -> Void
    let onCancel: () -> Void
    @EnvironmentObject var s: AppStore

    private enum Tone {
        static let block = Color(hex: 0x2C2C2E)
        static let scheme = Color(hex: 0x323234)
        static let muted = Color(hex: 0x9A9EAA)
        static let yellow = Color(hex: 0xFEDD2D)
        static let ink = Color(hex: 0x332F0C)
        static let red = Color(hex: 0xF9514C)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(OrderInfo.title(order)).font(.app(20, .bold)).fixedSize(horizontal: false, vertical: true).padding(.top, 35.5)
            Text(OrderInfo.text(order, account: account)).font(.app(17)).lineSpacing(0.5)
                .fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            // Схема нарисована под ширину 406,5 pt и сжимается под шторку; у лимитной заявки она ниже: уровня ожидания нет.
            GeometryReader { geo in
                OrderScheme(stop: OrderInfo.isStop(order), sell: OrderInfo.sell(order), falling: OrderInfo.falling(order),
                            limit: !OrderInfo.isStop(order) || OrderInfo.isStopLimit(order), chip: OrderInfo.chip(order))
                    .scaleEffect(geo.size.width / 406.5, anchor: .topLeading)
            }
            .aspectRatio(406.5 / (OrderInfo.isStop(order) ? 212.5 : 176), contentMode: .fit)
            .background(Tone.scheme).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
            .padding(.top, 26)
            paper.padding(.top, 21.5)
            Spacer(minLength: 21)
            HStack(spacing: 9) {
                Button(action: onChange) {
                    Text("Изменить").font(.app(17)).foregroundStyle(Tone.ink).frame(maxWidth: .infinity).frame(height: 57)
                        .background(Tone.yellow).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                }.buttonStyle(PressStyle())
                Button(action: onCancel) {
                    Text("Отменить").font(.app(17)).foregroundStyle(Tone.red).frame(maxWidth: .infinity).frame(height: 57)
                        .background(Tone.scheme).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                }.buttonStyle(PressStyle())
            }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .fittedSheet(grid: false).presentationBackground(T.card).presentationDragIndicator(.visible)
    }

    /// Бумага заявки; у облигации строка открывает её карточку.
    private var paper: some View {
        let brand = s.portfolioBrand(name: order.instrument)
        let row = HStack(spacing: 17) {
            BondLogo(logo: order.logo ?? brand?.logo, color: order.logo_color ?? brand?.color, name: order.instrument, size: 41)
            VStack(alignment: .leading, spacing: 2) {
                FadingLine(text: order.instrument, font: .app(17)).foregroundStyle(.white)
                if let code = order.code { Text(code).font(.app(14)).foregroundStyle(Tone.muted).lineLimit(1) }
            }
            if order.instrument_id != nil {
                Image(systemName: "chevron.right").font(.system(size: 15, weight: .semibold)).foregroundStyle(Tone.muted)
            }
        }
        .padding(.horizontal, 20.5).frame(height: 81).background(Tone.block)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        return Group {
            if let id = order.instrument_id {
                Button { s.openAsset(id) } label: { row }.buttonStyle(PressStyle())
            } else {
                row
            }
        }
    }
}

/// Схема заявки: рыночная цена идёт к цене ожидания, после неё выставляется лимитная заявка.
/// Координаты сняты со схемы Т‑Инвестиций для покупки; для продажи рисунок зеркален по вертикали.
private struct OrderScheme: View {
    let stop: Bool
    let sell: Bool
    let falling: Bool
    /// Линия лимитной цены: у стоп-маркета и тейк-профита своей лимитной цены может не быть.
    let limit: Bool
    let chip: String
    /// Базовый рисунок: стоп-заявка растёт, лимитная снижается.
    private var flip: Bool { falling == stop }

    private static let blue = Color(hex: 0x478AF5)
    private static let red = Color(hex: 0xEF2726)
    private var height: CGFloat { stop ? 212.5 : 176 }

    /// Высота точки на рисунке: у продажи цена идёт вниз.
    private func y(_ value: CGFloat) -> CGFloat { flip ? (stop ? 213.5 : 182) - value : value }
    private var limitY: CGFloat { stop ? y(60) : y(122) }
    private var stopY: CGFloat { y(122) }
    private var marketPoints: [CGPoint] {
        // Стоп-заявка на покупку ждёт роста, лимитная — снижения до своей цены.
        let levels: [CGFloat] = stop ? [153.5, 153.5, 105.4, 105.4, 60] : [60, 60, 91, 91, 122]
        return zip([32, 155, 203.5, 248.4, 294.6], levels).map { CGPoint(x: $0, y: y($1)) }
    }
    private var bubbleBelow: Bool { limitY < 110 }

    var body: some View {
        ZStack(alignment: .topLeading) {
            Canvas { ctx, size in
                let dash = StrokeStyle(lineWidth: 2.2, lineCap: .round, dash: [0.1, 4.2])
                var limit = Path(); limit.move(to: CGPoint(x: 34.5, y: limitY)); limit.addLine(to: CGPoint(x: size.width - 31, y: limitY))
                if self.limit { ctx.stroke(limit, with: .color(Color(hex: 0x354A71)), style: dash) }
                if stop {
                    var wait = Path(); wait.move(to: CGPoint(x: 34, y: stopY)); wait.addLine(to: CGPoint(x: 211, y: stopY))
                    ctx.stroke(wait, with: .color(Color(hex: 0x6C2C2B)), style: dash)
                }
                var market = Path(); market.addLines(marketPoints)
                ctx.stroke(market, with: .color(.white), style: StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
                let end = marketPoints[marketPoints.count - 1]
                var link = Path(); link.move(to: end); link.addLine(to: CGPoint(x: 312, y: end.y + (bubbleBelow ? 38 : -38)))
                ctx.stroke(link, with: .color(Color(hex: 0x8E8E93)), style: StrokeStyle(lineWidth: 1.2, lineCap: .round, dash: [0.1, 3.6]))
                if stop {
                    let dot = CGPoint(x: 186.4, y: stopY)
                    ctx.fill(Path(ellipseIn: CGRect(x: dot.x - 5.4, y: dot.y - 5.4, width: 10.8, height: 10.8)), with: .color(.black))
                    ctx.fill(Path(ellipseIn: CGRect(x: dot.x - 3.4, y: dot.y - 3.4, width: 6.8, height: 6.8)), with: .color(Self.red))
                }
                ctx.fill(Path(ellipseIn: CGRect(x: end.x - 7.6, y: end.y - 7.6, width: 15.2, height: 15.2)), with: .color(Self.blue.opacity(0.35)))
                ctx.fill(Path(ellipseIn: CGRect(x: end.x - 5.4, y: end.y - 5.4, width: 10.8, height: 10.8)), with: .color(Self.blue))
                ctx.fill(Path(ellipseIn: CGRect(x: end.x - 3.2, y: end.y - 3.2, width: 6.4, height: 6.4)), with: .color(.black))
            }
            if limit { label("Цена в лимитной заявке", color: Self.blue, y: limitY < 110 ? limitY - 21.5 : limitY + 21.5) }
            if stop {
                HStack(spacing: 7) {
                    Text("Ждем цену").font(.app(16)).foregroundStyle(Self.red).fixedSize()
                    Text(chip).font(.app(10.5, .bold)).foregroundStyle(Self.red)
                        .padding(.horizontal, 5.5).frame(height: 14.5).background(Color(hex: 0x5A1F21)).clipShape(Capsule())
                }
                .frame(width: 200, alignment: .leading)
                .position(x: 34.3 + 100, y: flip ? stopY + 20.5 : stopY - 20.5)
            }
            label("Рыночная цена", color: .white, y: marketPoints[0].y > 106 ? marketPoints[0].y + 21.5 : marketPoints[0].y - 21.5)
            Text(sell ? "Продадим\nбумаги" : "Купим\nбумаги").font(.app(11.5, .medium)).foregroundStyle(.white)
                .multilineTextAlignment(.center).lineSpacing(-1.5)
                .frame(width: sell ? 74 : 62, height: 35.5).background(Color(hex: 0x2C2C2E)).clipShape(RoundedRectangle(cornerRadius: 15, style: .continuous))
                .position(x: 320.8, y: marketPoints[marketPoints.count - 1].y + (bubbleBelow ? 58.3 : -58.3))
        }
        .frame(width: 406.5, height: height, alignment: .topLeading)
        .accessibilityHidden(true)
    }

    private func label(_ text: String, color: Color, y: CGFloat) -> some View {
        Text(text).font(.app(16)).foregroundStyle(color).fixedSize()
            .frame(width: 300, alignment: .leading).position(x: 34.3 + 150, y: y)
    }
}
