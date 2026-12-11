import SwiftUI
import UIKit
import UniformTypeIdentifiers

// Экраны раздела «Профиль»: «Счета», «База знаний» и «Для разработчиков».
// У каждого сверху строка с названием и «назад», как у вложенных экранов профиля в Т-Инвестициях.

/// «Счета»: какой счёт ведёт агент, создание и пополнение.
struct AgentSettingsView: View {
    @EnvironmentObject var s: AppStore
    @State private var topUp = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if !s.beOnline {
                    Note(text: s.beStatusText, icon: "wifi.exclamationmark", color: T.orange)
                    PrimaryButton("Войти") { Task { await s.beConnect() } }
                }
                if let message = s.syncError {
                    Note(text: message, icon: "arrow.triangle.2.circlepath", color: T.orange)
                    CardButton("Обновить состояние") { Task { await s.refreshSavedState() } }
                }
                if s.beOnline {
                    if let e = s.beAccountsError { Note(text: "Не удалось получить счета: \(e)", icon: "exclamationmark.circle", color: T.orange) }
                    Card(padding: 20, spacing: 0) {
                        if s.beAccounts.isEmpty { Text("Счетов пока нет").font(F.body).foregroundStyle(T.muted).padding(.vertical, 8) }
                        ForEach(s.beAccounts) { a in
                            Button { s.beSelectAccount(a.id) } label: {
                                HStack(spacing: 12) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(a.title).font(F.body)
                                        Text(rub(a.id == s.beSelected ? (s.beOverview?.total ?? a.balance) : a.balance)).font(F.sm).foregroundStyle(T.muted)
                                    }
                                    Spacer(minLength: 8)
                                    if s.beSelected == a.id { Image(systemName: "checkmark.circle.fill").font(.system(size: 22)).foregroundStyle(T.yellow) }
                                }
                                .padding(.vertical, 12).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityValue(s.beSelected == a.id ? "Выбран" : "")
                            if a.id != s.beAccounts.last?.id { Divider2() }
                        }
                    }
                    CardButton("Пополнить", primary: true) { topUp = true }.disabled(s.beSelected == nil)
                    HStack(spacing: 10) {
                        CardButton("Создать счёт") { s.beCreateAccount() }
                        CardButton("Обновить") { Task { try? await s.beRefresh() } }
                    }
                }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 32)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .screenBar("Счета")
        .sheet(isPresented: $topUp) {
            TradingAccountFundingView().environmentObject(s)
        }
    }
}

/// «Вход и авторизация»: входить по Face ID или только по PIN.
struct LoginSettingsView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        let kind = s.biometricKind
        let name = kind.title.replacingOccurrences(of: " ", with: "\u{00A0}")
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Card(padding: 20, spacing: 0) {
                    Toggle(isOn: Binding(get: { s.biometricLoginAvailable }, set: { change($0) })) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Использовать \(kind.title)").font(F.body)
                            Text(kind == .none ? "На этом устройстве не настроен" : "Вместо PIN при входе в приложение")
                                .font(.app(14)).foregroundStyle(T.muted)
                        }.fixedSize(horizontal: false, vertical: true)
                    }
                    .tint(T.blue).disabled(kind == .none || s.biometricInProgress)
                }
                // «Face ID» не рвётся переносом: внутри названия неразрывный пробел.
                Text(kind == .none ? "Вход в приложение по PIN." : "Без \(name) вход по PIN. Сделки всегда подтверждаются по \(name).")
                    .font(F.xs).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 4)
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 32)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .screenBar("Вход и авторизация")
        .onAppear { s.refreshBiometryAvailability() }
    }
    private func change(_ on: Bool) {
        Task {
            let saved = await s.setBiometricLogin(on)
            if on, !saved { s.showToast("Не удалось включить \(s.biometricKind.title)") }
        }
    }
}

/// «База знаний»: поиск по общей базе и загрузка документов.
struct KnowledgeScreen: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if s.beOnline { KnowledgeView() }
                else { Note(text: s.beStatusText, icon: "wifi.exclamationmark", color: T.orange) }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 32)
        }
        .scrollIndicators(.hidden).scrollDismissesKeyboard(.interactively)
        .background(Color.black)
        .screenBar("База знаний")
    }
}

/// «Для разработчиков»: что агенту доступно у брокера и ручная заявка.
struct DeveloperToolsView: View {
    @EnvironmentObject var s: AppStore
    @State private var diag: BDiagnostics? = nil
    @State private var diagError: String? = nil
    @State private var diagBusy = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if s.beOnline {
                    SectionTitle(t: "Инструменты T-Invest MCP")
                    Card(spacing: 10) {
                        CardButton(diagBusy ? "Проверяем…" : "Проверить инструменты") { checkMCP() }.disabled(diagBusy)
                        if let e = diagError { Text("MCP недоступен: \(e)").font(F.sm).foregroundStyle(T.red) }
                        if let d = diag {
                            HStack {
                                TagView(text: "Доступно модели: \(d.allowed)", style: .green, small: true)
                                TagView(text: "Заблокировано: \(d.blocked)", style: .red, small: true)
                            }
                            ForEach(d.tools) { t in
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Image(systemName: t.allowed ? "checkmark.circle.fill" : "xmark.octagon.fill").foregroundStyle(t.allowed ? T.green : T.red)
                                        Text(t.name).font(F.mono)
                                    }
                                    if !t.reason.isEmpty { Text(t.reason).font(F.xs).foregroundStyle(T.muted) }
                                }
                            }
                        }
                    }
                    SectionTitle(t: "Новая заявка")
                    Card(spacing: 12) { NewOrderPane() }
                } else {
                    Note(text: s.beStatusText, icon: "wifi.exclamationmark", color: T.orange)
                }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 32)
        }
        .scrollIndicators(.hidden).scrollDismissesKeyboard(.interactively)
        .background(Color.black)
        .screenBar("Для разработчиков")
    }
    private func checkMCP() {
        diagBusy = true; diagError = nil
        Task {
            do { diag = try await s.call { try await $0.diagnostics() } } catch { diagError = error.localizedDescription }
            diagBusy = false
        }
    }
}

