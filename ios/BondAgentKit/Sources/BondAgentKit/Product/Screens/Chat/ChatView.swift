import SwiftUI
import UIKit
import PhotosUI
import QuickLook
import UniformTypeIdentifiers

// Чат с агентом в стиле чата поддержки Т-Инвестиций: шапка с аватаром, серые пузыри с подписью
// и временем, синие ответы клиента с галочками, варианты ответов в рамках справа, скрепка и поле ввода.
// Сверх этого — то, чего нет в поддержке: шаги агента, таблицы, заявка на подтверждение,
// корзина облигаций с подтверждением одним нажатием, решения по портфелю и отметка «посчитано ядром».

private let bubbleBG = Color(hex: 0x262628)

struct QuickReply: Identifiable {
    let id = UUID()
    let title: String
    let run: () -> Void
}

struct ChatContextAction: Equatable {
    let title: String
    let prompt: String
    /// Текст не отправляется сразу, а встаёт в поле ввода: клиент допишет его сам.
    var draft = false
}

/// Продолжения для явного незавершённого сценария. Они не совершают сделку:
/// текст снова уходит агенту, а подготовленная заявка всё равно требует кнопки подтверждения.
func chatContextActions(_ messages: [ChatMsg]) -> [ChatContextAction] {
    guard let answer = messages.last(where: { !$0.me })?.text.lowercased() else { return [] }
    let recent = messages.suffix(4).map(\.text).joined(separator: " ").lowercased()
    let sale = recent.contains("прода") || recent.contains("продаж")
    guard sale else { return [] }

    if answer.contains("не удалось") || answer.contains("ошибк") || answer.contains("не проверил источник данных") {
        return [
            ChatContextAction(title: "Повторить котировки", prompt: "Повтори получение котировок по выпускам моего портфеля и продолжи подготовку продажи"),
            ChatContextAction(title: "Пока не готовить", prompt: "Остановись, ничего не готовь"),
        ]
    }
    if answer.contains("что продавать") || answer.contains("какие выпуски") {
        return [
            ChatContextAction(title: "Продать всё", prompt: "Продай все облигации из моего портфеля"),
            ChatContextAction(title: "Выбрать выпуски", prompt: "Покажи выпуски в моём портфеле, чтобы выбрать, что продать"),
        ]
    }
    if answer.contains("котиров") || answer.contains("заявк") || answer.contains("подтверж") {
        return [
            ChatContextAction(title: "Показать котировки", prompt: "Покажи текущие котировки по всем выпускам перед продажей"),
            ChatContextAction(
                title: "Подготовить продажу",
                prompt: "Подготовь лимитные заявки на продажу всех облигаций из моего портфеля по текущим ценам спроса. Перед отправкой покажи параметры каждой заявки"
            ),
        ]
    }
    return []
}

// MARK: - Пузыри

private struct MessageCopyMenu: ViewModifier {
    let text: String

    func body(content: Content) -> some View {
        content
            .contextMenu {
                Button {
                    UIPasteboard.general.string = text
                } label: {
                    Label("Скопировать", systemImage: "doc.on.doc")
                }
            }
            .accessibilityAction(named: "Скопировать") {
                UIPasteboard.general.string = text
            }
    }
}

struct AgentBubble: View {
    @EnvironmentObject var s: AppStore
    let m: ChatMsg
    let labeled: Bool
    /// Карточка под сообщением уже не ждёт кнопки: корзину отправили или отменили, заявку обработали.
    private var decided: Bool {
        if let id = m.basket, let status = s.beBaskets[id]?.status { return status != "pending" }
        if let id = m.order, let o = s.beOrder, o.request_id == id { return o.status != "pending" }
        return false
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if labeled { Text("T-Bonds").font(.app(13, .semibold)).foregroundStyle(T.blue) }
            if let t = m.title { Text(t).font(.app(17, .semibold)).fixedSize(horizontal: false, vertical: true) }
            let tail = m.link == nil
            MarkdownMessage(source: ChatText.shown(m.text, decided: decided), hideTables: m.table != nil || m.basket != nil,
                            tail: tail ? BubbleTail.time : nil).equatable()
            if let l = m.link {
                Button { s.chatLink(l) } label: { Text(l.label).font(.app(17)).foregroundStyle(T.blue) }
                    .buttonStyle(.plain).padding(.top, 4).padding(.trailing, 48)
            }
        }
        .padding(.horizontal, 11).padding(.vertical, 9)
        .overlay(alignment: .bottomTrailing) {
            Text(m.shownTime).font(.app(12)).foregroundStyle(T.muted).padding(.trailing, 11).padding(.bottom, 9)
        }
        .background(bubbleBG)
        .clipShape(RoundedRectangle(cornerRadius: 17, style: .continuous))
        .modifier(MessageCopyMenu(text: [m.title, m.text].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "\n\n")))
    }
}

