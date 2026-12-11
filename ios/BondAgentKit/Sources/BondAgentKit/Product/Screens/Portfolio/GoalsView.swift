import SwiftUI
import UIKit

// Раздел «Цели» в портфеле: квартира, машина, путешествие. Прогресс считается по реальной стоимости счёта.
// Вид — как списки продуктов Т-Банка: тёмная карточка, светлая плитка с иллюстрацией слева, название и строка под ним.
// Размеры строки сняты со снимка Т-Банка: плитка 89 × 57, отступы 18, между плиткой и текстом 15.

/// Строка списка целей.
private struct GoalKindRow: View {
    let kind: GoalKind
    var bg = T.card
    var body: some View {
        HStack(spacing: 15) {
            GoalPicture(kind: kind)
            VStack(alignment: .leading, spacing: 3) {
                Text(kind.title).font(.app(17, .semibold)).foregroundStyle(.white).lineLimit(1).minimumScaleFactor(0.85)
                Text(kind.subtitle).font(.app(15)).foregroundStyle(T.muted).lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(18).frame(maxWidth: .infinity, alignment: .leading)
        .background(bg).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

private struct GoalDraft: Identifiable {
    let id = UUID()
    let kind: GoalKind
    let existing: InvestGoal?
}

struct GoalsView: View {
    @EnvironmentObject var s: AppStore
    @State private var selected: UUID?
    @State private var editor: GoalDraft?
    @State private var picker = false
    @State private var topUp = false
    @State private var celebration: String?
    @State private var shownProgress = 0.0

    private var total: Double { s.beOverview?.total ?? 0 }
    private var current: InvestGoal? { s.goals.first { $0.id == selected } ?? s.goals.first }
    /// Доходность лежит в общем состоянии: её видит и уже открытая форма цели, и вкладка при повторном входе.
    private var rate: BPortfolioYield? { s.beSelected.flatMap { s.portfolioYields[$0] } }
    private var afterTax: Double { rate?.after_tax_pct ?? 0 }
    /// Запрос доходности завершился. До этого прогноз считался бы без дохода и показывал бы «Отстаёте» там, где клиент успевает.
    private var rateKnown: Bool { s.beSelected.map { s.portfolioYieldChecked.contains($0) } ?? true }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let goal = current {
                    goalStrip
                    screen(goal)
                } else {
                    Text("На что копим?").font(F.h2).padding(.top, 4).padding(.bottom, 2)
                    kindList { editor = GoalDraft(kind: $0, existing: nil) }
                }
            }
            .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, current == nil ? 24 : 110)
        }
        .scrollIndicators(.hidden)
        .overlay(alignment: .bottom) {
            if let goal = current {
                FloatDock {
                    HStack(spacing: 10) {
                        // Вторая кнопка уже первой: длинная подпись главной кнопки помещается в строку и на узком экране.
                        SecondaryButton("Изменить") { editor = GoalDraft(kind: goal.kind, existing: goal) }.frame(width: 124)
                        PrimaryButton(investAction(goal).title) { invest(goal) }
                    }
                }
            }
        }
        .overlay(alignment: .top) {
            if let stage = celebration { banner(stage).transition(.move(edge: .top).combined(with: .opacity)) }
        }
        .sheet(item: $editor) { d in
            GoalEditor(kind: d.kind, existing: d.existing, total: total, afterTax: afterTax,
                       freeShare: freeShare(except: d.existing)) { saved in
                upsert(saved)
            } onDelete: {
                if let id = d.existing?.id { s.goals.removeAll { $0.id == id }; selected = s.goals.first?.id }
            }
            .environmentObject(s)
            .presentationDetents([.large]).presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .sheet(isPresented: $topUp) { TradingAccountFundingView().environmentObject(s) }
        .sheet(isPresented: $picker) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("Новая цель").font(F.h2).padding(.top, 26).padding(.bottom, 2)
                    kindList(bg: T.card2) { kind in
                        picker = false
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { editor = GoalDraft(kind: kind, existing: nil) }
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 20)
            }
            .scrollIndicators(.hidden)
            .fittedSheet(limit: SheetSize.tall).presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .task(id: s.beSelected) {
            // Обычно доходность уже запросил экран портфеля; здесь — если вкладку открыли раньше, чем она пришла.
            if !rateKnown { await s.loadPortfolioYield() }
        }
        .onAppear { animate(); celebrate() }
        .onChange(of: current?.id) { animate(); celebrate() }
        .onChange(of: total) { animate(); celebrate() }
    }