// MARK: - База знаний

struct KnowledgeView: View {
    @EnvironmentObject var s: AppStore
    @State private var info: BKnowledge? = nil
    @State private var query = ""
    @State private var mode = "hybrid"
    @State private var hits: [BSearchHit] = []
    @State private var chunks: [BChunk]? = nil
    @State private var pasted = ""
    @State private var importing = false
    @State private var busy: String? = nil
    @State private var message: String? = nil
    @State private var error: String? = nil
    var body: some View {
        Card(spacing: 12) {
            if let i = info {
                Text("\(i.stats.backend): \(i.stats.documents) источников · \(i.stats.chunks) фрагментов").font(F.sm).foregroundStyle(T.muted)
            }
            Field2(label: "Поиск по общей базе", text: $query, placeholder: "Например: рейтинг Селигдара")
            Segments(items: [("hybrid", "Гибридный"), ("semantic", "Смысловой"), ("fulltext", "Точный")], selected: $mode)
            SecondaryButton(busy == "search" ? "Ищем…" : "Найти") {
                guard !query.trimmingCharacters(in: .whitespaces).isEmpty else { return }
                run("search") { hits = try await s.call { try await $0.search(query, mode: mode) } }
            }
            ForEach(hits) { h in hit(h.title + " · " + String(format: "%.3f", h.score), h.excerpt, h.url) }

            Divider2()
            Button {
                if chunks == nil { run("chunks") { chunks = try await s.call { try await $0.chunks() } } } else { chunks = nil }
            } label: {
                HStack { Text("Фрагменты общей базы").font(F.bodyB); Spacer(); Image(systemName: chunks == nil ? "chevron.down" : "chevron.up").foregroundStyle(T.muted) }
                    .contentShape(Rectangle())
            }.buttonStyle(.plain)
            if let cs = chunks {
                if cs.isEmpty { Text("Фрагментов пока нет").font(F.sm).foregroundStyle(T.muted) }
                ForEach(Array(cs.enumerated()), id: \.offset) { i, c in hit("\(i + 1). \(c.title)" + (c.agency.isEmpty ? "" : " · \(c.agency)"), c.excerpt, c.url) }
            }

            Divider2()
            Text("Документы и PDF").font(F.bodyB)
            Text("PDF, XLSX, CSV, TSV, TXT или Markdown · до 20 МБ").font(F.xs).foregroundStyle(T.muted)
            SecondaryButton(busy == "upload" ? "Строим эмбеддинги…" : "Загрузить документ") { importing = true }
            VStack(alignment: .leading, spacing: 6) {
                Text("Или вставьте текст").font(F.xs).foregroundStyle(T.muted)
                TextEditor(text: $pasted).font(F.sm).scrollContentBackground(.hidden).frame(height: 100)
                    .padding(8).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            SecondaryButton(busy == "text" ? "Строим эмбеддинги…" : "Индексировать текст") {
                guard !pasted.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
                run("text") { let r = try await s.call { try await $0.indexText(pasted) }; done(r); pasted = "" }
            }
            if let i = info, !i.documents.isEmpty { Text("Загружено документов: \(i.documents.count)").font(F.xs).foregroundStyle(T.muted) }
            if let m = message { Text(m).font(F.sm).foregroundStyle(T.green) }
            if let e = error { Text(e).font(F.sm).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true) }
        }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.pdf, .plainText, .commaSeparatedText, .tabSeparatedText,
                                                                    UTType(filenameExtension: "xlsx") ?? .spreadsheet,
                                                                    UTType(filenameExtension: "md") ?? .plainText]) { res in
            guard case .success(let url) = res else { return }
            run("upload") {
                let ok = url.startAccessingSecurityScopedResource()
                defer { if ok { url.stopAccessingSecurityScopedResource() } }
                let data = try Data(contentsOf: url)
                guard data.count <= 20 * 1024 * 1024 else { throw BackendError.http(413, "Файл больше 20 МБ") }
                let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType
                done(try await s.call { try await $0.upload(name: url.lastPathComponent, mime: mime, data: data) })
            }
        }
        .task { info = try? await s.call { try await $0.knowledge() } }
    }
    private func hit(_ title: String, _ text: String, _ url: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(F.bodyB).fixedSize(horizontal: false, vertical: true)
            Text(text).font(F.sm).foregroundStyle(T.muted).lineLimit(6)
            if let u = URL(string: url), u.scheme?.hasPrefix("http") == true { Link("Открыть источник", destination: u).font(F.sm).foregroundStyle(T.blue) }
        }
    }
    private func done(_ r: BIngest) {
        var t = "Добавлено: \(r.chunks) фрагментов"
        if let p = r.pages { t += " · \(p) стр." }
        if let rows = r.rows, let c = r.columns { t += " · \(rows) строк · \(c) колонок" }
        message = t
        Task { info = try? await s.call { try await $0.knowledge() } }
    }
    private func run(_ key: String, _ op: @escaping () async throws -> Void) {
        busy = key; error = nil; message = nil
        Task { do { try await op() } catch { self.error = error.localizedDescription }; busy = nil }
    }
}
