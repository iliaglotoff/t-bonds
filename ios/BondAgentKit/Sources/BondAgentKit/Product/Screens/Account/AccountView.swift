import SwiftUI
import UIKit

// Счёт агента: обзор, бумаги, решения, выплаты, настройки.

struct AccountView: View {
    @EnvironmentObject var s: AppStore
    @State private var settings = false
    @State private var why: Holding?
    var body: some View {
        Group {
            if let a = s.acc, let d = s.decl {
                let m = metr(a.hold, a.cash, d, s.market)
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(rub(m.val)).font(F.big)
                            Text("\(srub(m.val - a.dep)) · \(pct((m.val - a.dep) / a.dep * 100, 2))")
                                .font(F.body).foregroundStyle(m.val - a.dep >= 0 ? T.green : T.red)
                        }
                        if s.paused {
                            Card(spacing: 10) {
                                HStack(spacing: 10) {
                                    Image(systemName: "pause.circle.fill").font(.system(size: 22)).foregroundStyle(T.orange)
                                    Text("Агент на паузе").font(F.h3)
                                }
                                PrimaryButton("Включить") { withAnimation { s.resumeAgent() } }
                            }
                        }
                        ChipBar(items: [("ov", "Обзор"), ("bonds", "Бумаги"), ("dec", s.pending.isEmpty ? "Решения" : "Решения · \(s.pending.count)"),
                                        ("pay", "Выплаты"), ("jr", "Новости")], selected: s.accTab) { s.accTab = $0 }
                        switch s.accTab {
                        case "bonds":
                            Card(spacing: 0) { ForEach(a.hold) { h in Button { why = h } label: { BondRow(h: h, val: m.val) }.buttonStyle(.plain) } }
                        case "dec":
                            if s.props.isEmpty { Text("Решений пока нет").font(F.h3).padding(.top, 16) }
                            ForEach(s.props.reversed()) { PropCard(p: $0) }
                        case "pay":
                            Card(spacing: 0) { ForEach(s.payments()) { p in KVRow(label: "\(p.label) · \(p.bond.name)", value: rub(p.amount)) } }
                        case "jr":
                            ForEach(s.journal) { NewsPost(j: $0) }
                        default:
                            ForEach(s.pending.reversed()) { PropCard(p: $0) }
                            HStack(spacing: 12) {
                                Tile2(title: Text(pct(m.net)), subtitle: "доходность после налога")
                                Tile2(title: Text(m.avg), subtitle: "средний рейтинг")
                            }
                            Card(spacing: 0) {
                                Text("Ближайшие выплаты").font(F.h2).padding(.bottom, 4)
                                ForEach(s.payments().prefix(3)) { p in KVRow(label: "\(p.label) · \(p.bond.name)", value: rub(p.amount)) }
                                KVRow(label: d.coupon_policy == "reinvest" ? "Ждут реинвестирования" : "Свободно", value: rub(a.cash), valueColor: T.muted)
                            }
                            Card {
                                Text("Мой профиль").font(F.h2)
                                ForEach(checks(d, a.hold, m, s.market)) { CheckRow(c: $0) }
                                SecondaryButton("Изменить профиль") { s.openRulesEdit() }
                            }
                        }
                    }
                    .padding(.horizontal, 16).padding(.bottom, 24)
                    .animation(.easeOut(duration: 0.2), value: s.accTab)
                }
                .scrollIndicators(.hidden)
            } else {
                Text("Счёт ещё не открыт").foregroundStyle(T.muted)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.black)
        .navigationTitle("T-Bonds")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button { settings = true } label: { Image(systemName: "gearshape").foregroundStyle(.white) }
            }
        }
        .sheet(isPresented: $settings) {
            SettingsSheet(onRules: { settings = false; DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.openRulesEdit() } },
                          onPayIn: { settings = false; DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { s.openPayIn() } })
                .fittedSheet().presentationBackground(T.card)
        }
        .sheet(item: $why) { h in WhySheet(h: h).environmentObject(s).fittedSheet().presentationBackground(T.card) }
    }
}

struct PropCard: View {
    @EnvironmentObject var s: AppStore
    let p: Proposal
    var body: some View {
        let title: String, sub: String
        if p.kind == .down {
            title = "Рейтинг \(B(p.target).issuer) снижен до \(p.neu)"
            sub = p.status == .new ? "Агент подготовил замену" : "Решение № \(p.id)"
        } else {
            let r = p.reinv!
            title = "Реинвестировать \(rub(r.spent))"
            sub = "\(r.q) шт. \(B(r.bid).name)"
        }
        return Button { s.open(.decision(p.id)) } label: {
            Card {
                switch p.status {
                case .new: TagView(text: "Нужно решение", style: .red)
                case .done: TagView(text: "Исполнено", style: .green)
                case .rejected: TagView(text: "Отклонено")
                }
                Text(title).font(F.h3).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Text(sub).font(F.body).foregroundStyle(T.muted)
                if p.status == .new {
                    Text("Посмотреть").font(F.body).foregroundStyle(T.ytext).frame(maxWidth: .infinity, minHeight: 50)
                        .background(T.yellow).clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                }
            }
        }.buttonStyle(PressStyle())
    }
}

