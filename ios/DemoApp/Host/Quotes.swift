import SwiftUI
import BondAgentKit
import UIKit

// Строки котировок и чипы для подборок каталога. Котировки — демо-значения.

struct Quote: Identifiable {
    let id = UUID()
    let name: String, ticker: String, price: String, change: String
    let up: Bool?
    let color: UInt32
    let glyph: String
    var dark = false
    /// Логотип из каталога ресурсов; без него — официальный логотип по тикеру.
    var asset: String? = nil
}

struct QuoteAva: View {
    let q: Quote
    var size: CGFloat = 46
    /// `brand.logoName` из InstrumentsService T-Invest.
    static let logos = ["VTBR": "vtb", "T": "tcs2", "VKCO": "vkc", "YDEX": "yandexnew", "OZON": "ISSUANCEOZON", "PRMD": "RU000A102LB5",
                        "TBRU@": "TBRU", "TMON@": "TMON2", "TPAY": "TPAY", "TMOS@": "TMOS", "USD000UTSTOM": "USD1", "EURRUB": "EUR1"]
    var body: some View {
        if let asset = q.asset {
            Image(asset).resizable().interpolation(.high).frame(width: size * 1.06, height: size * 1.06).frame(width: size, height: size)
        } else { remote }
    }

    private var remote: some View {
        // Официальный логотип из T-Invest по тикеру; буква на цветном круге — запасной вид.
        BrandLogo(logo: Self.logos[q.ticker], size: size) {
            Text(q.glyph).font(.app(q.glyph.count > 2 ? size * 0.26 : size * 0.38, .bold))
                .foregroundStyle(q.dark ? Color.black : Color.white)
                .frame(width: size, height: size).background(Color(hex: q.color))
        }
    }
}

struct QuoteRow: View {
    let q: Quote
    var body: some View {
        HStack(spacing: 16) {
            QuoteAva(q: q, size: 40)
            VStack(alignment: .leading, spacing: 3) {
                Text(q.name).font(.app(17, .medium)).lineLimit(1)
                Text(q.ticker).font(.app(14)).foregroundStyle(T.muted)
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 3) {
                Text(q.price).font(.app(17))
                Text(q.change).font(.app(14)).foregroundStyle(q.up == nil ? T.muted : q.up! ? T.green : T.red)
            }
        }
        .foregroundStyle(.white).frame(height: 80).contentShape(Rectangle())
    }
}

/// Подборка бумаг страницами по три строки: следующая страница выглядывает логотипом у правого края карточки.
struct QuotePager: View {
    let quotes: [Quote]
    var perPage = 3
    let action: () -> Void

    private var pages: [[Quote]] {
        stride(from: 0, to: quotes.count, by: perPage).map { Array(quotes[$0..<min($0 + perPage, quotes.count)]) }
    }

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(alignment: .top, spacing: 32) {
                ForEach(Array(pages.enumerated()), id: \.offset) { _, page in
                    VStack(spacing: 0) {
                        ForEach(page) { q in Button(action: action) { QuoteRow(q: q) }.buttonStyle(PressStyle()) }
                    }
                    // Ширина страницы — содержимое карточки без правого поля под цену; следующая выглядывает из поля карточки.
                    .containerRelativeFrame(.horizontal) { w, _ in w - 32 }
                }
            }
            .scrollTargetLayout()
        }
        .scrollTargetBehavior(.viewAligned)
        .padding(.horizontal, -20).contentMargins(.horizontal, 20, for: .scrollContent)
    }
}

/// Подпись в одну строку заданной ширины: короткая стоит по центру, длинная не обрывается многоточием,
/// а растворяется у правого края.
struct FadingLabel: View {
    let text: String
    let color: Color
    var width: CGFloat = 68
    @State private var natural: CGFloat = 0

    var body: some View {
        let long = natural > width + 0.5
        Text(text).font(.app(12)).foregroundStyle(color).lineLimit(1).fixedSize()
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { natural = $0 }
            .frame(width: width, alignment: long ? .leading : .center)
            .clipped()
            .mask(HStack(spacing: 0) {
                Rectangle()
                LinearGradient(colors: [.black, long ? .clear : .black], startPoint: .leading, endPoint: .trailing).frame(width: 14)
            })
    }
}

/// Небольшие чипы-переключатели внутри карточек.
struct MiniChips: View {
    let items: [String]
    @Binding var selected: String
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(items, id: \.self) { it in
                    Button { withAnimation(.easeOut(duration: 0.15)) { selected = it } } label: {
                        Text(it).font(.app(14, .semibold)).foregroundStyle(selected == it ? Color.black : Color.white)
                            .padding(.horizontal, 14).frame(height: 32)
                            .background(selected == it ? Color.white : T.card2).clipShape(Capsule())
                    }.buttonStyle(.plain)
                }
            }
        }
    }
}

// MARK: - Баннеры
