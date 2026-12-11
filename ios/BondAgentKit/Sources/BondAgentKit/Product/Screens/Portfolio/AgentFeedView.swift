import SwiftUI

// Вкладка «Мониторинг» в портфеле: что агент заметил и что предлагает. Сделки уходят только после подтверждения клиента.

/// Шапка портфеля: назад, название с профилем, «Мой профиль» и вкладки с подчёркиванием.
struct PortfolioHeader: View {
    let title: String
    /// Вторая строка под заголовком; без неё заголовок стоит один.
    var subtitle: String? = nil
    let tabs: [String]
    @Binding var tab: String
    /// Вкладка с точкой: в ней есть предложения, которые ждут решения.
    var badge: String? = nil
    let onProfile: () -> Void
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(spacing: 4) {
            ZStack {
                VStack(spacing: 1) {
                    Text(title).font(.app(17, .semibold)).lineLimit(1)
                    if let subtitle { Text(subtitle).font(.app(13)).lineLimit(1) }
                }
                .padding(.horizontal, 60)
                HStack(spacing: 0) {
                    Button { dismiss() } label: {
                        Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).frame(width: 44, height: 44, alignment: .leading)
                    }.accessibilityLabel("Назад")
                    Spacer()
                    Button(action: onProfile) {
                        Image(systemName: "person.crop.circle").font(.system(size: 22, weight: .medium)).frame(width: 44, height: 44, alignment: .trailing)
                    }.accessibilityLabel("Мой профиль")
                }
            }
            .padding(.horizontal, 16)
            ScrollViewReader { reader in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 26) {
                        ForEach(tabs, id: \.self) { t in
                            Button { withAnimation(.easeOut(duration: 0.15)) { tab = t } } label: {
                                VStack(spacing: 9) {
                                    HStack(spacing: 5) {
                                        Text(t).font(.app(16)).opacity(tab == t ? 1 : 0.62)
                                        if badge == t { Circle().fill(T.yellow).frame(width: 7, height: 7) }
                                    }
                                    Rectangle().fill(tab == t ? Color.white : Color.clear).frame(height: 2)
                                }
                                .fixedSize()
                            }
                            .accessibilityAddTraits(tab == t ? .isSelected : [])
                            .id(t)
                        }
                    }
                    .padding(.horizontal, 16)
                }
                .onChange(of: tab, initial: true) { _, selected in
                    reader.scrollTo(selected, anchor: .center)
                }
            }
        }
        .buttonStyle(.plain)
        .foregroundStyle(.white)
        .background(Color.black.ignoresSafeArea(edges: .top))
    }
}

// MARK: - Мониторинг

/// Знак раздела справа от главного ответа: белый значок без подложки.
/// У «Мониторинга» это глаз — агент наблюдает за счётом; у экрана уведомлений — колокольчик.
struct MonitoringGlyph: View {
    enum Sign: String { case eye = "eye.fill", bell = "bell.fill" }
    var sign: Sign = .eye
    /// Высота места под знак: та же, что у калькулятора «Налогов».
    var height: CGFloat = 48

    var body: some View {
        Image(systemName: sign.rawValue).font(.system(size: height * 0.62, weight: .semibold)).foregroundStyle(.white)
            .frame(height: height)
            .accessibilityHidden(true)
    }
}

/// Вкладка «Мониторинг»: один ответ сверху — нужно ли клиенту что-то решить, и какая часть счёта затронута.
/// Ниже предложения, сигналы и напоминания строками. Сделки агент только готовит: заявки уходят после подтверждения клиента.
struct MonitoringView: View {
    @EnvironmentObject var s: AppStore
    @State private var opened: BAgentEvent?
    @State private var history = false
    @State private var checking = false
    @State private var allWatch = false
    @State private var allNotices = false
    @State private var allNews = false

    // Цвета долей — из общей палитры структуры: ждут решения, под наблюдением, без замечаний.
    private static let decisionColor = ProposalSummary.color(1)
    private static let watchColor = ProposalSummary.color(5)
    private static let clearColor = ProposalSummary.color(3)