struct ClientBubble: View {
    let m: ChatMsg
    let read: Bool
    var body: some View {
        MarkdownMessage(source: m.text, tail: BubbleTail.timeAndChecks).equatable()
            .foregroundStyle(.white)
            .padding(.horizontal, 11).padding(.vertical, 9)
            .overlay(alignment: .bottomTrailing) {
                HStack(spacing: 5) {
                    Text(m.shownTime).font(.app(12))
                    HStack(spacing: -6) {
                        Image(systemName: "checkmark")
                        if read { Image(systemName: "checkmark") }
                    }
                    .font(.system(size: 9, weight: .bold))
                }
                .foregroundStyle(Color.white.opacity(0.75)).padding(.trailing, 11).padding(.bottom, 9)
            }
            .background(T.blue)
            .clipShape(RoundedRectangle(cornerRadius: 17, style: .continuous))
            .modifier(MessageCopyMenu(text: m.text))
    }
}

private struct AttachmentBubble: View {
    let file: BChatAttachment
    let time: String
    let uploading: Bool
    let opening: Bool
    let error: String?

    private var detail: String {
        if opening { return "Открываем файл…" }
        if uploading { return "Обрабатываем файл…" }
        if file.document_id.isEmpty { return error ?? "Не удалось прикрепить файл" }
        return ByteCountFormatter.string(fromByteCount: Int64(file.size_bytes), countStyle: .file)
    }

    var body: some View {
        HStack(spacing: 10) {
            Group {
                if uploading || opening {
                    ProgressView().tint(.white)
                } else {
                    Image(systemName: file.mime_type.hasPrefix("image/") ? "photo" : "doc.fill").font(.app(19))
                }
            }
            .foregroundStyle(T.blue)
            .frame(width: 38, height: 38)
            .background(T.card2, in: RoundedRectangle(cornerRadius: 9))
            VStack(alignment: .leading, spacing: 4) {
                Text(file.filename).font(F.bodyB).lineLimit(2)
                Text(detail).font(F.sm)
                    .foregroundStyle(!uploading && file.document_id.isEmpty ? T.orange : T.muted)
            }
            Text(time).font(F.xs).foregroundStyle(T.muted)
                .frame(maxHeight: .infinity, alignment: .bottom)
        }
        .padding(11)
        .fixedSize(horizontal: false, vertical: true)
        .background(T.card, in: RoundedRectangle(cornerRadius: 17))
        .accessibilityElement(children: .combine)
        .modifier(MessageCopyMenu(text: file.filename))
    }
}

private struct AttachmentPreview: Identifiable {
    let url: URL
    var id: URL { url }
}

private struct AttachmentQuickLook: UIViewControllerRepresentable {
    let url: URL

    final class Source: NSObject, QLPreviewControllerDataSource {
        let url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> any QLPreviewItem {
            url as NSURL
        }
    }

    func makeCoordinator() -> Source { Source(url: url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let controller = QLPreviewController()
        controller.dataSource = context.coordinator
        return controller
    }

    func updateUIViewController(_ controller: QLPreviewController, context: Context) {}
}

/// Полоса «Новые сообщения» во всю ширину.
struct ChatBand: View {
    let text: String
    var body: some View {
        Text(text).font(.app(13, .semibold)).foregroundStyle(T.muted)
            .frame(maxWidth: .infinity).frame(height: 26).background(Color(hex: 0x1C1C1E))
            .padding(.horizontal, -10)
    }
}

// MARK: - Чат

struct ChatView: View {
    @EnvironmentObject var s: AppStore
    /// Вкладка «Чат» внутри обзора портфеля: шапку даёт сам обзор.
    var embedded = false
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var importing = false
    @State private var pickingPhotos = false
    @State private var photos: [PhotosPickerItem] = []
    @State private var attachmentPreview: AttachmentPreview?
    @State private var previewResource: URL?
    @State private var previewLoading: UUID?
    @State private var scrollFollow = ChatScrollFollow()
    @State private var visibleMessages = 30
    @State private var focus = false
    @State private var field = ChatFieldLink()