    // MARK: выбор цели

    private func kindList(bg: Color = T.card, _ pick: @escaping (GoalKind) -> Void) -> some View {
        VStack(spacing: 12) {
            ForEach(GoalKind.allCases) { kind in
                Button { pick(kind) } label: { GoalKindRow(kind: kind, bg: bg) }.buttonStyle(PressStyle())
            }
        }
    }

    // MARK: цели

    private var goalStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(s.goals) { g in
                    let on = g.id == current?.id
                    Button { withAnimation(.easeOut(duration: 0.2)) { selected = g.id } } label: {
                        Text(g.title).font(.app(15, .semibold)).lineLimit(1)
                            .foregroundStyle(on ? Color.black : .white)
                            .padding(.horizontal, 16).frame(height: 38)
                            .background(on ? Color.white : T.card).clipShape(Capsule())
                    }
                    .buttonStyle(PressStyle())
                }
                Button { picker = true } label: {
                    Image(systemName: "plus").font(.system(size: 15, weight: .bold)).foregroundStyle(.white)
                        .frame(width: 38, height: 38).background(T.card).clipShape(Circle())
                }
                .buttonStyle(PressStyle()).accessibilityLabel("Новая цель")
            }
        }
        .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)
    }

    @ViewBuilder private func screen(_ g: InvestGoal) -> some View {
        let saved = goalSaved(g, total: total)
        let progress = goalProgress(saved: saved, target: g.target)
        // Срок считаем так же, как в форме: цель, сохранённая с минимальным взносом, не «отстаёт на месяц» сразу после сохранения.
        let left = goalTermMonths(Date(), g.deadline)
        let forecast = goalMonthsToReach(saved: saved, target: g.target, monthly: g.monthly, annualPct: afterTax)
        let onPlan = forecast.map { $0 <= left } ?? false
        hero(g, saved: saved, progress: progress, forecast: forecast, left: left)
        plan(g, saved: saved, forecast: forecast, left: left, onPlan: onPlan)
    }

    private func hero(_ g: InvestGoal, saved: Double, progress: Double, forecast: Int?, left: Int) -> some View {
        let reached = goalStageIndex(progress: progress)
        let stages = g.kind.stages
        return Card(padding: 20, spacing: 18) {
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    Text(g.title).font(.app(17)).foregroundStyle(T.muted).lineLimit(1)
                    Text(rub(saved)).font(.app(34, .bold)).lineLimit(1).minimumScaleFactor(0.7)
                    Text("из \(rub(g.target))").font(.app(17)).foregroundStyle(T.muted).lineLimit(1).minimumScaleFactor(0.8)
                }
                Spacer(minLength: 0)
                GoalPicture(kind: g.kind, width: 100)
            }
            VStack(spacing: 8) {
                HStack(spacing: 6) {
                    ForEach(0..<4, id: \.self) { i in
                        let part = min(1, max(0, shownProgress * 4 - Double(i)))
                        GeometryReader { geo in
                            ZStack(alignment: .leading) {
                                Capsule().fill(T.card2)
                                Capsule().fill(T.yellow).frame(width: geo.size.width * part)
                            }
                        }
                        .frame(height: 8)
                    }
                }
                HStack(spacing: 6) {
                    ForEach(stages.indices, id: \.self) { i in
                        Text(stages[i]).font(.app(13, i == reached ? .semibold : .regular))
                            .foregroundStyle(i <= reached ? .white : T.muted)
                            .lineLimit(1).minimumScaleFactor(0.7).frame(maxWidth: .infinity)
                    }
                }
            }
            VStack(spacing: 0) {
                KVRow(label: "Накоплено", value: pct(progress * 100, progress < 0.1 ? 1 : 0))
                if reached < 4 {
                    KVRow(label: "До этапа «\(stages[reached])»", value: rub(max(0, goalStageAmount(target: g.target, index: reached) - saved)))
                }
                if rateKnown { status(forecast: forecast, left: left) }
            }
        }
    }

    /// Успевает ли клиент к сроку — строкой, как остальные числа карточки.
    private func status(forecast: Int?, left: Int) -> some View {
        let state = GoalStatus(forecast: forecast, left: left)
        return KVRow(label: state.label, value: state.value, valueColor: state.good ? .white : T.orange)
    }

    private func plan(_ g: InvestGoal, saved: Double, forecast: Int?, left: Int, onPlan: Bool) -> some View {
        let needed = goalMonthlyNeeded(saved: saved, target: g.target, months: left, annualPct: afterTax)
        return Card(spacing: 0) {
            Text("План").font(F.h3).padding(.bottom, 4)
            KVRow(label: "Срок", value: capFirst(ruDate(g.deadline, "LLLL yyyy")))
            KVRow(label: "Взнос в месяц", value: rub(g.monthly))
            if rateKnown, !onPlan { KVRow(label: "Нужно в месяц", value: rub(needed), valueColor: T.orange) }
            if let y = rate?.after_tax_pct { KVRow(label: "Доходность после НДФЛ", value: pct(y, 1)) }
            KVRow(label: "Доля портфеля", value: pct(g.sharePct, 0))
            if rateKnown, let forecast, forecast > 0 {
                KVRow(label: "Прогноз", value: capFirst(ruDate(Calendar.current.date(byAdding: .month, value: forecast, to: Date()) ?? Date(), "LLLL yyyy")))
            }
        }
    }

    private func banner(_ stage: String) -> some View {
        HStack(spacing: 12) {
            if let kind = current?.kind { GoalPicture(kind: kind, width: 62) }
            VStack(alignment: .leading, spacing: 1) {
                Text("Этап пройден").font(.app(13)).foregroundStyle(T.muted)
                Text(stage).font(.app(18, .bold))
            }
            Spacer(minLength: 0)
        }
        .foregroundStyle(.white).padding(12).background(T.card2)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .shadow(color: .black.opacity(0.5), radius: 16, y: 6)
        .padding(.horizontal, 16).padding(.top, 8)
    }

    // MARK: действия

    private func upsert(_ goal: InvestGoal) {
        if let i = s.goals.firstIndex(where: { $0.id == goal.id }) { s.goals[i] = goal } else { s.goals.append(goal) }
        selected = goal.id
    }

    private func freeShare(except goal: InvestGoal?) -> Double {
        max(0, 100 - s.goals.filter { $0.id != goal?.id }.reduce(0) { $0 + $1.sharePct })
    }

    private func investAction(_ g: InvestGoal) -> GoalInvest {
        GoalInvest(cash: s.beOverview?.cash ?? 0, months: goalTermMonths(Date(), g.deadline))
    }

    /// Вкладываем свободные деньги счёта на срок цели; без них — пополнение.
    private func invest(_ g: InvestGoal) {
        switch investAction(g) {
        case .invest(_, let request): s.chatDraft = request; s.portfolioTab = "Чат"
        case .topUp: topUp = true
        }
    }

    private func animate() {
        guard let g = current else { return }
        let target = goalProgress(saved: goalSaved(g, total: total), target: g.target)
        shownProgress = 0
        withAnimation(.spring(response: 0.9, dampingFraction: 0.85).delay(0.1)) { shownProgress = target }
    }

    private func celebrate() {
        guard total > 0, let g = current, let i = s.goals.firstIndex(where: { $0.id == g.id }) else { return }
        let reached = goalStageIndex(progress: goalProgress(saved: goalSaved(g, total: total), target: g.target))
        guard reached > g.seenStage else {
            if reached < g.seenStage { s.goals[i].seenStage = reached }
            return
        }
        s.goals[i].seenStage = reached
        let stage = g.kind.stages[reached - 1]
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        withAnimation(.spring(response: 0.45, dampingFraction: 0.8)) { celebration = stage }
        Task {
            try? await Task.sleep(for: .seconds(3))
            withAnimation(.easeOut(duration: 0.25)) { celebration = nil }
        }
    }
}