    var body: some View {
        let board = MonitoringBoard(s.beFeed, held: s.beOverview.map { Set($0.positions.compactMap(\.name)) })
        let news = NewsArchive.events(s.beNewsArchive, positions: s.beOverview?.positions ?? [], shown: board.decisions + board.watch)
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let problem {
                    // Ленту не удалось прочитать ни разу: причина и повтор вместо вечной загрузки.
                    Card(spacing: 12) {
                        Text("Не удалось загрузить события").font(F.h3)
                        Text(problem).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                        CardButton("Повторить") { Task { await s.beLoadFeed(reconnect: true) } }
                    }
                } else {
                    hero(board)
                }
                ForEach(board.decisions) { event in
                    DecisionCard(event: event, busy: s.beFeedBusy == event.id, onOpen: { opened = event },
                                 onDismiss: { s.beDismissEvent(event.id) })
                        .disabled(s.beFeedBusy != nil)
                }
                if !board.watch.isEmpty { list("Под наблюдением", board.watch, all: $allWatch) }
                if !board.notices.isEmpty { list("Напоминания", board.notices, all: $allNotices) }
                // Что радар уже разобрал: публикации об эмитентах по дням, свежие сверху.
                if !news.isEmpty {
                    list("Новости эмитентов", news, all: $allNews, caption: NewsArchive.caption(s.beNewsArchive)) { NewsArchive.subtitle($0) }
                }
                Card(spacing: 16) {
                    Button { check() } label: {
                        ServiceRow(icon: "arrow.clockwise", title: checking ? "Проверяем счёт" : "Проверить сейчас",
                                   sub: "Внеочередная проверка счёта", action: true, busy: checking)
                    }
                    Button { s.open(.monitoringSettings) } label: {
                        ServiceRow(icon: "bell.fill", title: "Уведомления агента", sub: "О чём сообщать и когда")
                    }
                    if !board.history.isEmpty {
                        Button { history = true } label: {
                            let n = board.history.count
                            ServiceRow(icon: "clock.arrow.circlepath", title: "История решений",
                                       sub: "\(n) \(plural(n, ["решение", "решения", "решений"]))")
                        }
                    }
                }
                .buttonStyle(PressStyle())
            }
            .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .refreshable {
            async let archive: Void = s.beLoadNewsArchive()
            await s.beCheckAgent()
            await archive
        }
        .task { await s.beLoadFeed() }
        .task { await s.beLoadNewsArchive() }
        // Связь восстановилась, пока экран открыт: дочитываем ленту сами.
        .onChange(of: s.beOnline) { _, online in
            if online, !s.beFeedLoaded { Task { await s.beLoadFeed() } }
        }
        .sheet(item: $opened) { event in
            // Шторка открывается по высоте содержимого; предложение, которое выше экрана, прокручивается внутри неё.
            SignalDetail(id: event.id, fallback: event, onClose: { opened = nil }) { text in
                opened = nil
                s.portfolioTab = "Чат"
                // Разбор публикации уходит сразу: в черновике ссылка стояла бы разметкой.
                if event.status == NewsArchive.status { s.chatSend(text) } else { s.chatDraft = text }
            }
            .fittedSheet(limit: SheetSize.tall).environmentObject(s).presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .sheet(isPresented: $history) {
            MonitoringHistory(events: board.history) { history = false }
                .fittedSheet(limit: SheetSize.tall).presentationBackground(T.card).presentationDragIndicator(.visible)
        }
    }