    var body: some View {
        VStack(spacing: 0) {
            if !embedded { header }
            ScrollViewReader { proxy in
                ScrollView {
                    // Keep variable-height trade cards in a stable layout while new text arrives.
                    // Older history is available in pages so opening a long conversation stays cheap.
                    VStack(alignment: .leading, spacing: 4) {
                        let msgs = s.chat
                        let lastAgent = msgs.lastIndex { !$0.me } ?? -1
                        let pendingIDs = Set(s.pending.map(\.id))
                        let firstNew = msgs.firstIndex { m in m.pid.map(pendingIDs.contains) ?? false }
                        let lastInstruction = msgs.last { !$0.me && $0.instruction != nil }?.id
                        Color.clear.frame(height: 6).id("latest-message-edge")
                        if !s.beBusy && !text.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/") {
                            // Варианты ответа — как в чате поддержки: кнопки по ширине текста, прижаты к правому краю.
                            TrailingFlow(spacing: 10) {
                                ForEach(replies) { q in
                                    Button { withAnimation(.easeOut(duration: 0.2)) { q.run() } } label: {
                                        Text(q.title).font(.app(16)).foregroundStyle(.white).lineLimit(1)
                                            .padding(.horizontal, 12).padding(.vertical, 9)
                                            .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(Color(hex: 0x48484A), lineWidth: 1.5))
                                            .contentShape(Rectangle())
                                    }.buttonStyle(PressStyle())
                                }
                            }
                            .padding(.leading, 8).padding(.top, 14)
                            .scaleEffect(x: 1, y: -1)
                        }
                        if s.beBusy, s.beStreamStartedAt != nil {
                            row(avatar: true) {
                                if s.beStreamText.isEmpty { TypingBubble(status: s.beStreamStatus) }
                                else { AgentBubble(m: ChatMsg(me: false, text: s.beStreamText, remote: true), labeled: true) }
                            }.padding(.top, 4).scaleEffect(x: 1, y: -1)
                        }
                        ForEach(Array(msgs.enumerated().reversed().prefix(visibleMessages)), id: \.element.id) { i, m in
                            VStack(alignment: .leading, spacing: 4) {
                                if i > 0, let day = ChatDays.title(before: msgs[i - 1], m) { ChatDayLabel(text: day) }
                                if i == firstNew { ChatBand(text: "Новые сообщения").padding(.vertical, 8) }
                                if m.me {
                                    HStack {
                                        Spacer(minLength: 60)
                                        if let file = m.attachment {
                                            Button { openAttachment(m.id) } label: {
                                                AttachmentBubble(file: file, time: m.shownTime,
                                                                 uploading: s.beAttachmentUploads.contains(m.id),
                                                                 opening: previewLoading == m.id,
                                                                 error: m.attachmentError)
                                            }
                                            .buttonStyle(.plain)
                                            .disabled(file.document_id.isEmpty || previewLoading != nil)
                                            .accessibilityHint("Открыть файл")
                                        } else {
                                            ClientBubble(m: m, read: i < lastAgent)
                                        }
                                    }
                                        .padding(.top, i > 0 && !msgs[i - 1].me ? 10 : 0).padding(.bottom, 6)
                                } else {
                                    let first = i == 0 || msgs[i - 1].me
                                    let last = i == msgs.count - 1 || msgs[i + 1].me
                                    row(avatar: last) {
                                        VStack(alignment: .leading, spacing: 6) {
                                            AgentBubble(m: decorated(m), labeled: first)
                                            // Корзина уже показывает состав бумагами — таблицу того же состава оставляем только выгрузкой.
                                            if let id = m.basket, let b = s.beBaskets[id] {
                                                BasketCard(b: b)
                                                if let t = m.table, t.csv != nil { TableExport(t: t, title: "Скачать состав в CSV", bg: T.card) }
                                            } else if let t = m.table {
                                                TableCard(t: t)
                                            }
                                            if let id = m.order, let o = s.beOrder, o.request_id == id { OrderCard(o: o) }
                                            if let plan = m.rebalance { ChatRebalanceCard(plan: plan) }
                                            if let card = m.instruction {
                                                // Что клиент сделал с поручением, приложение помнит до перезапуска; после него смотрим в профиль:
                                                // сохранённое поручение там есть, а старое несохранённое больше не предлагаем.
                                                let saved = s.decl?.instructions?.contains { $0.text == card.text } == true
                                                let latest = lastInstruction == m.id
                                                InstructionCard(card: card, state: m.instructionState ?? (saved ? "saved" : latest ? nil : "cancelled"),
                                                                onSave: { s.profileSaveInstruction(m.id) }, onCancel: { s.profileCancelInstruction(m.id) })
                                            }
                                        }
                                    }
                                }
                            }
                            .scaleEffect(x: 1, y: -1)
                            .id(m.id)
                        }
                        if msgs.count > visibleMessages {
                            Button("Показать предыдущие сообщения") { visibleMessages += 30 }
                                .frame(maxWidth: .infinity).padding(.vertical, 10)
                                .scaleEffect(x: 1, y: -1)
                        } else {
                            VStack(alignment: .leading, spacing: 4) {
                                if let day = ChatDays.opening(msgs.first) { ChatDayLabel(text: day) }
                                row(avatar: true) { AgentBubble(m: welcome, labeled: true) }.padding(.bottom, 6)
                            }
                            .scaleEffect(x: 1, y: -1)
                        }
                    }
                    .padding(.horizontal, 10)
                }
                .scrollIndicators(.hidden)
                .scrollDismissesKeyboard(.interactively)
                .defaultScrollAnchor(.bottom, for: .alignment)
                .scaleEffect(x: 1, y: -1)
                .onScrollPhaseChange { _, phase, context in
                    switch phase {
                    case .tracking, .interacting, .decelerating:
                        scrollFollow.userScrollBegan()
                    case .idle:
                        let geometry = context.geometry
                        let remaining = geometry.contentOffset.y + geometry.contentInsets.top
                        scrollFollow.userScrollEnded(distanceFromBottom: remaining)
                    case .animating:
                        break
                    @unknown default:
                        break
                    }
                }
                .onChange(of: s.chat.count) { old, new in
                    if new < old { visibleMessages = 30 }
                    else if !scrollFollow.followsBottom { visibleMessages += new - old }
                }
                .onChange(of: s.chat.last?.id, initial: true) { _, _ in scrollToLatest(proxy) }
                .onChange(of: s.beBusy) { _, _ in scrollToLatest(proxy) }
            }
            VStack(spacing: 4) {
                if !s.beQueue.isEmpty { QueueCard().padding(.leading, 56).padding(.trailing, 58) }
                if s.be.enabled && !s.beBusy { portfolioCommands }
                composer
            }.background(Color.black)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .fileImporter(isPresented: $importing, allowedContentTypes: Self.fileTypes,
                      allowsMultipleSelection: true) { result in
            switch result {
            case .success(let urls):
                scrollFollow = ChatScrollFollow()
                s.beAttachChatFiles(urls.map(ChatUploadSource.file))
            case .failure:
                s.showToast("Не удалось открыть выбранный файл")
            }
        }
        .photosPicker(isPresented: $pickingPhotos, selection: $photos, matching: .images)
        .onChange(of: photos) { _, selection in
            guard !selection.isEmpty else { return }
            scrollFollow = ChatScrollFollow()
            s.beAttachChatFiles(selection.map { photo in
                .photo {
                    guard let bytes = try await photo.loadTransferable(type: Data.self) else {
                        throw BackendError.http(422, "Не удалось открыть выбранное фото")
                    }
                    return bytes
                }
            })
            photos = []
        }
        .sheet(item: $attachmentPreview, onDismiss: clearPreview) { preview in
            VStack(spacing: 0) {
                HStack(spacing: 16) {
                    Text(preview.url.lastPathComponent).font(F.bodyB).lineLimit(1)
                    Spacer(minLength: 0)
                    Button("Готово") { attachmentPreview = nil }
                        .buttonStyle(.plain).foregroundStyle(T.blue)
                        .padding(.vertical, 12)
                }
                .padding(.horizontal, 16)
                AttachmentQuickLook(url: preview.url)
            }
            .background(T.card)
            .presentationDragIndicator(.visible)
        }
        .onAppear { takeDraft() }
        .onChange(of: s.chatDraft) { takeDraft() }
        .onChange(of: s.chatFocusRequest) { takeDraft() }
    }