// MARK: - Настройка цели

private struct GoalEditor: View {
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var s: AppStore
    let existing: InvestGoal?
    /// Срок на момент открытия: если клиент его не менял, дата цели при сохранении остаётся прежней.
    private let openedTerm: Int
    /// Доходность на момент открытия формы; дальше форма берёт свежую из общего состояния.
    let openedAfterTax: Double
    let freeShare: Double
    let onSave: (InvestGoal) -> Void
    let onDelete: () -> Void
    @State private var kind: GoalKind
    @State private var title: String
    /// Сумма, срок, взнос и доля: все связи между ними — в GoalPlan.
    @State private var plan: GoalPlan
    @State private var keyboardUp = false

    init(kind: GoalKind, existing: InvestGoal?, total: Double, afterTax: Double, freeShare: Double,
         onSave: @escaping (InvestGoal) -> Void, onDelete: @escaping () -> Void) {
        self.existing = existing; self.openedAfterTax = afterTax; self.freeShare = freeShare
        self.onSave = onSave; self.onDelete = onDelete
        let opened: GoalPlan
        if let existing {
            opened = GoalPlan(target: existing.target, months: goalTermMonths(Date(), existing.deadline), monthly: existing.monthly,
                              sharePct: existing.sharePct, total: total, annualPct: afterTax)
        } else {
            opened = GoalPlan(target: kind.defaultTarget, months: kind.defaultMonths, sharePct: freeShare, total: total, annualPct: afterTax)
        }
        openedTerm = opened.months
        _kind = State(initialValue: kind)
        _title = State(initialValue: existing?.title ?? kind.title)
        _plan = State(initialValue: opened)
    }

