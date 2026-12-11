import SwiftUI
import UIKit

public extension View {
    func portfolioLoadingPulse(_ active: Bool) -> some View {
        modifier(PortfolioLoadingPulse(active: active))
    }
}

private struct PortfolioLoadingPulse: ViewModifier {
    let active: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        if active && !reduceMotion {
            content.phaseAnimator([false, true]) { value, dimmed in
                value.opacity(dimmed ? 0.62 : 1)
            } animation: { _ in .easeInOut(duration: 1) }
        } else {
            content.opacity(active ? 0.82 : 1)
        }
    }
}

// Карточка счёта T-Bonds для главной «Портфеля».
// С обзором счёта: стоимость, доход, график за месяц и крупнейшие облигации; нажатие открывает «Мои облигации».
// Старый сервер без обзора — прежний список бумаг.

public struct SandboxCard: View {
    @EnvironmentObject var s: AppStore
    @State private var topUp = false
    /// Подсказку про долгое нажатие клиент закрывает один раз.
    @AppStorage("tbonds.home.holdHint") private var holdHint = true
    /// Больше трёх строк — показываем три и кнопку «Показать все».
    @State private var showAll = false
    public init() {
    }

    private var accountName: String { s.beAccounts.first { $0.id == s.beSelected }?.name ?? "T-Bonds" }
    private var refreshFailed: Bool {
        s.beAccountsError != nil || (!s.beOnline && !s.isRefreshingHomeAccount)
            || (s.beOverviewFailed && s.bePortfolioError != nil)
    }

    public var body: some View {
        Card(spacing: 10) {
            if let overview = s.homeAccountOverview {
                summary(overview)
                if refreshFailed { cachedFailure }
            } else if let portfolio = s.homeAccountPortfolio {
                cachedPortfolio(portfolio)
                if refreshFailed { cachedFailure }
            } else if s.isLoadingHomeAccount {
                loadingAccount
            } else if let e = s.beAccountsError {
                title
                Text("T-Invest не ответил: \(e)").font(F.sm).foregroundStyle(T.orange).fixedSize(horizontal: false, vertical: true)
                SecondaryButton("Повторить") { Task { try? await s.beRefresh() } }
            } else if !s.beOnline {
                title
                Text(s.beStatusText).font(F.sm).foregroundStyle(T.orange)
                SecondaryButton("Повторить") { Task { await s.refreshTradingAccount() } }
            } else if s.beAccounts.isEmpty {
                title
                Text("Счёта пока нет").font(F.body).foregroundStyle(T.muted)
                if s.beTradingMode?.selected == "sandbox" {
                    PrimaryButton("Открыть счёт") { s.beCreateAccount() }
                } else {
                    Text("Проверьте доступ токена к нужному счёту в T-Invest").font(F.sm).foregroundStyle(T.muted)
                }
            } else if let e = s.bePortfolioError {
                title
                Text("Портфель не загрузился: \(e)").font(F.sm).foregroundStyle(T.orange)
                SecondaryButton("Повторить") { Task { await s.refreshTradingAccount() } }
            } else {
                title
                HStack(spacing: 10) { ProgressView().tint(.white); Text("Загружаем портфель…").font(F.sm).foregroundStyle(T.muted) }
            }
        }
    }

