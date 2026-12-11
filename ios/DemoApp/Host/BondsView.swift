import SwiftUI
import BondAgentKit
import UIKit

// Раздел «Облигации» каталога Т-Инвестиций.

struct BondsView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @State private var kind = ""
    @State private var byYield = false
    @State private var query = ""
    var body: some View {
        VStack(spacing: 0) {
            BackBar { EmptyView() }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(alignment: .center, spacing: 12) {
                        Text("Облигации").font(F.large)
                        Spacer(minLength: 8)
                        AgentNavButton()
                    }
                    HStack(spacing: 8) {
                        Image(systemName: "magnifyingglass").font(.system(size: 16, weight: .semibold))
                        TextField("Название, эмитент или код выпуска", text: $query)
                            .textInputAutocapitalization(.never).autocorrectionDisabled()
                        if !query.isEmpty {
                            Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                                .accessibilityLabel("Очистить поиск")
                        }
                    }
                        .font(.app(16)).foregroundStyle(T.muted).padding(.horizontal, 12).frame(height: 38)
                        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            chip("Размещения", on: false) { s.showToast() }
                            chip("ОФЗ", on: kind == "gov") { kind = kind == "gov" ? "" : "gov" }
                            chip("Корпоративные", on: kind == "corp") { kind = kind == "corp" ? "" : "corp" }
                            chip("Квазивалютные", on: false) { s.showToast() }
                            chip("Еврооблигации", on: false) { s.showToast() }
                            chip("Регионы", on: false) { s.showToast() }
                        }
                    }
                    .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent).padding(.top, 6)

                    if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        AgentBondsBanner().padding(.top, 6)
                    }

                    BondCatalogSections(kind: kind, byYield: byYield, query: query)
                }
                .padding(.horizontal, 16).padding(.bottom, 60)
            }
            .scrollIndicators(.hidden)
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .overlay(alignment: .bottom) {
            HStack(spacing: 10) {
                Button { withAnimation { byYield.toggle() } } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "arrow.down").font(.system(size: 12, weight: .heavy))
                        Text(byYield ? "По доходности" : "По рейтингу")
                    }
                    .frame(maxWidth: .infinity, minHeight: 28).background(T.blue).clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
                Button { s.showToast() } label: {
                    HStack(spacing: 6) {
                        Text("Фильтр")
                        Image(systemName: "slider.horizontal.3").font(.system(size: 12, weight: .heavy))
                    }
                    .frame(width: 112, height: 28).background(T.blue).clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
            }
            .font(.app(14, .semibold)).foregroundStyle(.white).buttonStyle(PressStyle())
            .padding(.horizontal, 16).padding(.bottom, 10)
        }
    }
    private func chip(_ t: String, on: Bool, _ a: @escaping () -> Void) -> some View {
        Button(action: a) {
            Text(t).font(.app(14, .semibold)).foregroundStyle(on ? .black : .white)
                .padding(.horizontal, 14).frame(height: 32)
                .background(on ? Color.white : T.card).clipShape(Capsule())
        }
        .buttonStyle(PressStyle())
    }
}

// MARK: - Вкладка «Чат»
