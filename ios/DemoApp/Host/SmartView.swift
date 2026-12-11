import SwiftUI
import BondAgentKit
import UIKit

// Экран «Смарт-Процент».

struct SmartView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    var body: some View {
        VStack(spacing: 0) {
            BackBar()
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Смарт-Процент").font(F.large)
                    Button { shell.buyPath.append(.agent(.strategy)) } label: {
                        card(tag: "Новое", title: "Портфель облигаций\nпод ваш профиль", sub: "Агент подберёт бумаги и будет следить за ними", agent: true)
                    }.buttonStyle(PressStyle())
                    Button { s.showToast() } label: {
                        card(tag: "До 12 ноября", title: "Смарт-Процент\nна 4 месяца", sub: "Фиксированная ставка 14,5% от Т-Банка", agent: false)
                    }.buttonStyle(PressStyle())
                    Button { s.showToast() } label: {
                        card(tag: "До 12 ноября", title: "Смарт-Процент\nна 1 месяц", sub: "Фиксированная доходность 13,4% от Т-Банка", agent: false)
                    }.buttonStyle(PressStyle())
                }
                .padding(.horizontal, 16).padding(.bottom, 24)
            }
            .scrollIndicators(.hidden)
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }

    private func card(tag: String, title: String, sub: String, agent: Bool) -> some View {
        ZStack(alignment: .bottomLeading) {
            LinearGradient(colors: [Color(hex: 0x2A2A2D), Color(hex: 0x4A4A4E), Color(hex: 0x1C1C1E)], startPoint: .topLeading, endPoint: .bottomTrailing)
            RoundedRectangle(cornerRadius: 56, style: .continuous)
                .fill(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xD9A80C)], startPoint: .topLeading, endPoint: .bottomTrailing))
                .frame(width: 250, height: 250)
                .overlay(Text(agent ? "₽" : "Т").font(.app(170, .bold)).foregroundStyle(Color(hex: 0x7A5A08).opacity(0.75)))
                .rotationEffect(.degrees(-24)).blur(radius: 1.2)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center).offset(x: 50, y: -50)
            LinearGradient(colors: [.clear, .black.opacity(0.6)], startPoint: .center, endPoint: .bottom)
            VStack(alignment: .leading, spacing: 6) {
                Text(tag).font(.app(13, .medium)).foregroundStyle(.black)
                    .padding(.horizontal, 8).padding(.vertical, 3).background(T.yellow).clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                Text(title).font(.app(26, .bold)).multilineTextAlignment(.leading).lineSpacing(1)
                Text(sub).font(.app(15)).multilineTextAlignment(.leading)
            }
            .foregroundStyle(.white).padding(18)
        }
        .overlay(alignment: .topLeading) {
            Text(agent ? "₽" : "Т").font(.app(26, .bold)).foregroundStyle(.black)
                .frame(width: 58, height: 58).background(Circle().fill(T.yellow)).padding(18)
        }
        .frame(maxWidth: .infinity).frame(height: 400)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}