    private var cachedFailure: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Показаны последние данные").font(F.sm).foregroundStyle(T.muted)
            SecondaryButton("Обновить") { Task { await s.refreshTradingAccount() } }
        }
    }

    @ViewBuilder private func cachedPortfolio(_ portfolio: BPortfolio) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            if s.beOverviewUnsupported {
                title
            } else {
                Button { s.open(.sandboxPortfolio) } label: {
                    HStack {
                        title
                        Image(systemName: "chevron.right").font(F.xs)
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain)
            }
            ForEach(portfolio.positions.filter { $0.instrument_type != "currency" }.prefix(8)) { pos in
                HStack(spacing: 10) {
                    BondLogo(logo: nil, name: pos.name ?? pos.ticker ?? "Бумага", size: 32)
                    Text(pos.name ?? pos.ticker ?? pos.figi ?? "Бумага").font(F.body).lineLimit(1)
                    Spacer()
                    Text("\(numT(pos.quantity, 2)) шт. · \(num(pos.current_price, 2)) ₽").font(F.sm).foregroundStyle(T.muted)
                }
            }
            HStack(spacing: 10) {
                Text("Денежные остатки").font(F.body)
                Spacer()
                Text(rubT(portfolio.currencies)).font(F.body)
            }
        }
        .portfolioLoadingPulse(s.isRefreshingHomeAccount)
        .accessibilityHint(s.isRefreshingHomeAccount ? "Данные обновляются" : "")
        .padding(.bottom, 4)
        actions
    }

    private var loadingAccount: some View {
        VStack(alignment: .leading, spacing: 40) {
            Text("Брокерский счёт").font(F.h3).frame(minHeight: 40, alignment: .leading)
            ForEach(0..<3) { _ in
                HStack(spacing: 12) {
                    Circle().fill(Color(hex: 0x454548)).frame(width: 40, height: 40)
                    RoundedRectangle(cornerRadius: 4).fill(Color(hex: 0x454548)).frame(width: 104, height: 12)
                    Spacer()
                    RoundedRectangle(cornerRadius: 4).fill(Color(hex: 0x454548)).frame(width: 48, height: 12)
                }
                .portfolioLoadingPulse(true)
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Загружаем брокерский счёт")
    }

    private var title: some View {
        HStack {
            Text(accountName).font(F.h3)
            Spacer()
            if s.homeAccountOverview == nil, let p = s.homeAccountPortfolio { Text(rub(p.total)).font(F.h3) }
        }
    }

    /// Карточка счёта как в Т‑Инвестициях: сумма и доход сверху, название счёта, бумаги и рубли строками.
    private func summary(_ o: BOverview) -> some View {
        // Размеры сняты с экрана Т‑Инвестиций: сумма 17 bold, название 15, плашка 13 medium высотой 20,5.
        VStack(alignment: .leading, spacing: 40) {
            Button { s.open(.sandboxPortfolio) } label: {
            VStack(alignment: .leading, spacing: 1.3) {
                HStack(spacing: 12) {
                    Text(rubT(o.total)).font(.app(17, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                    Spacer(minLength: 8)
                    // Тот же доход и процент, что в шапке «Портфеля» (от стоимости счёта); плашка в цвет дохода.
                    let flat = abs(o.pnl) < 0.005
                    Text(gainBadge(o.pnl, o.total - o.pnl > 0 ? o.pnl / (o.total - o.pnl) * 100 : 0))
                        .font(.app(13.4, .medium)).foregroundStyle(gainColor(o.pnl)).lineLimit(1)
                        .padding(.horizontal, 6.5).frame(height: 20.5)
                        .background(flat ? T.card2 : o.pnl < 0 ? Color(hex: 0x622A2B) : T.green.opacity(0.3))
                        .clipShape(Capsule())
                }
                HStack(spacing: 3) {
                    Text(accountName).font(.app(15)).lineLimit(1)
                    Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold))
                }
            }
            .contentShape(Rectangle())
            }
            .buttonStyle(PressStyle()).accessibilityHint("Открывает «Мои облигации»")
            // Как в Т‑Инвестициях: три бумаги и «Показать все»; рубли и подсказка — в полном списке.
            let assets = o.homeAssets
            let bonds = Set(o.positions.map(\.id))
            let folds = assets.count + 1 > 3
            let folded = folds && !showAll
            VStack(spacing: 40) {
                ForEach(folded ? Array(assets.prefix(3)) : assets) { p in
                    if bonds.contains(p.id) {
                        Button { s.openAsset(p.instrumentId) } label: { AccountPositionRow(p: p).contentShape(Rectangle()) }
                            .buttonStyle(PressStyle())
                    } else {
                        // Акции и фонды, купленные в приложении брокера: входят в сумму счёта, поэтому видны строками.
                        // Карточки акций в прототипе нет — строка без перехода.
                        AccountPositionRow(p: p)
                    }
                }
                if !folded {
                HStack(spacing: 16) {
                    OperationIcon(kind: "money_in", size: 40)
                    Text("Рубль").font(.app(17, .semibold))
                    Spacer(minLength: 8)
                    Text(rubT(o.cash)).font(.app(16.5))
                }
                }
                if holdHint, !folded {
                    HStack(spacing: 16) {
                        HoldHintIcon()
                        VStack(alignment: .leading, spacing: -1.7) {
                            Text("Зажмите актив, чтобы купить")
                            Text("или продать его")
                        }
                        .font(.app(16.6)).lineLimit(1).fixedSize()
                        Spacer(minLength: 0)
                        Button { withAnimation { holdHint = false } } label: {
                            Image(systemName: "xmark").font(.system(size: 11, weight: .bold)).foregroundStyle(T.muted)
                                .frame(width: 16, height: 40).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).accessibilityLabel("Скрыть подсказку")
                    }
                    .frame(height: 40)
                }
                if folds {
                    // До кнопки 29 pt вместо обычных 40 между строками — как на экране Т‑Инвестиций.
                    ShowAllButton(expanded: showAll) { withAnimation(.easeInOut(duration: 0.25)) { showAll.toggle() } }
                        .padding(.top, -11.4)
                }
            }
        }
        .foregroundStyle(.white)
        .contentShape(Rectangle())
        .portfolioLoadingPulse(s.isRefreshingHomeAccount)
        .accessibilityHint(s.isRefreshingHomeAccount ? "Данные обновляются" : "")
    }

    private var actions: some View {
        HStack(spacing: 10) {
            action(s.canFundTradingAccount ? "Пополнить" : "Как пополнить") { topUp = true }
            action("Заявки") { s.open(.orders) }
        }
        .sheet(isPresented: $topUp) {
            TradingAccountFundingView().environmentObject(s)
        }
    }

    private func action(_ title: String, _ run: @escaping () -> Void) -> some View {
        Button(action: run) {
            Text(title).font(.app(16)).foregroundStyle(T.blue).frame(maxWidth: .infinity, minHeight: 46)
                .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        }
        .buttonStyle(PressStyle())
    }
}

/// Кнопка под списком активов: размеры сняты с экрана Т‑Инвестиций (высота 43,8, скругление 12, фон #323234, текст 14,8 цвета #689EF5).
struct ShowAllButton: View {
    let expanded: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Text(expanded ? "Свернуть" : "Показать все").font(.app(14.8)).foregroundStyle(Color(hex: 0x689EF5))
                .frame(maxWidth: .infinity).frame(height: 43.8)
                .background(Color(hex: 0x323234)).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
        .buttonStyle(PressStyle())
    }
}