    /// Пока агент пишет, лента держится у нижнего края. Готовый ответ показываем с вопроса клиента:
    /// лента перевёрнута, поэтому якорь .bottom ставит вопрос к верху экрана.
    private func scrollToLatest(_ proxy: ScrollViewProxy) {
        guard scrollFollow.followsBottom else { return }
        if !s.beBusy, s.chat.last?.attachment == nil, let question = ChatScrollFollow.replyAnchor(s.chat) {
            proxy.scrollTo(question, anchor: .bottom)
        } else {
            proxy.scrollTo("latest-message-edge", anchor: .top)
        }
    }

    /// Черновик из карточки («Купить на сумму…») или с другого экрана — в поле ввода.
    private func takeDraft() {
        if s.chatFocusRequest { s.chatFocusRequest = false; focus = true }
        guard !s.chatDraft.isEmpty else { return }
        text = s.chatDraft; s.chatDraft = ""; focus = true
    }

    // MARK: шапка и поле ввода

    private var header: some View {
        HStack(spacing: 12) {
            Button { dismiss() } label: {
                Image(systemName: "chevron.left").font(.system(size: 23, weight: .semibold)).foregroundStyle(T.blue).frame(width: 30, height: 44, alignment: .leading)
            }.buttonStyle(.plain).accessibilityLabel("Назад")
            AgentAva(size: 38)
            Text("T-Bonds").font(.app(18, .medium)).lineLimit(1)
            Spacer(minLength: 4)
            Menu {
                if s.beOnline {
                    Button { s.openActiveOrders() } label: { Label("Активные заявки", systemImage: "list.bullet.rectangle") }
                    Button { s.open(.settings) } label: { Label("Счета", systemImage: "briefcase") }
                }
                Button { s.openRulesEdit() } label: { Label("Мой профиль", systemImage: "person.crop.circle") }
                Button(role: .destructive) { s.beClearChat() } label: { Label("Очистить чат", systemImage: "trash") }
            } label: {
                Image(systemName: "ellipsis").font(.system(size: 20, weight: .bold)).foregroundStyle(T.blue).frame(width: 36, height: 44)
            }
        }
        .padding(.horizontal, 14).padding(.bottom, 6)
        .background(Color.black)
        .overlay(alignment: .bottom) { Rectangle().fill(Color(hex: 0x2C2C2E)).frame(height: 0.5) }
    }