    private var afterTax: Double { s.beSelected.flatMap { s.portfolioYields[$0]?.after_tax_pct } ?? openedAfterTax }
    private var valid: Bool { plan.target >= 1000 && !title.trimmingCharacters(in: .whitespaces).isEmpty }

    var body: some View {
        NavigationStack { form.toolbar(.hidden, for: .navigationBar) }
    }

    private var form: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 20) {
                    Text(existing == nil ? "Новая цель" : "Цель").font(F.h2).padding(.top, 26)
                    summary
                    kinds
                    field("Название") {
                        TextField("", text: $title).font(F.body).submitLabel(.done)
                    }
                    field("Сколько нужно") { MoneyField(value: Binding(get: { plan.target }, set: { plan.setTarget($0) })) }
                    // Бегунок без своего шага: срок, выведенный из взноса, встаёт точно, а при перетаскивании шаг полгода даёт план.
                    slider("Срок", value: goalTermText(plan.months),
                           binding: Binding(get: { Double(plan.months) }, set: { plan.setTerm($0) }),
                           range: Double(GoalPlan.termRange.lowerBound)...Double(GoalPlan.termRange.upperBound), step: nil)
                    field("Взнос в месяц") {
                        MoneyField(value: Binding(get: { plan.monthly }, set: { plan.setMonthly($0) }), onEnd: { plan.finishMonthly() })
                    }
                    if freeShare > 0 {
                        slider("Доля портфеля", value: "\(pct(plan.sharePct, 0)) · \(rub(plan.saved))",
                               binding: Binding(get: { plan.sharePct }, set: { plan.setShare($0) }), range: 0...max(freeShare, 1), step: 5)
                    }
                    if existing != nil {
                        Button(role: .destructive) { onDelete(); dismiss() } label: {
                            Text("Удалить цель").font(.app(16, .semibold)).foregroundStyle(T.red).frame(maxWidth: .infinity).frame(height: 44)
                        }
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 20)
            }
            .scrollDismissesKeyboard(.interactively)
            if !keyboardUp {
                PrimaryButton("Сохранить", disabled: !valid) {
                    plan.finishMonthly()
                    let fresh = Calendar.current.date(byAdding: .month, value: plan.months, to: Date()) ?? Date()
                    let deadline = plan.months == openedTerm ? existing?.deadline ?? fresh : fresh
                    var goal = existing ?? InvestGoal(kind: kind, title: title, target: plan.target, deadline: deadline, monthly: plan.monthly, sharePct: plan.sharePct)
                    goal.kind = kind; goal.title = title.trimmingCharacters(in: .whitespaces); goal.target = plan.target
                    goal.deadline = deadline; goal.monthly = plan.monthly; goal.sharePct = plan.sharePct
                    onSave(goal); dismiss()
                }
                .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 8)
            }
        }
        .foregroundStyle(.white)
        .background(T.card)
        // Доходность портфеля пришла, пока форма открыта: выводимое значение уточняется, заданное клиентом остаётся.
        .onChange(of: afterTax) { plan.setYield(afterTax) }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in keyboardUp = true }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardUp = false }
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Готово") { UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil) }
            }
        }
    }

    /// Карточка итога: иллюстрация цели и дата, к которой она будет достигнута. Дата та же, что в строке «Срок».
    private var summary: some View {
        let date = Calendar.current.date(byAdding: .month, value: plan.months, to: Date()) ?? Date()
        return HStack(spacing: 15) {
            GoalPicture(kind: kind)
            VStack(alignment: .leading, spacing: 3) {
                Text(plan.alreadySaved ? "Уже накоплено" : capFirst(ruDate(date, "LLLL yyyy"))).font(.app(17, .semibold))
                Text(plan.alreadySaved ? "Сумма цели уже есть на счёте"
                     : plan.reachable ? "Накопите через \(goalTermText(plan.months))" : "С таким взносом не успеть")
                    .font(.app(15)).foregroundStyle(plan.alreadySaved || plan.reachable ? T.muted : T.orange)
                    .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .padding(18).frame(maxWidth: .infinity, alignment: .leading)
        .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }

    private var kinds: some View {
        // Выбранный вид цели виден сразу, даже если он в конце ленты.
        ScrollViewReader { proxy in kindChips.onAppear { proxy.scrollTo(kind, anchor: .center) } }
    }

    private var kindChips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(GoalKind.allCases) { k in
                    Button {
                        if title == kind.title { title = k.title }
                        if existing == nil {
                            // Сумму и срок, которые клиент уже поменял, новый вид цели не трогает.
                            let target = plan.target == kind.defaultTarget ? k.defaultTarget : nil
                            let months = plan.months == kind.defaultMonths ? k.defaultMonths : nil
                            if target != nil || months != nil { plan.setDefaults(target: target, months: months) }
                        }
                        kind = k
                    } label: {
                        Text(k.title).font(.app(15, .semibold))
                            .foregroundStyle(k == kind ? Color.black : .white)
                            .padding(.horizontal, 14).frame(height: 36)
                            .background(k == kind ? Color.white : T.card2).clipShape(Capsule())
                    }
                    .buttonStyle(PressStyle())
                    .id(k)
                }
            }
        }
        .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)
    }

    private func field<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(label).font(.app(14)).foregroundStyle(T.muted)
            content().padding(.horizontal, 14).frame(height: 50).background(T.card2)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        }
    }

    private func slider(_ label: String, value: String, binding: Binding<Double>, range: ClosedRange<Double>, step: Double?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(label).font(.app(14)).foregroundStyle(T.muted)
                Spacer()
                Text(value).font(.app(16, .semibold))
            }
            if let step { Slider(value: binding, in: range, step: step).tint(T.yellow) }
            else { Slider(value: binding, in: range).tint(T.yellow) }
        }
    }
}