/// Длинный список бумаг: три строки и «Показать все», как в списке активов Т‑Инвестиций.
/// Один вид для карточек чата и экранов: экран не растягивается, полный список — по кнопке.
struct FoldedRows<Item, Row: View>: View {
    let items: [Item]
    let spacing: CGFloat
    let limit: Int
    /// Состояние снаружи нужно карточке, у которой от него зависит что-то ещё (выгрузка в CSV).
    private let outer: Binding<Bool>?
    private let row: (Int, Item) -> Row
    @State private var inner = false

    init(_ items: [Item], spacing: CGFloat = 14, limit: Int = 3, expanded: Binding<Bool>? = nil,
         @ViewBuilder row: @escaping (Int, Item) -> Row) {
        self.items = items; self.spacing = spacing; self.limit = limit; self.outer = expanded; self.row = row
    }

    static func folds(_ count: Int, limit: Int = 3) -> Bool { count > limit }

    var body: some View {
        let folds = Self.folds(items.count, limit: limit)
        let expanded = outer?.wrappedValue ?? inner
        VStack(alignment: .leading, spacing: spacing) {
            ForEach(Array((folds && !expanded ? Array(items.prefix(limit)) : items).enumerated()), id: \.offset) { i, item in row(i, item) }
            if folds {
                ShowAllButton(expanded: expanded) {
                    withAnimation(.easeInOut(duration: 0.25)) {
                        if let outer { outer.wrappedValue.toggle() } else { inner.toggle() }
                    }
                }
            }
        }
    }
}

