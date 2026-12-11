import SwiftUI
import UIKit

// Иллюстрации целей — готовые картинки Т-Банка с его сайта, уже на светлой плитке, как в списках продуктов банка.
// Источники: страницы «Инвестиции» (образование, подушка безопасности, своя цель), «Ипотека» (квартира),
// «Автокредит» (машина) и «Путешествия» (путешествие). Пропорции плитки сняты со снимка Т-Банка: 89 × 57 pt.

enum GoalImages {
    /// Ширина плитки к высоте.
    static let aspect: CGFloat = 89.0 / 57.0
    /// Цвет плитки: виден, если картинки нет.
    static let tile: UInt32 = 0xF3F4F6
    private static var cache: [GoalKind: UIImage] = [:]

    static func name(_ kind: GoalKind) -> String { "goal-\(kind.rawValue)" }

    @MainActor static func image(_ kind: GoalKind) -> UIImage? {
        if let hit = cache[kind] { return hit }
        guard let path = Bundle.module.path(forResource: name(kind), ofType: "png"), let image = UIImage(contentsOfFile: path) else { return nil }
        cache[kind] = image
        return image
    }
}

/// Плитка с иллюстрацией цели.
struct GoalPicture: View {
    let kind: GoalKind
    var width: CGFloat = 89

    var body: some View {
        ZStack {
            Color(hex: GoalImages.tile)
            if let image = GoalImages.image(kind) { Image(uiImage: image).resizable().scaledToFill() }
        }
        .frame(width: width, height: width / GoalImages.aspect)
        .clipShape(RoundedRectangle(cornerRadius: width * 8 / 89, style: .continuous))
        .accessibilityHidden(true)
    }
}