struct NewsPost: View {
    @EnvironmentObject var s: AppStore
    let j: JEntry
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                AgentAva()
                VStack(alignment: .leading, spacing: 2) {
                    Text("T-Bonds").font(.app(17, .medium))
                    Text(j.ts).font(F.sm).foregroundStyle(T.muted)
                }
                Spacer()
                TagView(text: j.tag, style: style, small: true)
            }
            Text(j.text).font(F.body).fixedSize(horizontal: false, vertical: true)
            if let pid = j.pid, j.tag == "Решение" || j.tag == "Исполнено" {
                Button { s.open(.decision(pid)) } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Решение № \(pid)").font(F.bodyB)
                            Text("Расчёт, заявки и источники").font(F.sm).foregroundStyle(T.muted)
                        }
                        Spacer()
                        Image(systemName: "chevron.right").foregroundStyle(T.blue)
                    }
                    .padding(16).background(T.card).clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                }.buttonStyle(PressStyle())
            }
            Divider2().padding(.top, 6)
        }
    }
    private var style: TagStyle {
        switch j.tag {
        case "Решение": return .red
        case "Исполнено", "Выплата": return .green
        case "Правила", "Профиль", "Портфель": return .blue
        default: return .neutral
        }
    }
}

struct WhySheet: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    let h: Holding
    var body: some View {
        let b = B(h.id), mk = s.market
        let d = s.decl ?? Decl()
        let bad = rIdx(mk.rat(b)) > rIdx(d.min_rating)
        let gross = s.metrics()?.gross ?? 0
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 14) { BondAva(b: b); Text(b.name).font(F.h3) }.padding(.top, 24)
                Card(padding: 16, spacing: 0, bg: T.card2) {
                    KVRow(label: "Рейтинг", value: mk.rat(b), valueColor: bad ? T.red : .white)
                    KVRow(label: "Отрасль", value: capFirst(b.sector))
                    KVRow(label: "Погашение", value: matTxt(b))
                    KVRow(label: "Доходность", value: pct(mk.ytm(b), 2))
                    KVRow(label: "Дюрация", value: "\(num(b.dur)) года")
                }
                Text("Почему в портфеле").font(F.h3)
                CheckRow(c: Check(text: bad ? "Рейтинг ниже профиля: от \(d.min_rating)" : "Рейтинг \(mk.rat(b)) не ниже \(d.min_rating)", ok: !bad))
                CheckRow(c: Check(text: "Погашение до конца вашего срока", ok: true))
                CheckRow(c: Check(text: "Доходность \(pct(mk.ytm(b))) при средней \(pct(gross))", ok: true))
                SecondaryButton("Закрыть") { dismiss() }
            }
            .padding(.horizontal, 16).padding(.bottom, 16)
        }
    }
}

struct SettingsSheet: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    let onRules: () -> Void
    let onPayIn: () -> Void
    @State private var askPause = false
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Настройки").font(F.h2).padding(.top, 24)
            Card(padding: 16, spacing: 0, bg: T.card2) {
                Button(action: onRules) { KVRow(label: "Мой профиль", value: s.decl?.kind?.name ?? "", chevron: true) }.buttonStyle(.plain)
                Divider2()
                Toggle(isOn: $s.notificationsOn) { Text("Уведомления").font(F.body) }
                    .tint(T.green).padding(.vertical, 8)
                Divider2()
                Button(action: onPayIn) { KVRow(label: "Пополнить или вывести", value: "", chevron: true) }.buttonStyle(.plain)
                Divider2()
                if s.paused {
                    Button { s.resumeAgent(); dismiss() } label: {
                        Text("Включить агента").font(F.body).foregroundStyle(T.green)
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                    }.buttonStyle(.plain)
                } else {
                    Button { askPause = true } label: {
                        Text("Отключить агента").font(F.body).foregroundStyle(T.red)
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .alert("Отключить агента?", isPresented: $askPause) {
            Button("Отключить", role: .destructive) { s.pauseAgent(); dismiss() }
            Button("Отмена", role: .cancel) {}
        }
    }
}

// MARK: - Карточка решения