/// All host entry points use the same funding rules, including reconnects.
/// Шторка пополнения: сама задаёт стандартную высоту, чтобы одинаково открываться из приложения-оболочки и из T-Bonds.
public struct TradingAccountFundingView: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    public init() {}
    public var body: some View {
        if s.canFundTradingAccount {
            AccountTopUpSheet(account: s.beAccounts.first { $0.id == s.beSelected }?.name ?? "T-Bonds")
                .fittedSheet(grid: false).presentationBackground(T.card).presentationDragIndicator(.visible)
        } else {
            NoticeSheet(title: "Пополнение счёта",
                        lines: [s.beTradingMode?.selected == "production"
                                ? "Пополните счёт в приложении Т-Инвестиций. Затем обновите портфель в T-Bonds."
                                : "Дождитесь подключения и загрузки счёта, затем повторите попытку."]) { dismiss() }
        }
    }
}

/// Пополнение счёта: сумма, быстрые варианты и одна кнопка.
struct AccountTopUpSheet: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @Environment(\.sheetMeasuring) private var measuring
    let account: String
    @State private var amount = ""
    @FocusState private var focus: Bool
    private static let quick = [10_000, 50_000, 100_000, 500_000]

    private var value: Int { Int(amount.filter(\.isNumber)) ?? 0 }
    private var valid: Bool { s.canFundTradingAccount && value >= 1 && value <= s.beMaxPayIn }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            ZStack {
                Text("Пополнить \(account)").font(.app(17, .semibold)).lineLimit(1)
                HStack { Button("Закрыть") { dismiss() }.font(.app(17)).foregroundStyle(.white); Spacer() }
            }
            .padding(.top, 22)

            HStack(alignment: .firstTextBaseline, spacing: 6) {
                TextField("", text: $amount, prompt: Text("0").foregroundStyle(T.muted))
                    .font(.app(40, .bold)).keyboardType(.numberPad).focused($focus).fixedSize()
                    .onChange(of: amount) { _, new in
                        let digits = String(new.filter(\.isNumber).prefix(9))
                        let pretty = digits.isEmpty ? "" : String(rub(Double(Int(digits) ?? 0)).dropLast(2))
                        if pretty != new { amount = pretty }
                    }
                Text("₽").font(.app(40, .bold)).foregroundStyle(value == 0 ? T.muted : .white)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle()).onTapGesture { focus = true }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(Self.quick, id: \.self) { v in
                        Button { amount = String(rub(Double(min(value + v, 999_999_999))).dropLast(2)) } label: {
                            Text("+ \(rub(Double(v)))").font(.app(15)).foregroundStyle(.white)
                                .padding(.horizontal, 13).frame(height: 36).background(T.card2).clipShape(Capsule())
                        }.buttonStyle(PressStyle())
                    }
                }
            }

            // Сумма выше разового лимита: лимит называет сама кнопка, отдельной строки нет, высота шторки не меняется.
            PrimaryButton(value > s.beMaxPayIn ? "За один раз до \(rub(Double(s.beMaxPayIn)))"
                          : value > 0 ? "Пополнить на \(rub(Double(value)))" : "Пополнить", disabled: !valid) {
                s.bePayIn(value)
                dismiss()
            }
            .padding(.bottom, 12)
        }
        .padding(.horizontal, 20)
        .frame(maxHeight: .infinity, alignment: .top)  // над клавиатурой запас остаётся снизу, а не между суммой и кнопкой
        .onAppear { amount = ""; if !measuring { focus = true } }  // каждое открытие — с пустой суммы
    }
}