    /// Главный ответ: сколько решений ждёт клиента, под ним полоса — сколько бумаг счёта затронуто.
    private func hero(_ board: MonitoringBoard) -> some View {
        let positions = s.beOverview?.positions ?? []
        let coverage = MonitoringCoverage(board: board, positions: positions.map { ($0.title, $0.value) })
        let answer = s.beFeedLoaded ? board.answer(papers: positions.count) : ("Загружаем", "Собираем события по счёту")
        // Полоса нужна, когда делит счёт хотя бы на две части: одна доля ничего не сообщает.
        let all: [(String, Int, Color)] = [("Ждут решения", coverage.decisions, Self.decisionColor),
                                           ("Под наблюдением", coverage.watch, Self.watchColor),
                                           ("Без замечаний", coverage.clear, Self.clearColor)]
        let shown = all.filter { $0.1 > 0 }
        let parts = shown.count < 2 || !s.beFeedLoaded ? [] : shown.map {
            AnswerSection<MonitoringGlyph>.Part(label: $0.0, value: MonitoringCoverage.papers($0.1), weight: Double($0.1), color: $0.2)
        }
        return Card(padding: 20, spacing: 18) {
            AnswerSection(title: checking ? "Проверяем счёт" : MonitoringText.caption(checkedAt: s.beFeedCheckedAt),
                          answer: answer.0, caption: answer.1, parts: parts) { MonitoringGlyph(height: 48) }
        }
        .accessibilityElement(children: .combine)
    }

    /// Блок строк: три сверху, остальные по «Показать все». caption — строка под заголовком, когда ей есть что сообщить.
    private func list(_ title: String, _ events: [BAgentEvent], all: Binding<Bool>, caption: String = "",
                      sub: @escaping (BAgentEvent) -> String = { MonitoringText.subtitle($0) }) -> some View {
        Card(spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(F.h3)
                if !caption.isEmpty { Text(caption).font(.app(14)).foregroundStyle(T.muted) }
            }
            ForEach(all.wrappedValue ? events : Array(events.prefix(3))) { event in
                Button { opened = event } label: {
                    EventRow(event: event, sub: sub(event))
                }.buttonStyle(PressStyle())
            }
            if events.count > 3 {
                ShowAllButton(expanded: all.wrappedValue) { withAnimation(.easeInOut(duration: 0.25)) { all.wrappedValue.toggle() } }
            }
        }
    }

    /// Почему на экране нет ленты: сервер не ответил или связи нет с запуска. nil — лента есть или ещё читается.
    private var problem: String? {
        guard !s.beFeedLoaded else { return nil }
        if let error = s.beFeedError { return error }
        if case .offline(let reason) = s.beState { return reason }
        return nil
    }

    private func check() {
        guard !checking else { return }
        checking = true
        Task {
            if !(await s.beCheckAgent()) { s.showToast("Не удалось проверить счёт. Попробуйте ещё раз.") }
            checking = false
        }
    }
}

/// Знак события: логотип бумаги, а у события без бумаги — белая иконка в сером круге.
private struct EventMark: View {
    let event: BAgentEvent
    var size: CGFloat = 44

    var body: some View {
        let legs = (event.actions ?? []).filter { $0.name != nil }
        let papers = (event.instruments ?? []).filter { $0.name != nil }
        // Логотип — только у события об одной бумаге. У «Свободно 100 000 ₽» с пятью выпусками стоял логотип
        // первого из них (ручной тест 3 декабря 2026: ВЭБ у свободных денег).
        let cash = event.kind == "cash"
        if !cash, let paper = papers.first, Set(papers.compactMap(\.name)).count == 1 {
            BondLogo(logo: paper.logo, color: paper.logo_color, name: paper.name ?? "", size: size)
        } else if !cash, papers.isEmpty, let leg = legs.first, Set(legs.compactMap(\.name)).count == 1 {
            BondLogo(logo: leg.logo, color: leg.logo_color, name: leg.name ?? "", size: size)
        } else {
            Image(systemName: MonitoringText.icon(event)).font(.system(size: size * 0.41, weight: .bold)).foregroundStyle(.white)
                .frame(width: size, height: size).background(Circle().fill(T.card2))
                .accessibilityHidden(true)
        }
    }
}

/// Строка события в списке: знак, заголовок, подпись и стрелка.
private struct EventRow: View {
    let event: BAgentEvent
    let sub: String
    var bold = false
    var chevron = true