/// Поле суммы в рублях: при вводе только цифры, после ввода — с разделением разрядов.
private struct MoneyField: View {
    @Binding var value: Double
    /// Клиент закончил ввод: поле потеряло фокус.
    var onEnd: (() -> Void)? = nil
    @State private var text = ""
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: 6) {
            TextField("0", text: $text).keyboardType(.numberPad).font(.app(19, .semibold)).focused($focused)
                .onChange(of: text) { _, new in
                    guard focused else { return }
                    let digits = String(new.filter(\.isNumber).prefix(11))
                    if digits != new { text = digits }
                    value = Double(digits) ?? 0
                }
                .onChange(of: focused) { _, now in
                    text = now ? (value > 0 ? String(Int(value)) : "") : shown
                    if !now { onEnd?() }
                }
            Text("₽").font(.app(19, .semibold)).foregroundStyle(T.muted)
        }
        .onAppear { text = shown }
        .onChange(of: value) { if !focused { text = shown } }
    }

    private var shown: String { value > 0 ? grouped(value) : "" }

    private func grouped(_ number: Double) -> String {
        let f = NumberFormatter()
        f.numberStyle = .decimal; f.groupingSeparator = " "; f.maximumFractionDigits = 0
        return f.string(from: NSNumber(value: number)) ?? ""
    }
}
