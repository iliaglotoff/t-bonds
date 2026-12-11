import SwiftUI
import BondAgentKit
import UIKit

// Пульт демо: сценарий, события, подключение бэкенда и модели. В продукт не входит.

struct DemoPanel: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Пульт разработчика").font(F.h2).padding(.top, 12)
                group("Сценарий") {
                    pb("1", "Витрина") { shell.showDemo = false; shell.tab = .buy; shell.buyPath = [] }
                    pb("2", "Страница продукта") { shell.showDemo = false; shell.tab = .buy; shell.buyPath = [.agent(.strategy)] }
                    pb("3", "Настройка") { shell.showDemo = false; DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { s.startOnboarding() } }
                    pb("4", "Портфель агента", disabled: s.acc == nil) { shell.showDemo = false; s.openAccount() }
                    pb("⚡", "Готовый портфель") { shell.reset(); s.quickStart(); shell.showDemo = false }
                }
                group("События") {
                    pb("!", "Понижение рейтинга", event: true, disabled: s.acc == nil) { s.evDown(); shell.showDemo = false }
                    pb("₽", "Купон", event: true, disabled: s.acc == nil) { s.evCoupon(); shell.showDemo = false }
                    pb("%", "ЦБ снизил ставку", event: true, disabled: s.acc == nil) { s.evCB(); shell.showDemo = false }
                }
                group("Бэкенд") {
                    VStack(alignment: .leading, spacing: 10) {
                        Toggle("Агент и счёт с сервера", isOn: $s.be.enabled).tint(T.yellow).font(F.body)
                            .onChange(of: s.be.enabled) { s.beSave() }
                        field("Адрес API", text: $s.be.baseURL, hint: BackendConfig.defaultBaseURL)
                        Text("Аккаунт: " + (s.accountUser?.username ?? "—")).font(F.sm).foregroundStyle(T.muted)
                        Button { s.beSave() } label: {
                            Text("Подключиться").font(F.body).foregroundStyle(T.blue)
                                .frame(maxWidth: .infinity, minHeight: 44).background(T.card2)
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }.buttonStyle(PressStyle())
                        Text(s.beStatusText).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
                    }
                }
                group("Модель T-Pro 2.0") {
                    VStack(alignment: .leading, spacing: 10) {
                        Toggle("Разбирать ответы моделью", isOn: $s.llm.enabled).tint(T.yellow).font(F.body)
                            .onChange(of: s.llm.enabled) { s.saveLLM() }
                        field("Адрес API", text: $s.llm.baseURL, hint: "http://localhost:8011/v1")
                        field("Модель", text: $s.llm.model, hint: "t-tech/T-pro-it-2.0")
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Ключ API").font(F.xs).foregroundStyle(T.muted)
                            SecureField("", text: $s.llm.apiKey, prompt: Text("не нужен для своего vLLM").foregroundStyle(T.muted))
                                .font(F.body).padding(.horizontal, 12).frame(height: 44)
                                .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                .onSubmit { s.saveLLM() }
                        }
                        Button { s.pingLLM() } label: {
                            Text("Проверить соединение").font(F.body).foregroundStyle(T.blue)
                                .frame(maxWidth: .infinity, minHeight: 44).background(T.card2)
                                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                        }.buttonStyle(PressStyle())
                        if !s.llmPing.isEmpty { Text(s.llmPing).font(F.sm).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true) }
                    }
                }
                group("Под капотом") {
                    DisclosureGroup("Декларация") { JSONBlock(text: s.decl.map { s.declJSON($0) } ?? (s.ob.done ? s.declJSON(s.draft) : "—")).padding(.top, 8) }
                    DisclosureGroup("Последний расчёт ядра") { JSONBlock(text: s.audit.last?.json ?? "—").padding(.top, 8) }
                    DisclosureGroup("Аудит · \(s.audit.count)") {
                        JSONBlock(text: s.audit.reversed().map { "\($0.ts)  \($0.action)" }.joined(separator: "\n").isEmpty ? "—" : s.audit.reversed().map { "\($0.ts)  \($0.action)" }.joined(separator: "\n")).padding(.top, 8)
                    }
                }
                .tint(.white)
                pb("↺", "Сбросить") { s.reset(); shell.reset() }
            }
            .padding(.horizontal, 16).padding(.bottom, 40)
        }
        .scrollIndicators(.hidden)
    }
    private func field(_ label: String, text: Binding<String>, hint: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(F.xs).foregroundStyle(T.muted)
            TextField("", text: text, prompt: Text(hint).foregroundStyle(T.muted))
                .font(F.body).textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                .padding(.horizontal, 12).frame(height: 44)
                .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .onSubmit { s.saveLLM() }
        }
    }
    private func group<C: View>(_ title: String, @ViewBuilder _ c: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title.uppercased()).font(.app(13, .semibold)).foregroundStyle(T.muted).kerning(0.8)
            c()
        }
    }
    private func pb(_ n: String, _ t: String, event: Bool = false, disabled: Bool = false, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            HStack(spacing: 12) {
                Text(n).font(.system(size: 13, design: .monospaced)).foregroundStyle(T.muted).frame(width: 18)
                Text(t).font(F.body).foregroundStyle(.white)
                Spacer()
            }
            .padding(.horizontal, 14).frame(minHeight: 48)
            .background(event ? Color(hex: 0x221E10) : T.card2)
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(event ? Color(hex: 0x4A3E14) : Color.clear))
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        }
        .buttonStyle(PressStyle()).disabled(disabled).opacity(disabled ? 0.4 : 1)
    }
}


// MARK: - Сообщения агента с бэкенда
