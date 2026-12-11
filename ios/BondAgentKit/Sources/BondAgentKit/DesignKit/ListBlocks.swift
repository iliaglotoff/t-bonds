import SwiftUI

// Блоки списков, общие для экранов оболочки и точек встраивания агента.

/// Плитка в ряду промо каталога.
public struct PromoTile: View {
    let title: String
    var icon: String? = nil
    var art: AnyView? = nil
    let action: () -> Void
    public init(_ title: String, icon: String? = nil, art: AnyView? = nil, _ action: @escaping () -> Void) {
        self.title = title; self.icon = icon; self.art = art; self.action = action
    }
    public var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 0) {
                if let art { art }
                else if let icon {
                    Image(systemName: icon).font(.system(size: 15, weight: .bold)).foregroundStyle(Color(hex: 0xE5E5EA))
                        .frame(width: 32, height: 32).background(Circle().fill(Color(hex: 0x3A3A3C)))
                }
                Spacer(minLength: 0)
                Text(title).font(.app(16, .bold)).foregroundStyle(.white).multilineTextAlignment(.leading).lineSpacing(1)
            }
            .padding(16).frame(width: 144, height: 122, alignment: .leading)
            .background(T.card).clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        }.buttonStyle(PressStyle())
    }
}

/// Шапка счёта на главной: сумма, название со стрелкой и плашка с результатом.
public struct AccountHead: View {
    let value: String
    let delta: String
    let color: Color
    let name: String
    let action: () -> Void
    public init(value: String, delta: String, color: Color, name: String, action: @escaping () -> Void) {
        self.value = value
        self.delta = delta
        self.color = color
        self.name = name
        self.action = action
    }
    public var body: some View {
        Button(action: action) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(value).font(.app(20, .bold))
                    HStack(spacing: 6) {
                        Text(name).font(.app(16))
                        Image(systemName: "chevron.right").font(.system(size: 11, weight: .bold))
                    }
                }
                Spacer()
                Text(delta).font(.app(14, .medium)).foregroundStyle(color)
                    .padding(.horizontal, 9).padding(.vertical, 4).background(T.card2).clipShape(Capsule())
            }
            .foregroundStyle(.white).contentShape(Rectangle())
        }.buttonStyle(PressStyle())
    }
}

/// Строка в списке чатов.
public struct ChatListRow: View {
    let ava: AnyView
    let title: String
    let date: String
    let text: String
    let badge: Int
    var tag = false
    public init(ava: AnyView, title: String, date: String, text: String, badge: Int, tag: Bool = false) {
        self.ava = ava
        self.title = title
        self.date = date
        self.text = text
        self.badge = badge
        self.tag = tag
    }
    public var body: some View {
        HStack(alignment: .top, spacing: 14) {
            ava
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(title).font(F.bodyB).lineLimit(1)
                    if tag { TagView(text: "ИИ", style: .yellow, small: true) }
                    Spacer()
                    Text(date).font(F.sm).foregroundStyle(T.muted)
                }
                HStack(alignment: .top) {
                    Text(text).font(F.sm).foregroundStyle(T.muted).lineLimit(2).multilineTextAlignment(.leading)
                    Spacer(minLength: 8)
                    if badge > 0 {
                        Text("\(badge)").font(.app(14, .semibold)).foregroundStyle(.black)
                            .frame(minWidth: 26, minHeight: 26).background(Circle().fill(T.yellow))
                    }
                }
            }
        }
        .foregroundStyle(.white)
        .padding(.vertical, 10)
        .contentShape(Rectangle())
    }
}