/// Рука с точкой касания для подсказки про долгое нажатие: нарисована по иконке Т‑Инвестиций.
struct HoldHintIcon: View {
    var body: some View {
        Canvas { ctx, size in
            let c = CGPoint(x: size.width / 2, y: size.height / 2)
            func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: c.x + x, y: c.y + y) }
            ctx.fill(Path(ellipseIn: CGRect(origin: .zero, size: size)), with: .color(Color(hex: 0x323234)))
            let dot = CGRect(x: c.x - 6.8, y: c.y - 11.7, width: 10.6, height: 10.6)
            ctx.fill(Path(ellipseIn: dot), with: .linearGradient(
                Gradient(colors: [.white.opacity(0.36), .white.opacity(0.1)]),
                startPoint: CGPoint(x: dot.midX, y: dot.minY), endPoint: CGPoint(x: dot.midX, y: dot.maxY)))
            let skin = GraphicsContext.Shading.linearGradient(
                Gradient(colors: [.white, Color(hex: 0xB9B9BD)]), startPoint: p(-8, -6), endPoint: p(8, 10.5))
            var hand = Path()
            hand.addRoundedRect(in: CGRect(origin: p(-3.2, -8.1), size: CGSize(width: 3.3, height: 12)),
                                cornerSize: CGSize(width: 1.65, height: 1.65))
            hand.addRoundedRect(in: CGRect(origin: p(-3.2, -1.6), size: CGSize(width: 10.9, height: 12.1)),
                                cornerSize: CGSize(width: 3.8, height: 3.8))
            hand.addRoundedRect(in: CGRect(origin: p(-5.6, 3), size: CGSize(width: 7, height: 7.5)),
                                cornerSize: CGSize(width: 3.6, height: 3.6))
            ctx.fill(hand, with: skin)
            var thumb = Path()
            thumb.move(to: p(-6.4, -0.3)); thumb.addLine(to: p(-3.6, 7.2))
            ctx.stroke(thumb, with: skin, style: StrokeStyle(lineWidth: 3.2, lineCap: .round))
        }
        .frame(width: 40, height: 40).accessibilityHidden(true)
    }
}

/// «0 ₽ · 0%», «+12,4 ₽ · 1,27%» — доход счёта в плашке, как в Т‑Инвестициях.
func gainBadge(_ rubles: Double, _ percent: Double) -> String {
    let r = (rubles * 100).rounded() / 100
    let p = (percent * 100).rounded() / 100
    let money = abs(r) < 0.005 ? "0\u{00A0}₽" : signedRub(r)
    return abs(p) < 0.005 ? "\(money) · 0%" : "\(money) · \(numT(abs(p), 2))%"
}

/// Бумага в карточке счёта: логотип, название, «2 шт · 485,35 ₽» (цена одной без НКД), стоимость с НКД и доход.
struct AccountPositionRow: View {
    let p: BOverviewPosition
    var body: some View {
        AssetLine(title: p.title, sub: [p.quantityText, p.price.map(rubT)].compactMap { $0 }.joined(separator: " · "),
                  value: rubT(p.value), gain: gainBadge(p.pnl ?? 0, p.pnl_pct ?? 0),
                  gainColor: (p.pnl ?? 0) == 0 ? T.muted : gainColor(p.pnl ?? 0)) { PositionLogo(p: p, size: 40) }
    }
}

/// Строка актива как в Т‑Инвестициях: логотип, название, подпись, справа стоимость и доход.
/// Один вид для карточки счёта на главной и для состава портфеля в чате.
struct AssetLine<Logo: View>: View {
    let title: String
    let sub: String
    let value: String
    let gain: String
    let gainColor: Color
    @ViewBuilder let logo: () -> Logo
    var body: some View {
        HStack(spacing: 16) {
            logo()
            VStack(alignment: .leading, spacing: 0) {
                // Длинное название не обрывается многоточием, а гаснет у правого края, как в Т‑Инвестициях.
                Text(title).font(.app(17, .semibold)).lineLimit(1).hidden()
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .leading) { Text(title).font(.app(17, .semibold)).fixedSize() }
                    .clipped()
                    .mask(HStack(spacing: 0) {
                        Color.black
                        LinearGradient(colors: [.black, .clear], startPoint: .leading, endPoint: .trailing).frame(width: 32)
                    })
                Text(sub).font(.app(13.4)).foregroundStyle(T.muted).lineLimit(1)
            }
            VStack(alignment: .trailing, spacing: 0) {
                Text(value).font(.app(16.5)).lineLimit(1)
                if !gain.isEmpty { Text(gain).font(.app(13)).foregroundStyle(gainColor).lineLimit(1) }
            }
            .layoutPriority(1)
        }
        .foregroundStyle(.white)
        .accessibilityElement(children: .combine)
    }
}