    @ViewBuilder private var portfolioCommands: some View {
        let matches = PortfolioChatCommand.matching(text)
        if !matches.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(matches, id: \.self) { command in
                    Button {
                        text = ""
                        s.chatSend(command.rawValue)
                    } label: {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(command.title).font(.app(15))
                            Text(command.rawValue).font(.caption.monospaced()).foregroundStyle(T.muted)
                        }
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                        .contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 16).background(T.card)
            .clipShape(RoundedRectangle(cornerRadius: 14))
            .padding(.horizontal, 12)
        }
    }

    private var composer: some View {
        let empty = text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return HStack(alignment: .bottom, spacing: 10) {
            Menu {
                Button { focus = false; importing = true } label: {
                    Label("Выбрать файл", systemImage: "doc")
                }
                Button { focus = false; pickingPhotos = true } label: {
                    Label("Выбрать фото", systemImage: "photo")
                }
            } label: {
                Image(systemName: "paperclip").font(.system(size: 21, weight: .medium)).foregroundStyle(T.blue).frame(width: 34, height: 36)
            }
            .disabled(!s.be.enabled || s.accountUser == nil)
            .accessibilityLabel("Прикрепить файл")
            ChatField(text: $text, focus: $focus, link: field)
                .overlay(alignment: .topLeading) {
                    if text.isEmpty { Text("Сообщение").font(.app(17)).foregroundStyle(T.muted).allowsHitTesting(false).accessibilityHidden(true) }
                }
                .padding(.horizontal, 16).padding(.vertical, 8)
                .background(Color(hex: 0x1C1C1E)).clipShape(RoundedRectangle(cornerRadius: 19, style: .continuous))
            Button { send() } label: {
                Image(systemName: "arrow.up").font(.system(size: 15, weight: .bold)).foregroundStyle(empty ? Color(hex: 0x5C87B8) : .white)
                    .frame(width: 36, height: 36).background(Circle().fill(empty ? Color(hex: 0x16324F) : T.blue))
            }.buttonStyle(.plain).disabled(empty).accessibilityLabel("Отправить")
        }
        .padding(.horizontal, 12).padding(.top, 8).padding(.bottom, 8)
        .background(Color.black)
    }

    private static let fileTypes: [UTType] = [
        .pdf, .plainText, .commaSeparatedText, .tabSeparatedText,
        .jpeg, .png, .webP, UTType(filenameExtension: "md"),
        UTType("org.openxmlformats.spreadsheetml.sheet"),
    ].compactMap { $0 }

    private func openAttachment(_ id: UUID) {
        previewLoading = id
        Task {
            defer { previewLoading = nil }
            do {
                let url = try await s.beChatAttachmentPreview(id)
                previewResource = url
                attachmentPreview = AttachmentPreview(url: url)
            } catch {
                s.showToast("Не удалось открыть файл")
            }
        }
    }

    private func clearPreview() {
        guard let url = previewResource else { return }
        previewResource = nil
        try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
    }

    private func send() {
        scrollFollow = ChatScrollFollow()
        let t = field.finishedText() ?? text
        text = ""
        s.chatSend(t)
    }

    /// Сообщение агента в колонке пузырей; аватар стоит у последнего пузыря группы.
    private func row<C: View>(avatar: Bool, @ViewBuilder _ content: () -> C) -> some View {
        HStack(alignment: .bottom, spacing: 8) {
            Group { if avatar { AgentAva(size: 36) } else { Color.clear } }.frame(width: 36, height: 36)
            content()
            Spacer(minLength: 44)
        }
    }

    /// Приветствие стоит первым, поэтому и время у него не позже первого сообщения; при повторном открытии чата не меняется.
    private var welcome: ChatMsg {
        let nb = "\u{00A0}"
        let greeting = ChatMsg.displayTime(s.greetTime)
        // Время приветствия сравниваем с первым сообщением, только если оно сегодняшнее: строки «HH:mm» разных дней не сравнимы.
        let time = s.chat.first.map { first in
            first.at.map { Calendar.current.isDateInToday($0) } ?? true ? min(first.shownTime, greeting) : first.shownTime
        } ?? greeting
        // Неразрывные пробелы держат вместе короткие обороты, чтобы строки переносились по смыслу.
        return ChatMsg(me: false, text: "Подберу облигации, соберу портфель под\(nb)срок и\(nb)сумму, подготовлю покупку. Заявки отправляете только\(nb)вы.",
                time: time, title: "Помогу с облигациями", link: s.acc == nil ? .onboarding : .account)
    }

    /// Сообщение о решении по портфелю показываем с заголовком и ссылкой, как карточку в чате поддержки.
    private func decorated(_ m: ChatMsg) -> ChatMsg {
        guard let pid = m.pid, let p = s.proposal(pid) else { return m }
        let text: String
        switch p.kind {
        case .down:
            text = "Подготовил замену и посчитал цену выхода."
        case .reinv:
            if let r = s.liveReinv(p) {
                let b = B(r.bid)
                text = "Пришли купоны: свободно \(rub(r.cashBefore)). Предлагаю докупить \(r.q) шт. \(b.name) на \(rub(r.spent)). Доходность портфеля: \(pct(r.before.net)) → \(pct(r.after.net))."
            } else {
                text = "Пришли купоны. Предлагаю их реинвестировать."
            }
        }
        var d = ChatMsg(me: false, text: text, time: m.time, at: m.at, title: m.text, link: .decision(pid))
        d.core = true
        return d
    }

    // MARK: варианты ответов

    /// После выбора уточняющей кнопки возвращаемся в контекстный корень:
    /// следующий набор строится уже по новому ответу агента, а старое подменю не остаётся на экране.
    private func ask(_ t: String) -> () -> Void { {
        s.chatMenu = "root"
        s.chatSend(t)
    } }
    private var back: QuickReply { QuickReply(title: "Назад") { s.chatMenu = "home" } }
    private var allTopics: QuickReply { QuickReply(title: "Все темы") { s.chatMenu = "home" } }

    /// Общие темы: четыре кнопки в два ряда. Каждая открывает один уровень уточнений.
    private var starterReplies: [QuickReply] {
        [QuickReply(title: "Подобрать облигации") {
            s.chatScript("Подобрать облигации", "Выберите запрос или напишите свой.", menu: "pick")
        },
        QuickReply(title: "Купить бумагу") {
            s.chatScript("Купить бумагу", s.beOnline ? "Напишите, что купить и на какую сумму." : "Нет связи с сервером — покупка сейчас недоступна.", menu: "buy")
        },
        QuickReply(title: "Мой портфель") {
            s.chatScript("Мой портфель", "Что показать?", menu: "portfolio")
        },
        QuickReply(title: "Дать поручение") { s.chatDraft = "Поручение: " }]
    }

    /// Не больше двух рядов и двух уровней: под ответом — его продолжения и «Все темы», в теме — уточнения и «Назад».
    private var replies: [QuickReply] {
        let items = cappedReplies(allReplies)
        // Ширина ленты подсказок: экран без полей списка (10 + 10) и левого отступа кнопок (8).
        return repliesFittingRows(items, widths: items.map { replyChipWidth($0.title) }, available: UIScreen.main.bounds.width - 28)
    }

    private var allReplies: [QuickReply] {
        var out: [QuickReply] = []
        if s.beOnline, !s.beSuggestion.isEmpty, !s.chat.isEmpty, s.chatMenu == "root" {
            out.append(QuickReply(title: s.beSuggestion, run: ask(s.beSuggestion)))
        }
        let orderAlreadyWaiting = s.beOrder.map { order in
            ["pending", "failed", "submitting"].contains(order.status) && s.chat.last?.order == order.request_id
        } ?? false
        if s.chatMenu == "root", !s.chat.isEmpty, s.pending.isEmpty {
            // Под ответом агента — продолжения именно этого ответа; общие темы — за одной кнопкой.
            if orderAlreadyWaiting {
                if s.beOnline { out.append(QuickReply(title: "Активные заявки") { s.openActiveOrders() }) }
            } else {
                // Агент отправил к экрану заявок (отмена, список активных): туда — одним нажатием.
                if s.beOnline, let last = s.chat.last, !last.me, last.text.contains("«Активные заявки»") {
                    out.append(QuickReply(title: "Активные заявки") { s.openActiveOrders() })
                }
                out += chatFollowUps(s.chat, hasProfile: s.decl?.kind != nil)
                    .filter { item in !out.contains { $0.title == item.title } }
                    .map { item in QuickReply(title: item.title, run: item.draft ? { s.chatDraft = item.prompt } : ask(item.prompt)) }
            }
            out.append(allTopics)
            return out
        }
        switch s.chatMenu {
        case "pick":
            out += [QuickReply(title: "ОФЗ до 2029 года", run: ask("Подбери ОФЗ с погашением до 2029 года")),
                    QuickReply(title: "Корпоративные от AA", run: ask("Найди корпоративные облигации с рейтингом от AA")),
                    s.decl?.kind != nil ? QuickReply(title: "По моему профилю", run: ask("Подбери облигации по моему профилю"))
                                        : QuickReply(title: "Самые доходные", run: ask("Покажи облигации с самой высокой доходностью и рейтингом не ниже A-"))]
            out.append(back)
        case "buy":
            out += [QuickReply(title: "Купи ОФЗ 26242 на 100 000 ₽", run: ask("Купи ОФЗ 26242 на 100 000 ₽")),
                    QuickReply(title: "Как подтверждается заявка?") {
                        s.chatScript("Как подтверждается заявка?", "Показываю карточку с бумагой, количеством и ценой. Заявка уйдёт, когда вы нажмёте «Подтвердить».")
                    }]
            if s.beOnline { out.append(QuickReply(title: "Активные заявки") { s.openActiveOrders() }) }
            out.append(back)
        case "portfolio":
            // С сервером вопрос о портфеле идёт агенту: он отвечает по счёту клиента.
            out += [s.beOnline ? QuickReply(title: "Что у меня в портфеле?", run: ask("Что у меня в портфеле?"))
                               : QuickReply(title: "Что у меня в портфеле?") { let r = s.portfolioSummary(); s.chatScript("Что у меня в портфеле?", r.0, core: s.acc != nil, link: r.1) },
                    // На счёте брокера выплаты считает сервер: локальный расчёт знает только демо-портфель.
                    s.beOnline ? QuickReply(title: "Ближайшие выплаты", run: ask("Ближайшие выплаты"))
                               : QuickReply(title: "Ближайшие выплаты") { let r = s.payoutsSummary(); s.chatScript("Ближайшие выплаты", r.0, core: s.acc != nil, link: r.1) }]
            if s.acc != nil { out.append(QuickReply(title: "Открыть портфель") { s.openAccount() }) }
            out.append(back)
        case "decision":
            if let p = s.pending.first {
                out += s.decisionQuestions(p).map { q in QuickReply(title: q.0) { s.askQ(q.1) } }
                out.append(QuickReply(title: "Открыть решение") { s.openDecision(p.id) })
            }
            out.append(back)
        case "home":
            out += starterReplies
        default:
            if let p = s.pending.first {
                let intro = p.kind == .down
                    ? "У бумаги в портфеле снизили рейтинг. Я подготовил замену."
                    : "Пришли купоны. Предлагаю вложить их в бумагу из портфеля."
                out.append(QuickReply(title: "Решение № \(p.id)") {
                    s.chatScript("Решение № \(p.id)", intro, menu: "decision", link: .decision(p.id))
                })
            }
            // В пустом чате общие темы доступны сразу.
            if s.chat.isEmpty { out += starterReplies }
            else { out.append(allTopics) }
        }
        return out
    }
}

