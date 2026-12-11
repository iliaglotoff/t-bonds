import SwiftUI
import UIKit

// Карточка решения: замена бумаги или реинвестирование купона с расчётом ядра и проверками.

enum DecSheet: String, Identifiable { case alts, keep, source, confirm; var id: String { rawValue } }

struct DecisionView: View {
    @EnvironmentObject var s: AppStore
    let pid: String
    @State private var sheet: DecSheet?
    var body: some View {
        Group {
            if let p = s.proposal(pid) {
                if p.kind == .down, let k = s.liveCalc(p) { down(p, k) } else if let r = s.liveReinv(p) { reinv(p, r) }
            } else { Color.black }
        }
        .background(Color.black)
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $sheet) { sh in sheetView(sh).environmentObject(s).presentationBackground(T.card) }
    }

    private func statusTag(_ p: Proposal) -> some View {
        switch p.status {
        case .new: return TagView(text: "Нужно решение · № \(p.id)", style: .red)
        case .done: return TagView(text: "Исполнено · № \(p.id)", style: .green)
        case .rejected: return TagView(text: "Отклонено · № \(p.id)")
        }
    }

    private func down(_ p: Proposal, _ k: SwitchCalc) -> some View {
        let b = B(p.target), c = B(k.cid), mk = s.market
        let ex = s.explain(p, k)
        let cks = k.chk + [Check(text: "Числа в тексте совпадают с расчётом: \(ex.1.ok)/\(ex.1.n)", ok: ex.1.ok == ex.1.n)]
        let ok = cks.allSatisfy { $0.ok }
        return ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                statusTag(p)
                Text("Заменить \(b.name)").font(.app(30, .bold)).fixedSize(horizontal: false, vertical: true)
                Card {
                    Text("Что случилось").font(F.h2)
                    Text(ex.0).font(F.body).fixedSize(horizontal: false, vertical: true)
                    Button { sheet = .source } label: { Text("Пресс-релиз \(p.agency)").font(F.body).foregroundStyle(T.blue) }
                }
                Card(spacing: 0) {
                    Text("Заявки").font(F.h2).padding(.bottom, 8)
                    orderRow(true, b, "Продать \(b.name)", "\(k.sellQty) шт. · \(num(k.sellPx, 2))%", rub(k.proceeds))
                    orderRow(false, c, "Купить \(c.name)", "\(k.q) шт. · \(mk.rat(c)) · \(termTxt(c))", rub(k.buy))
                    if p.cands.count > 1 && p.status == .new {
                        Button { sheet = .alts } label: { Text("Другие варианты · \(p.cands.count - 1)").font(F.body).foregroundStyle(T.blue) }.padding(.top, 10)
                    }
                }
                Card(spacing: 0) {
                    Text("Расчёт").font(F.h2).padding(.bottom, 4)
                    KVRow(label: "Результат по цене", value: rub(k.pnl))
                    KVRow(label: "Комиссии", value: rub(-(k.commS + k.commB)))
                    KVRow(label: "Спред", value: rub(-k.spread))
                    KVRow(label: "НДФЛ", value: rub(-k.tax))
                    KVRow(label: "Цена выхода", value: rub(k.exit), valueColor: T.red, bold: true)
                    Divider2()
                    KVRow(label: "Доходность", value: "\(pct(k.before.net)) → \(pct(k.after.net))")
                    KVRow(label: "Дюрация", value: "\(num(k.before.dur)) → \(num(k.after.dur))")
                    KVRow(label: "Средний рейтинг", value: "\(k.before.avg) → \(k.after.avg)")
                    DisclosureGroup {
                        Text("\(k.sellQty) × (\(num(k.sellPx, 2))% × 1000 + НКД \(num(b.nkd, 2))) = \(rub(k.proceeds))\n\(k.q) × \(num(mk.cost(c), 2)) = \(rub(k.buy))\nкомиссия \(pct(CFG.comm * 100)) · спред \(pct(CFG.spread * 100, 2)) · остаток \(rub(k.rest))")
                            .font(.system(size: 13, design: .monospaced)).foregroundStyle(Color(hex: 0xC4C4C8))
                            .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 6)
                    } label: { Text("Как посчитано").font(F.body).foregroundStyle(T.blue) }
                    .tint(T.blue).padding(.top, 8)
                }
                Card {
                    Text("Проверки").font(F.h2)
                    ForEach(cks) { CheckRow(c: $0) }
                }
                if p.status == .new { SecondaryButton("Спросить агента") { s.openAgentChat() } }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .safeAreaInset(edge: .bottom) {
            if p.status == .new {
                Dock {
                    PrimaryButton("Подтвердить", disabled: !ok) { sheet = .confirm }
                    SecondaryButton("Оставить бумагу") { sheet = .keep }
                }
            }
        }
    }

    private func reinv(_ p: Proposal, _ r: ReinvCalc) -> some View {
        let b = B(r.bid)
        let block = p.status == .new ? s.reinvBlock(r) : nil
        return ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                statusTag(p)
                Text("Реинвестировать \(rub(r.spent))").font(.app(30, .bold))
                Card {
                    Text("На счёте \(rub(r.cashBefore)) после купонов. Предлагаю докупить \(r.q) шт. \(b.name): самая доходная бумага портфеля, которая проходит лимит на одну компанию.")
                        .font(F.body).fixedSize(horizontal: false, vertical: true)
                }
                Card(spacing: 0) {
                    orderRow(false, b, "Купить \(b.name)", "\(r.q) шт. · \(s.market.rat(b))", rub(r.spent))
                    KVRow(label: "Доходность", value: "\(pct(r.before.net)) → \(pct(r.after.net))")
                    KVRow(label: "Останется на счёте", value: rub(r.cashAfter))
                }
                Card {
                    Text("Проверки").font(F.h2)
                    ForEach(r.chk) { CheckRow(c: $0) }
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .safeAreaInset(edge: .bottom) {
            if p.status == .new {
                Dock {
                    PrimaryButton("Подтвердить", disabled: block != nil) { sheet = .confirm }
                    if let block {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(block.text).font(F.sm).foregroundStyle(T.orange).fixedSize(horizontal: false, vertical: true)
                            if let id = block.pid {
                                Button { s.open(.decision(id)) } label: { Text("Открыть решение № \(id)").font(F.sm).foregroundStyle(T.blue) }.buttonStyle(.plain)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    SecondaryButton("Не сейчас") { s.propLater(pid) }
                }
            }
        }
    }

    private func orderRow(_ sell: Bool, _ bond: Bond, _ title: String, _ sub: String, _ sum: String) -> some View {
        HStack(spacing: 14) {
            BondAva(b: bond, size: 44)
                .overlay(alignment: .bottomTrailing) {
                    Image(systemName: sell ? "minus" : "plus").font(.system(size: 9, weight: .heavy)).foregroundStyle(.white)
                        .frame(width: 18, height: 18).background(sell ? T.red : T.green).clipShape(Circle())
                        .overlay(Circle().stroke(T.card, lineWidth: 2)).offset(x: 3, y: 3)
                }
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(F.body).fixedSize(horizontal: false, vertical: true)
                Text(sub).font(F.sm).foregroundStyle(T.muted)
            }
            Spacer(minLength: 8)
            Text(sum).font(F.body)
        }.padding(.vertical, 6)
    }

    @ViewBuilder private func sheetView(_ sh: DecSheet) -> some View {
        if let p = s.proposal(pid) {
            switch sh {
            case .alts:
                VStack(alignment: .leading, spacing: 16) {
                    Text("Варианты замены").font(F.h2).padding(.top, 24)
                    ForEach(p.cands, id: \.self) { id in
                        let c = B(id)
                        OptionRow(title: c.name, subtitle: "\(s.market.rat(c)) · \(pct(s.market.ytm(c))) · \(termTxt(c))", selected: p.sel == id, bg: T.card2) {
                            s.selectAlt(pid, id); sheet = nil
                        }
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 16).padding(.bottom, 12).fittedSheet()
            case .keep:
                VStack(alignment: .leading, spacing: 14) {
                    Text("Оставить бумагу?").font(F.h2).padding(.top, 24)
                    Text("Условие профиля «рейтинг от \(s.decl?.min_rating ?? "A-")» останется невыполненным. Агент напомнит через 30 дней.").font(F.body).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    SecondaryButton("Оставить") { sheet = nil; DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { s.keepRemind(pid) } }
                    SecondaryButton("Изменить профиль: от \(p.neu)") { sheet = nil; DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { s.keepChange(pid) } }
                    PrimaryButton("Вернуться к замене") { sheet = nil }
                }
                .padding(.horizontal, 16).padding(.bottom, 12).fittedSheet()
            case .source:
                let b = B(p.target)
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        HStack(spacing: 12) {
                            Text("А").font(.app(18, .bold)).frame(width: 48, height: 48).background(Circle().fill(T.card2))
                            VStack(alignment: .leading, spacing: 2) { Text(p.agency).font(.app(17, .medium)); Text(ruDate(p.at, "d MMMM yyyy")).font(F.sm).foregroundStyle(T.muted) }
                            Spacer()
                        }.padding(.top, 24)
                        Text("\(p.agency) понизило рейтинг \(b.issuer) до \(p.neu)(RU)").font(F.h2).fixedSize(horizontal: false, vertical: true)
                        Text("Кредитный рейтинг понижен с \(p.old)(RU) до \(p.neu)(RU), прогноз «Стабильный». Причина: рост долговой нагрузки и снижение запаса ликвидности. Рейтинг выпуска \(b.name) также понижен.")
                            .font(F.body).fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.horizontal, 16).padding(.bottom, 16)
                }
                .fittedSheet()
            case .confirm:
                let rows: [(String, String)] = p.kind == .down
                    ? (s.liveCalc(p)?.orders ?? []).map { ($0.side == .sell ? "Продать \($0.qty) шт." : "Купить \($0.qty) шт.", B($0.bid).name) }
                    : [("Купить \(s.liveReinv(p)?.q ?? 0) шт.", B(p.reinv?.bid ?? "ofz32").name)]
                ConfirmSheet(title: "Подтвердите \(rows.count) \(plural(rows.count, ["заявку", "заявки", "заявок"]))", rows: rows,
                             rowColors: p.kind == .down ? [T.red, T.green] : [T.green]) {
                    sheet = nil
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { s.confirmProposal(pid) }
                }
                .confirmationSheet(rows: rows.count)
            }
        }
    }
}

// MARK: - Чат

// MARK: - Пульс, профиль
