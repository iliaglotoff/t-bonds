import SwiftUI
import BondAgentKit
import UIKit

// Вкладка «Чат»: список чатов Т-Инвестиций.

struct ChatsView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    private let faq: [(String, String, UInt32)] = [
        ("Обращения", "doc.text.fill", 0x3D7BF7), ("С чего\nначать?", "flag.fill", 0x7A4DF0), ("Как устроена\nбиржа", "building.2.fill", 0x2BA8C8),
        ("Акции и\nдивиденды", "chart.pie.fill", 0xE0559A), ("Что такое\nоблигации?", "building.columns.fill", 0x2FA866),
    ]
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Чаты").font(F.large).padding(.top, 8)
                HStack {
                    Text("Часто спрашивают").font(F.h2)
                    Spacer()
                    Button { s.showToast() } label: { Text("FAQ").font(F.body).foregroundStyle(T.blue) }
                }
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(alignment: .top, spacing: 14) {
                        ForEach(faq, id: \.0) { f in
                            Button { f.1 == "building.columns.fill" ? askAgent("Что такое облигации и чем они отличаются от вклада?") : s.showToast() } label: {
                                VStack(spacing: 8) {
                                    Image(systemName: f.1).font(.system(size: 30, weight: .semibold)).foregroundStyle(.white)
                                        .frame(width: 76, height: 76).background(Circle().fill(Color(hex: f.2)))
                                    Text(f.0).font(.app(14)).foregroundStyle(.white).multilineTextAlignment(.center).lineLimit(2)
                                }
                                .frame(width: 86)
                            }
                            .buttonStyle(PressStyle())
                        }
                    }
                }
                .padding(.horizontal, -16).contentMargins(.horizontal, 16, for: .scrollContent)

                VStack(spacing: 0) {
                    AgentChatRow()
                    Button { s.showToast() } label: {
                        ChatListRow(ava: AnyView(icon("gift.fill", 0x7A6CF0)), title: "Розыгрыш призов", date: "6 дек. 2025",
                            text: "Разыгрываем денежные призы среди инвесторов — условия внутри", badge: 1)
                    }
                    .buttonStyle(PressStyle())
                    Button { s.showToast() } label: {
                        ChatListRow(ava: AnyView(icon("headphones", 0x3A3A3C)), title: "Поддержка", date: "30 сент. 2025",
                            text: "Ответим на вопросы по счёту, сделкам и налогам", badge: 0)
                    }
                    .buttonStyle(PressStyle())
                }
                .padding(.top, 8)
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .padding(.top, 1)
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
    }

    private func askAgent(_ q: String) {
        shell.chatPath.append(.agent(.chat))
        s.chatSend(q)
    }

    private func icon(_ name: String, _ hex: UInt32) -> some View {
        Image(systemName: name).font(.system(size: 24, weight: .semibold)).foregroundStyle(.white)
            .frame(width: 56, height: 56).background(Circle().fill(Color(hex: hex)))
    }
}
