import SwiftUI
import BondAgentKit
import UIKit

// «Рынки сегодня» и списки индексов, товаров, криптовалют.

enum MarketData {
    static let today = [Quote(name: "Доллар США", ticker: "USD000UTSTOM", price: "82,6 ₽", change: "+0,01 ₽ · 0,01%", up: true, color: 0xB22234, glyph: "$"),
                        Quote(name: "Евро", ticker: "EURRUB", price: "92,6975 ₽", change: "0 ₽ · 0%", up: nil, color: 0x1F3A93, glyph: "€"),
                        Quote(name: "Нефть Brent", ticker: "LCOc1", price: "92,22 $", change: "+0,32 $ · 0,35%", up: true, color: 0x1E2A3C, glyph: "⛽"),
                        Quote(name: "Серебро", ticker: "XAG", price: "51,04 $", change: "−0,41 $ · 0,8%", up: false, color: 0x1E2A3C, glyph: "Ag"),
                        Quote(name: "Природный газ", ticker: "NG", price: "3,27 $", change: "−0,04 $ · 1,21%", up: false, color: 0x1E2A3C, glyph: "🔥"),
                        Quote(name: "Платина", ticker: "XPT", price: "1 524,27 $", change: "−16,98 $ · 1,1%", up: false, color: 0x1E2A3C, glyph: "Pt"),
                        Quote(name: "Золото", ticker: "XAU", price: "3 945,08 $", change: "−85,34 $ · 2,12%", up: false, color: 0x1E2A3C, glyph: "Au")]
    static let lists: [String: [Quote]] = [
        "Индексы": [Quote(name: "Индекс МосБиржи", ticker: "Россия", price: "2 492,66", change: "−2,11 · 0,08%", up: false, color: 0xE31E24, glyph: "М"),
                    Quote(name: "Индекс РТС", ticker: "Россия", price: "949,95", change: "+1,01 · 0,11%", up: true, color: 0xE31E24, glyph: "RTS"),
                    Quote(name: "Индекс Гособлигаций", ticker: "Россия", price: "111,94", change: "+0,08 · 0,07%", up: true, color: 0xE31E24, glyph: "ОФЗ"),
                    Quote(name: "Индекс волатильности RVI", ticker: "Россия", price: "32,22", change: "+0,27 · 0,85%", up: true, color: 0xE31E24, glyph: "RVI"),
                    Quote(name: "FTSE 100", ticker: "Европа", price: "10 872,76", change: "+37,29 · 0,34%", up: true, color: 0xF2F2F2, glyph: "FT", dark: true),
                    Quote(name: "S&P 500", ticker: "США", price: "7 619,38", change: "+98,45 · 1,31%", up: true, color: 0x2C4A8C, glyph: "500")],
        "Товары": [Quote(name: "Нефть Brent", ticker: "Энергетика", price: "92,22 $", change: "+0,32 $ · 0,35%", up: true, color: 0x1E2A3C, glyph: "⛽"),
                   Quote(name: "Природный газ", ticker: "Энергетика", price: "3,28 $", change: "−0,03 $ · 0,91%", up: false, color: 0x1E2A3C, glyph: "🔥"),
                   Quote(name: "Серебро", ticker: "Металл", price: "51,03 $", change: "−0,42 $ · 0,82%", up: false, color: 0x1E2A3C, glyph: "Ag"),
                   Quote(name: "Платина", ticker: "Металл", price: "1 524,3 $", change: "−16,95 $ · 1,1%", up: false, color: 0x1E2A3C, glyph: "Pt"),
                   Quote(name: "Золото", ticker: "Металл", price: "3 945,08 $", change: "−85,34 $ · 2,12%", up: false, color: 0x1E2A3C, glyph: "Au"),
                   Quote(name: "Палладий", ticker: "Металл", price: "1 017,85 $", change: "−14,14 $ · 1,37%", up: false, color: 0x1E2A3C, glyph: "Pd")],
        "Криптовалюты": [Quote(name: "Bitcoin", ticker: "BTC", price: "72 974,42 $", change: "−1 685,87 $ · 2,26%", up: false, color: 0xF7931A, glyph: "₿"),
                         Quote(name: "Ethereum", ticker: "ETH", price: "2 028,75 $", change: "−53,79 $ · 2,58%", up: false, color: 0x627EEA, glyph: "Ξ"),
                         Quote(name: "XRP", ticker: "XRP", price: "1,04 $", change: "−0,03 $ · 2,41%", up: false, color: 0x2A2A2D, glyph: "X"),
                         Quote(name: "Tether", ticker: "USDT", price: "1 $", change: "0 $ · 0,03%", up: nil, color: 0x26A17B, glyph: "₮"),
                         Quote(name: "Solana", ticker: "SOL", price: "82,51 $", change: "−2,54 $ · 2,99%", up: false, color: 0x1B1B2F, glyph: "S"),
                         Quote(name: "Dogecoin", ticker: "DOGE", price: "0,0667 $", change: "0 $ · 2,98%", up: nil, color: 0xC2A633, glyph: "Ð")],
    ]
}

struct MarketsPane: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    var body: some View {
        HStack(spacing: 8) {
            ForEach(["Индексы", "Товары", "Криптовалюты"], id: \.self) { k in
                Button { shell.buyPath.append(.marketList(k)) } label: {
                    Text(k).font(.app(14, .semibold)).foregroundStyle(.white)
                        .padding(.horizontal, 14).frame(height: 32).background(T.card).clipShape(Capsule())
                }.buttonStyle(PressStyle())
            }
            Spacer(minLength: 0)
        }
        Card(spacing: 6) {
            ForEach(MarketData.today) { q in Button { s.showToast() } label: { QuoteRow(q: q) }.buttonStyle(PressStyle()) }
        }
    }
}

struct MarketListView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    let kind: String
    var body: some View {
        VStack(spacing: 0) {
            BackBar()
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    Text(kind).font(F.large).padding(.bottom, 8)
                    ForEach(MarketData.lists[kind] ?? []) { q in Button { s.showToast() } label: { QuoteRow(q: q).padding(.vertical, 8) }.buttonStyle(PressStyle()) }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }
}

// MARK: - Смарт-Процент