    var body: some View {
        HStack(spacing: 16) {
            EventMark(event: event)
            VStack(alignment: .leading, spacing: 2) {
                Text(event.title ?? MonitoringText.tag(event)).font(.app(17, bold ? .semibold : .regular))
                    .multilineTextAlignment(.leading).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                Text(sub).font(.app(14)).foregroundStyle(T.muted).lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if chevron { Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted) }
        }
        .foregroundStyle(.white).contentShape(Rectangle())
    }
}

/// Служебная строка раздела: иконка в сером круге, название, подпись и стрелка; во время работы — индикатор.
struct ServiceRow: View {
    let icon: String
    let title: String
    let sub: String
    /// Действие на месте, а не переход: стрелки нет, во время работы крутится индикатор.
    var action = false
    var busy = false

    var body: some View {
        HStack(spacing: 0) {
            IconRow(icon: icon, color: T.card2, title: title, sub: sub)
            if busy { ProgressView().tint(T.muted) }
            else if !action { Image(systemName: "chevron.right").font(.system(size: 14, weight: .semibold)).foregroundStyle(T.muted) }
        }
        .foregroundStyle(.white).contentShape(Rectangle())
    }
}

/// Предложение, которое ждёт решения: что случилось, что предлагает агент и две кнопки.
private struct DecisionCard: View {
    let event: BAgentEvent
    let busy: Bool
    let onOpen: () -> Void
    let onDismiss: () -> Void

