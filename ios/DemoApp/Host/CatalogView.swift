import SwiftUI
import BondAgentKit
import UIKit

// Вкладка «Что купить»: каталог Т-Инвестиций.

struct CatalogView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @State private var mode = "catalog"
    @State private var leaders = "Топ по обороту"
    @State private var advice = "Покупать"
    @State private var popular = "По объему денег"

    // Иконки разделов — те же двухтонные знаки, что в каталоге Т-Инвестиций (Assets/Reference).
    private let tiles: [(String, String)] = [("Все", "cat-all"), ("Акции", "cat-stocks"), ("Облигации", "cat-bonds"),
                                             ("ЦФА", "cat-dfa"), ("Неоактивы", "cat-neo"), ("Фьючерсы", "cat-futures"),
                                             ("Фонды", "cat-funds"), ("Автослед", "cat-autofollow")]
    private static let gazp = Quote(name: "Газпром", ticker: "GAZP", price: "103,93 ₽", change: "+3,14 ₽ · 3,12%", up: true, color: 0x0079C2, glyph: "Г", asset: "logo-gazp")
    private static let vtb = Quote(name: "Банк ВТБ", ticker: "VTBR", price: "59,51 ₽", change: "+1,37 ₽ · 2,36%", up: true, color: 0x0A2896, glyph: "ВТБ", asset: "logo-vtb")
    private static let cian = Quote(name: "Циан", ticker: "CNRU", price: "807,6 ₽", change: "−92,6 ₽ · 10,29%", up: false, color: 0x0468FF, glyph: "Ц", asset: "logo-cian")
    private static let tech = Quote(name: "Т-Технологии", ticker: "T", price: "284,74 ₽", change: "+5,14 ₽ · 1,84%", up: true, color: 0xFFDD2D, glyph: "Т", dark: true)
    private static let ozon = Quote(name: "Озон", ticker: "OZON", price: "3 516,5 ₽", change: "+30 ₽ · 0,86%", up: true, color: 0x005BFF, glyph: "О")
    private static let yandex = Quote(name: "Яндекс", ticker: "YDEX", price: "3 261,5 ₽", change: "+25 ₽ · 0,77%", up: true, color: 0xFC3F1D, glyph: "Я")
    private static let vk = Quote(name: "ВК", ticker: "VKCO", price: "237,85 ₽", change: "+5,6 ₽ · 2,41%", up: true, color: 0x0077FF, glyph: "VK")
    private static let promomed = Quote(name: "Промомед", ticker: "PRMD", price: "427,4 ₽", change: "+0,7 ₽ · 0,15%", up: true, color: 0x48484A, glyph: "П")
    private let leadersData: [String: [Quote]] = [
        "Топ по обороту": [gazp, vtb, cian, tech, vk, ozon, yandex, promomed],
        "Взлеты дня": [gazp, vk, vtb, tech, ozon, yandex],
        "Падения дня": [cian],
    ]
    private let adviceData: [String: [Quote]] = [
        "Покупать": [tech, ozon, yandex, promomed, vk, vtb],
        "Продавать": [cian],
        "Держать": [gazp, vtb, vk],
    ]
    private let funds = [Quote(name: "Российские облигации", ticker: "TBRU@", price: "8,65 ₽", change: "+0,01 ₽ · 0,12%", up: true, color: 0xFFDD2D, glyph: "₽", dark: true),
                         Quote(name: "Консервативные облигации", ticker: "RU000A109KE6", price: "1 553,23 ₽", change: "+1,34 ₽ · 0,09%", up: true, color: 0xFFDD2D, glyph: "₽", dark: true),
                         Quote(name: "Пассивный доход", ticker: "TPAY", price: "101,99 ₽", change: "+0,08 ₽ · 0,08%", up: true, color: 0xFFDD2D, glyph: "₽", dark: true)]
    private let popularData = [Quote(name: "Денежный рынок", ticker: "TMON@", price: "167,68 ₽", change: "+0,05 ₽ · 0,03%", up: true, color: 0xFFDD2D, glyph: "₽", dark: true),
                               yandex, tech]

    var body: some View {
        ScrollView {
            // Поиск уезжает при прокрутке, переключатель «Каталог / Рынки сегодня» остаётся закреплённым.
            LazyVStack(alignment: .leading, spacing: 20, pinnedViews: [.sectionHeaders]) {
                HStack(spacing: 8) { Image(systemName: "magnifyingglass").font(.system(size: 16, weight: .semibold)); Text("Бумага, инвестор, пост"); Spacer() }
                    .font(.app(16)).foregroundStyle(T.muted).padding(.horizontal, 12).frame(height: 38)
                    .background(T.card).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    .padding(.top, 8)
                Section {
                    if mode == "catalog" { catalog } else { MarketsPane() }
                } header: {
                    HStack(spacing: 0) {
                        segment("Каталог", "catalog")
                        segment("Рынки сегодня", "markets")
                    }
                    .padding(3).background(T.card).clipShape(RoundedRectangle(cornerRadius: 15, style: .continuous))
                    .padding(.vertical, 6).background(Color.black).padding(.vertical, -6)
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .padding(.top, 1)
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }

    private func segment(_ t: String, _ k: String) -> some View {
        Button { withAnimation(.easeOut(duration: 0.15)) { mode = k } } label: {
            Text(t).font(.app(16)).foregroundStyle(mode == k ? Color.white : Color(hex: 0xE0E0E0))
                .frame(maxWidth: .infinity, minHeight: 42)
                .background(mode == k ? Color(hex: 0x4A4A4D) : Color.clear)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }.buttonStyle(.plain)
    }

    @ViewBuilder private var catalog: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(alignment: .top, spacing: 18) {
                ForEach(tiles, id: \.0) { t in
                    Button { t.0 == "Облигации" ? shell.buyPath.append(.bonds) : s.showToast() } label: {
                        VStack(spacing: 8) {
                            Image(t.1).resizable().interpolation(.high).frame(width: 56, height: 56)
                                .background(Color(hex: 0x353537)).clipShape(RoundedRectangle(cornerRadius: 17, style: .continuous))
                            Text(t.0).font(.app(12)).foregroundStyle(.white).fixedSize()
                        }
                        .frame(width: 56)
                    }.buttonStyle(PressStyle())
                }
            }.padding(.horizontal, 20).padding(.vertical, 20)
        }
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 28, style: .continuous))

        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 12) {
                AgentCatalogTile()
                PromoTile("Будущие\nразмещения", art: AnyView(refArt("promo-placements", 62.4, 33.5))) { s.showToast() }
                PromoTile("Смарт-\nПроцент", art: AnyView(refArt("promo-smart", 32, 32))) { shell.buyPath.append(.smart) }
                PromoTile("Календарь\nинвестора", art: AnyView(refArt("promo-calendar", 32, 32))) { s.showToast() }
            }
        }
        .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)
        .padding(.top, -7)

        Card(spacing: 14) {
            Text("НЕДАВНО ПРОСМОТРЕННЫЕ").font(.app(13)).kerning(0.3).foregroundStyle(Color(hex: 0xC7C7CC))
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(alignment: .top, spacing: 4) {
                    recent("T-Bonds", "Облигации", AnyView(AgentAva(size: 40))) { shell.buyPath.append(.agent(.strategy)) }
                    recent("Банк ВТБ", "VTBR", AnyView(refLogo("logo-vtb"))) { s.showToast() }
                    recent("Крупнейшие компании РФ", "TMOS@", AnyView(refLogo("logo-tmos"))) { s.showToast() }
                    recent("ГК Азот 001Р-01", "RU0...A40", AnyView(refLogo("logo-azot"))) { s.showToast() }
                    recent("Т-Токен", "Цифровой актив", AnyView(refLogo("logo-ttoken"))) { s.showToast() }
                    recent("Т-Капитал ОФЗ", "TOFZ@", AnyView(refLogo("logo-tofz"))) { s.showToast() }
                }
            }
            .padding(.horizontal, -20).contentMargins(.horizontal, 16, for: .scrollContent)
        }

        Card(spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text("ЗА ДЕНЬ").font(.app(13)).kerning(0.3).foregroundStyle(Color(hex: 0xC7C7CC))
                Text("Лидеры торгов на Мосбирже").font(F.h3)
            }
            MiniChips(items: ["Топ по обороту", "Взлеты дня", "Падения дня"], selected: $leaders)
            QuotePager(quotes: leadersData[leaders] ?? []) { s.showToast() }
            CardButton("Посмотреть все 10") { s.showToast() }
        }

        Card(spacing: 14) {
            Text("Т-Банк Инвестиции рекомендуют").font(F.h3)
            ScrollView(.horizontal, showsIndicators: false) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 8) { rec("📯 Стратегия на 2026 год") { s.showToast() }; rec("💰 Золото") { s.showToast() }; rec("💵 Валюта") { s.showToast() } }
                    HStack(spacing: 8) { rec("🇷🇺 ОФЗ") { shell.buyPath.append(.bonds) }; rec("🚀 Акции роста") { s.showToast() }; rec("📈 Портфель роста") { s.showToast() } }
                }
            }
            .padding(.horizontal, -20).contentMargins(.horizontal, 20, for: .scrollContent)
        }

        Card(spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text("ОЖИДАЕМ РОСТ В ТЕЧЕНИЕ ГОДА").font(.app(13)).kerning(0.3).foregroundStyle(Color(hex: 0xC7C7CC))
                Text("Аналитики Т-Инвестиций рекомендуют").font(F.h3).fixedSize(horizontal: false, vertical: true)
            }
            MiniChips(items: ["Покупать", "Продавать", "Держать"], selected: $advice)
            QuotePager(quotes: adviceData[advice] ?? []) { s.showToast() }
            CardButton("Посмотреть все 15") { s.showToast() }
        }

        Text("Начать инвестировать — просто").font(F.h3).padding(.top, 10)
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 12) {
                AgentCatalogBanner().containerRelativeFrame(.horizontal) { w, _ in w - 44 }
                Button { s.showToast() } label: {
                    Banner(eyebrow: "ДЕНЕЖНЫЙ РЫНОК", title: "Доходность до 15% в год", sub: "Инвестиции от 165 рублей", gold: false, art: .coinsFlag, tall: true)
                }.buttonStyle(PressStyle()).containerRelativeFrame(.horizontal) { w, _ in w - 44 }
            }
            .scrollTargetLayout()
        }
        .scrollTargetBehavior(.viewAligned)
        .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)

        Card(spacing: 12) {
            Text("Ваш готовый портфель").font(F.h3)
            VStack(spacing: 6) { ForEach(funds) { q in Button { s.showToast() } label: { QuoteRow(q: q) }.buttonStyle(PressStyle()) } }
            CardButton("Посмотреть все 6") { s.showToast() }
        }

        Card(spacing: 12) {
            Text("Топ самых популярных бумаг").font(F.h3)
            MiniChips(items: ["По объему денег", "По количеству инвесторов"], selected: $popular)
            VStack(spacing: 6) { ForEach(popular == "По объему денег" ? popularData : popularData.reversed()) { q in Button { s.showToast() } label: { QuoteRow(q: q) }.buttonStyle(PressStyle()) } }
            CardButton("Посмотреть все 30") { s.showToast() }
        }
    }

    /// Знак из референса в его исходном размере.
    private func refArt(_ name: String, _ w: CGFloat, _ h: CGFloat) -> some View {
        Image(name).resizable().interpolation(.high).frame(width: w, height: h)
    }

    /// Логотип бумаги из референса: круг 40 pt.
    private func refLogo(_ name: String) -> some View {
        Image(name).resizable().interpolation(.high).frame(width: 42.4, height: 42.4).frame(width: 40, height: 40)
    }

    private func recent(_ name: String, _ sub: String, _ ava: AnyView, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            VStack(spacing: 5) {
                ava
                FadingLabel(text: name, color: .white)
                FadingLabel(text: sub, color: T.muted)
            }.frame(width: 68)
        }.buttonStyle(PressStyle())
    }

    private func rec(_ t: String, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            Text(t).font(.app(14, .semibold)).foregroundStyle(.white)
                .padding(.horizontal, 14).frame(height: 36).background(T.card2).clipShape(Capsule())
        }.buttonStyle(PressStyle())
    }
}

// MARK: - Рынки сегодня