/// Разделители дней в чате: «Сегодня», «Вчера», «26 ноября».
enum ChatDays {
    /// Подпись над приветствием — день первого сообщения. У пустого чата это сегодня, у старого сообщения без даты подписи нет.
    static func opening(_ first: ChatMsg?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let first else { return operationDayTitle(now, today: now, calendar: calendar) }
        return first.at.map { operationDayTitle($0, today: now, calendar: calendar) }
    }

    /// Подпись перед сообщением, если оно из другого дня, чем предыдущее.
    static func title(before previous: ChatMsg, _ message: ChatMsg, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let at = message.at else { return nil }
        if let before = previous.at, calendar.isDate(before, inSameDayAs: at) { return nil }
        return operationDayTitle(at, today: now, calendar: calendar)
    }
}

private struct ChatDayLabel: View {
    let text: String
    var body: some View {
        Text(text).font(.app(13, .semibold)).foregroundStyle(T.muted).frame(maxWidth: .infinity).padding(.vertical, 10)
    }
}

/// Текст ответа агента в пузыре.
enum ChatText {
    private static let nb = "\u{00A0}"
    private static let groups = try! NSRegularExpression(pattern: "(?<=\\d) (?=\\d{3}(?!\\d))")
    private static let currency = try! NSRegularExpression(pattern: "(?<=\\d) (?=[₽%])")
    private static let prompt = try! NSRegularExpression(pattern: "\\s*Нажмите «Подтвердить[^»]*»[^.!\\n]*[.!]?")

    /// Разряды и «₽» не отрываются от числа при переносе. Когда решение по карточке уже принято,
    /// просьба нажать «Подтвердить» из старого ответа больше не показывается.
    static func shown(_ text: String, decided: Bool) -> String {
        var out = text
        if decided { out = replace(prompt, in: out, with: "") }
        out = replace(groups, in: out, with: nb)
        return replace(currency, in: out, with: nb)
    }

    private static func replace(_ re: NSRegularExpression, in text: String, with template: String) -> String {
        re.stringByReplacingMatches(in: text, range: NSRange(text.startIndex..., in: text), withTemplate: template)
    }
}