    var body: some View {
        Card(padding: 20, spacing: 16) {
            Button(action: onOpen) {
                VStack(alignment: .leading, spacing: 14) {
                    EventRow(event: event, sub: MonitoringText.subtitle(event), bold: true, chevron: false)
                    let legs = MonitoringText.legs(event)
                    if !legs.isEmpty || event.status != "new" {
                        VStack(spacing: 8) {
                            ForEach(Array(legs.enumerated()), id: \.offset) { _, leg in
                                HStack(spacing: 8) {
                                    Text(leg.label).font(.app(15)).lineLimit(1)
                                    Spacer(minLength: 8)
                                    Text(leg.value).font(.app(15, .semibold)).lineLimit(1)
                                }
                            }
                            if event.status != "new" {
                                Text(MonitoringText.outcome(event)).font(.app(15)).foregroundStyle(T.orange)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                        .foregroundStyle(.white)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(PressStyle())
            HStack(spacing: 8) {
                CardButton("Отклонить", action: onDismiss)
                CardButton(busy ? "Отправляем…" : "Посмотреть", primary: true, action: onOpen).disabled(busy)
            }
        }
    }
}

/// Карточка сигнала: что случилось, какие бумаги затронуты и что предлагает агент.
/// Одна и та же в шторке раздела и на экране, который открывает пуш.
struct SignalDetail: View {
    let id: String
    /// Событие на момент открытия: показываем его, пока в ленте нет более свежего с тем же номером.
    let fallback: BAgentEvent
    /// Идёт пересчёт предложения по свежим ценам.
    var refreshing = false
    let onClose: () -> Void
    /// Клиент просит агента о действии: текст уходит черновиком в чат.
    let onDraft: (String) -> Void
    @EnvironmentObject var s: AppStore
    @Environment(\.sheetMeasuring) private var measuring
    @Environment(\.openURL) private var openURL
    @State private var confirm = false

    private var event: BAgentEvent { s.beFeed.first { $0.id == id } ?? fallback }
    private var busy: Bool { s.beFeedBusy == id }

    var body: some View {
        let e = event, actions = e.actions ?? []
        let papers = actions.isEmpty ? (e.instruments ?? []).filter { $0.name != nil } : []
        let facts = e.facts ?? []
        VStack(spacing: 0) {
            scrolled {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 6) {
                        // У публикации из архива время выхода известно не всегда: показываем день.
                        let stamp = e.status == NewsArchive.status ? MonitoringText.day(e.created_at) : MonitoringText.when(e.created_at)
                        Text([MonitoringText.tag(e), stamp].filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.app(14)).foregroundStyle(T.muted)
                        // Биржевой заголовок из архива бывает на десять строк: показываем начало, целиком он в источнике.
                        Text(e.title ?? "Событие").font(F.h2).lineLimit(e.status == NewsArchive.status ? 4 : nil)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.top, 30)
                    if !facts.isEmpty {
                        // Факты события строками «что — сколько»: тот же смысл, что в тексте, без абзаца, кодов бумаг и адресов.
                        Card(padding: 16, spacing: 0, bg: T.card2) {
                            ForEach(Array(facts.enumerated()), id: \.offset) { i, row in
                                if i > 0 { Divider2() }
                                HStack(alignment: .firstTextBaseline, spacing: 12) {
                                    Text(row.label).font(.app(15)).foregroundStyle(T.muted)
                                    Spacer(minLength: 8)
                                    Text(row.value).font(.app(15, .semibold)).multilineTextAlignment(.trailing)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .padding(.vertical, 11)
                            }
                        }
                    } else if let text = e.text, !text.isEmpty {
                        // Рядом со строками бумаг пояснение мельче, как в остальных шторках; одно — обычным текстом.
                        // Знак рубля не отрывается от суммы при переносе строки.
                        Text(text.replacingOccurrences(of: " ₽", with: "\u{00A0}₽"))
                            .font(actions.isEmpty && papers.isEmpty ? F.body : F.sm).foregroundStyle(T.muted).lineSpacing(2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !papers.isEmpty {
                        Card(padding: 16, spacing: 14, bg: T.card2) {
                            ForEach(Array(papers.enumerated()), id: \.offset) { _, paper in
                                // Сколько этой бумаги на счёте и сколько она стоит.
                                let held = s.beOverview?.positions.first { $0.title == paper.name }
                                BondLine(name: paper.name ?? "Облигация", logo: paper.logo, logoColor: paper.logo_color,
                                         sub: held?.quantityText ?? "", top: held.map { rub($0.value) } ?? "")
                            }
                        }
                    }
                    if !actions.isEmpty {
                        Card(padding: 16, spacing: 14, bg: T.card2) {
                            ForEach(Array(actions.enumerated()), id: \.offset) { _, a in
                                BondLine(name: a.name ?? "Облигация", logo: a.logo, logoColor: a.logo_color,
                                         sub: "\(a.side == "sell" ? "Продать" : "Купить") · \(Int(a.quantity ?? 0)) шт",
                                         top: rub(a.amount_rub ?? 0),
                                         bottom: a.status == "submitted" ? "отправлена" : a.status == "failed" ? (a.message ?? "не отправлена") : "",
                                         bottomColor: a.status == "failed" ? T.orange : T.muted)
                            }
                            // Итог стороны нужен, когда в ней несколько сделок: у одной сумма уже стоит в её строке.
                            let totals: [(String, String)] = [
                                actions.filter { $0.side == "sell" }.count > 1 ? ("Продажа", rub(e.total_sell_rub ?? 0)) : nil,
                                actions.filter { $0.side == "buy" }.count > 1 ? ("Покупка", rub(e.total_buy_rub ?? 0)) : nil,
                                MonitoringText.outcome(e).isEmpty ? nil : ("Статус", MonitoringText.outcome(e)),
                            ].compactMap { $0 }
                            if !totals.isEmpty {
                                Divider2()
                                ForEach(Array(totals.enumerated()), id: \.offset) { _, row in
                                    HStack(spacing: 8) {
                                        Text(row.0).font(.app(15)).foregroundStyle(T.muted)
                                        Spacer(minLength: 8)
                                        Text(row.1).font(.app(15, .semibold)).multilineTextAlignment(.trailing)
                                    }
                                }
                            }
                        }
                        if refreshing { Text("Обновляем цены предложения").font(F.xs).foregroundStyle(T.muted) }
                    }
                    if let link = MonitoringText.sourceLink(e) {
                        CardButton("Открыть источник") { openURL(link) }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 16)
            }
            // У скрытой копии, по которой шторка измеряет высоту, кнопок сделки нет: только их место.
            Group { if measuring { Color.clear.frame(height: buttonsHeight(e)) } else { buttons(e) } }
                .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 12)
        }
        .foregroundStyle(.white)
        .sheet(isPresented: $confirm) {
            let sells = actions.filter { $0.side == "sell" }, buys = actions.filter { $0.side == "buy" }
            ConfirmSheet(title: "Подтвердите сделки",
                         rows: [sells.isEmpty ? nil : ("Продажа", "\(sells.count) \(plural(sells.count, ["бумага", "бумаги", "бумаг"])) · \(rub(e.total_sell_rub ?? 0))"),
                                buys.isEmpty ? nil : ("Покупка", "\(buys.count) \(plural(buys.count, ["бумага", "бумаги", "бумаг"])) · \(rub(e.total_buy_rub ?? 0))"),
                                ("Счёт", s.beAccounts.first { $0.id == s.beSelected }?.name ?? "T-Bonds")].compactMap { $0 }) {
                confirm = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.beConfirmEvent(e.id) }
            }
            .environmentObject(s)
            .confirmationSheet(rows: (sells.isEmpty ? 0 : 1) + (buys.isEmpty ? 0 : 1) + 1).presentationBackground(T.card)
        }
    }

    /// Скрытая копия отдаёт шторке естественную высоту; на экране содержимое выше шторки прокручивается.
    @ViewBuilder private func scrolled<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        if measuring { content() } else { ScrollView { content() }.scrollIndicators(.hidden).scrollBounceBehavior(.basedOnSize) }
    }

    /// Высота блока кнопок: один ряд или три кнопки над главной у сигнала риска.
    private func buttonsHeight(_ e: BAgentEvent) -> CGFloat {
        !e.waits && e.status == "info" && MonitoringBoard.riskKinds.contains(e.kind ?? "") && held(e.instruments?.first?.name) ? 112 : 56
    }

    /// Сократить или заменить можно только то, что ещё на счёте: сигнал мог прийти до продажи бумаги.
    /// Пока портфель не загружен, считаем бумагу на месте.
    private func held(_ name: String?) -> Bool {
        guard let name else { return false }
        guard let positions = s.beOverview?.positions else { return true }
        return positions.contains { $0.name == name }
    }

    /// Кнопки зависят от того, что это за событие: предложение со сделками, ранний сигнал или напоминание.
    @ViewBuilder private func buttons(_ e: BAgentEvent) -> some View {
        let name = e.instruments?.first?.name
        if e.waits {
            HStack(spacing: 10) {
                SecondaryButton("Отклонить") { s.beDismissEvent(e.id); onClose() }
                PrimaryButton(busy ? "Отправляем…" : e.status == "new" ? "Подтвердить" : "Повторить", disabled: busy || refreshing || s.beFeedBusy != nil) { confirm = true }
            }
        } else if e.status == "info", MonitoringBoard.riskKinds.contains(e.kind ?? ""), let name, held(name) {
            // Ранний сигнал и новость сделок не готовят: клиент выбирает, что делать с бумагой.
            VStack(spacing: 8) {
                HStack(spacing: 8) {
                    CardButton("Держать") { s.beDismissEvent(e.id); onClose() }
                    CardButton("Сократить") { onDraft("Продай половину \(name)") }
                    CardButton("Заменить") { onDraft("Подбери облигации вместо \(name) с похожим сроком") }
                }
                PrimaryButton("Разобрать с агентом") {
                    onDraft("Разбери риск по \(name): что произошло, что с рейтингом и новостями эмитента")
                }
            }
        } else if e.status == NewsArchive.status {
            // Публикация из архива: её нельзя скрыть или отклонить, можно закрыть или спросить агента.
            HStack(spacing: 10) {
                SecondaryButton("Понятно", action: onClose)
                PrimaryButton("Спросить агента") { onDraft(NewsArchive.question(e)) }
            }
        } else if e.status == "info" {
            HStack(spacing: 10) {
                SecondaryButton("Скрыть") { s.beDismissEvent(e.id); onClose() }
                PrimaryButton("Спросить агента") { onDraft("Расскажи подробнее: \(e.title ?? MonitoringText.tag(e))") }
            }
        } else {
            PrimaryButton("Понятно", action: onClose)
        }
    }
}

/// История решений клиента: что подтверждено, что отклонено.
private struct MonitoringHistory: View {
    let events: [BAgentEvent]
    let onClose: () -> Void
    @Environment(\.sheetMeasuring) private var measuring

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("История решений").font(F.h2).padding(.top, 34).padding(.bottom, 16)
            scrolled {
                Card(padding: 16, spacing: 14, bg: T.card2) {
                    ForEach(Array(events.enumerated()), id: \.element.id) { i, e in
                        if i > 0 { Divider2() }
                        HStack(alignment: .top, spacing: 12) {
                            EventMark(event: e, size: 40)
                            VStack(alignment: .leading, spacing: 3) {
                                Text(e.title ?? MonitoringText.tag(e)).font(.app(16, .semibold)).fixedSize(horizontal: false, vertical: true)
                                let summary = MonitoringText.summary(e)
                                if !summary.isEmpty { Text(summary).font(.app(13)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true) }
                                Text([MonitoringText.outcome(e), MonitoringText.when(e.created_at)].filter { !$0.isEmpty }.joined(separator: " · "))
                                    .font(.app(13)).foregroundStyle(T.muted)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }
            PrimaryButton("Понятно", action: onClose).padding(.top, 16)
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 16).padding(.bottom, 12)
    }

    /// Скрытая копия отдаёт шторке естественную высоту; на экране длинный список прокручивается.
    @ViewBuilder private func scrolled<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        if measuring { content() } else { ScrollView { content() }.scrollIndicators(.hidden).scrollBounceBehavior(.basedOnSize) }
    }
}

/// Экран, который открывает пуш. Показывает сигнал, а если агент подготовил по нему сделки — само предложение:
/// клиент подтверждает его здесь же. Цены предложения пересчитываются при открытии.
struct MonitoringAlertView: View {
    /// Пуш пришёл по событию, которого уже нет: предложение подтверждено, отклонено или выбран другой счёт.
    private static let gone = "Событие уже неактуально или относится к другому счёту."
    let id: String
    @EnvironmentObject private var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var alert: BAgentEvent?
    @State private var error: String?
    @State private var refreshing = false

    var body: some View {
        VStack(spacing: 0) {
            HeroBack().frame(maxWidth: .infinity, alignment: .leading)
            if let alert {
                // Тот же факт, по которому пришёл пуш, но уже со сделками: подтверждать нужно его.
                let shown = MonitoringBoard.shown(for: alert, in: s.beFeed)
                SignalDetail(id: shown.id, fallback: shown, refreshing: refreshing, onClose: { dismiss() }) { text in
                    s.chatDraft = text; s.openAgentChat()
                }
            } else if let error {
                Note(text: error, icon: "exclamationmark.circle", color: T.orange).padding(.horizontal, 16)
                Spacer()
            } else {
                ProgressView("Загружаем событие…").tint(T.yellow).frame(maxHeight: .infinity)
            }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .task(id: id) {
            alert = nil
            error = nil
            do {
                alert = try await s.call(contextBound: false) { try await $0.monitoringAlert(id) }
                if alert == nil { error = Self.gone }
            }
            catch is CancellationError { return }
            catch BackendError.http(404, _) { error = Self.gone; return }
            catch { self.error = "Не удалось открыть событие. Проверьте подключение и аккаунт."; return }
            // Предложение считалось раньше, чем клиент открыл пуш: сверяем счёт заново, цены и состав будут свежими.
            refreshing = true
            await s.beCheckAgent()
            refreshing = false
        }
    }
}
