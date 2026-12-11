import SwiftUI
import BondAgentKit
import UIKit

// Карточка облигации Т-Инвестиций.

struct BondDetailView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    let id: String
    @State private var tab = "Детали"
    @State private var amt: Double = 50_000
    @State private var note = ""
    var body: some View {
        let b = B(id), m = s.market
        let price = m.px(b) * 10
        VStack(spacing: 0) {
            DetailHeader(title: b.name, subtitle: "\(rubT(price)) · \(pct(m.ytm(b), 2)) годовых",
                         tint: b.gov ? Color(hex: 0x12924A) : avaColor(b.sector), favKey: b.id,
                         tabs: ["Детали", "Стакан", "Купоны", "Операции"], tab: $tab)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if tab == "Детали" { details(b, m, price) }
                    else {
                        Text("Раздел «\(tab)» не входит в прототип").font(.app(16)).foregroundStyle(T.muted)
                            .frame(maxWidth: .infinity, alignment: .center).padding(.top, 80)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden).scrollDismissesKeyboard(.interactively)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .bottom) {
            FloatDock { PrimaryButton("Купить") { s.chatDraft = "Купи \(b.name) на \(rub(amt))"; s.openAgentChat() } }
        }
    }

    @ViewBuilder private func details(_ b: Bond, _ m: Market, _ price: Double) -> some View {
        let y = m.ytm(b)
        let years = Double(max(monthsTo(b.mat), 1)) / 12
        let income = amt * (pow(1 + y / 100, years) - 1)
        let coupon = b.coupon * 10 / Double(b.freq)
        let freq = b.freq == 2 ? "раз в полгода" : b.freq == 4 ? "раз в квартал" : b.freq == 12 ? "раз в месяц" : "\(b.freq) раз в год"
        let ri = rIdx(m.rat(b))
        let others = UNIVERSE.filter { $0.issuer == b.issuer && $0.id != b.id }

        InstrumentChart(bank: ChartModel.bond(b, price: m.px(b)),
                        value: { rub2($0) },
                        sub: { cur, _, period, date in
                            Text("\(num(cur / 10, 2))% от номинала")
                                + Text(date.map { "  " + chartDate($0, intraday: period.intraday) } ?? "").foregroundColor(T.muted)
                        })
        FactChips(a: ("arrow.left.arrow.right", turnoverTxt(b.turnover), "оборот"), b: ("calendar", "\(b.freq)", plural(b.freq, ["купон", "купона", "купонов"]) + " в год"))
        NoteField(text: $note)
        Card(spacing: 14) {
            Text("Доходность к погашению\n\(pct(y, 2)) годовых").font(.app(18, .bold)).lineSpacing(2)
            Text("Включает в себя выплаты купонов и остаток от номинала").font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
        }
        HStack(spacing: 12) {
            InfoTile(title: "Рейтинг \(m.rat(b))", sub: ri == 0 ? "Максимальная\nнадежность" : ri <= 3 ? "Высокая\nнадежность" : ri <= 6 ? "Умеренная\nнадежность" : "Повышенный\nриск",
                     glow: ri <= 3 ? T.green : ri <= 6 ? nil : T.red)
            InfoTile(title: capFirst(termTxt(b)), sub: "Дата погашения\n\(matLong(b))")
        }
        HStack(spacing: 12) {
            InfoTile(title: "1 000 ₽", sub: "Вернут\nпри погашении")
            InfoTile(title: "Купон \(rub2(coupon))", sub: "Фиксированный,\nплатят \(freq)")
        }
        WideButton("Показать все") { s.showToast() }
        AgentBondCard(b: b)
        EarnCard(big: rub(income), line1: "Доходность \(pct(y, 2))", line2: "Если держать \(termLong(b))",
                 label: "Если купите на", amount: $amt, range: 1_000...100_000, step: 1_000) { EmptyView() }
        StepsCard(title: "Как заработать на облигациях",
                  steps: [("Вложитесь в облигации", "Не продавайте их до указанной даты погашения"),
                          ("Пока вы их держите, регулярно получаете выплаты", "Докупайте облигации для максимальной доходности"),
                          ("В указанную дату вам вернут номинал", "За каждую облигацию выплатят ее исходную стоимость")])
        if !others.isEmpty {
            Card(spacing: 22) {
                Text("Другие облигации этого эмитента").font(F.h3)
                ForEach(others.prefix(4)) { o in
                    Button { shell.buyPath.append(.bond(o.id)) } label: { BondListRow(b: o) }.buttonStyle(PressStyle())
                }
                CardButton("Посмотреть все") { shell.buyPath.append(.bonds) }
            }
        }
        (Text("Информация").foregroundColor(T.blue) + Text(" о финансовых инструментах").foregroundColor(T.muted))
            .font(.app(13)).frame(maxWidth: .infinity).padding(.top, 6)
    }

    private func turnoverTxt(_ t: Double) -> String {
        t >= 1e9 ? "\(num(t / 1e9, 1)) млрд ₽" : "\(Int((t / 1e6).rounded())) млн ₽"
    }
}
