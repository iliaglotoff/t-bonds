import SwiftUI

// Блоки раздела «Профиль» по образцу профиля в Т-Инвестициях:
// строка заголовка вложенного экрана и плитка с названием, пояснением и знаком в белом круге.

/// Заголовок вложенного экрана: «назад» слева, название по центру.
struct ScreenBar: View {
    let title: String
    var disabled = false
    /// Своё действие «назад», если экрану нужно сначала что-то спросить.
    var back: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        ZStack {
            Text(title).font(.app(17, .semibold)).lineLimit(1).padding(.horizontal, 48)
                .accessibilityAddTraits(.isHeader)
            HStack {
                Button { if let back { back() } else { dismiss() } } label: {
                    Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold))
                        .frame(width: 44, height: 44, alignment: .leading)
                }
                .buttonStyle(.plain).accessibilityLabel("Назад").disabled(disabled)
                Spacer()
            }
        }
        .foregroundStyle(.white)
        .frame(height: 44).padding(.horizontal, 16)
        .background(Color.black.ignoresSafeArea(edges: .top))
    }
}

extension View {
    /// Вложенный экран раздела: системная панель скрыта, сверху своя строка с названием.
    func screenBar(_ title: String, disabled: Bool = false, back: (() -> Void)? = nil) -> some View {
        toolbar(.hidden, for: .navigationBar).navigationBarBackButtonHidden(true)
            .safeAreaInset(edge: .top, spacing: 0) { ScreenBar(title: title, disabled: disabled, back: back) }
    }
}

/// Плитка раздела: название, пояснение и знак в белом круге справа.
struct HubTile: View {
    let title: String
    let subtitle: String
    let icon: String
    /// Плитка ждёт действия клиента: пояснение выделено.
    var attention = false
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 5) {
                    // Длинное название на узком экране чуть сжимается, а не уходит на вторую строку.
                    Text(title).font(F.h3).foregroundStyle(.white).lineLimit(1).minimumScaleFactor(0.85)
                    Text(subtitle).font(F.sm).foregroundStyle(attention ? T.orange : T.muted)
                }
                .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Image(systemName: icon).font(.system(size: 18, weight: .semibold)).foregroundStyle(Color(hex: 0x1C1C1E))
                    .frame(width: 44, height: 44).background(Circle().fill(.white))
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 20).padding(.vertical, 18)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(T.card)
            .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        }
        .buttonStyle(PressStyle())
        .accessibilityElement(children: .combine)
    }
}
