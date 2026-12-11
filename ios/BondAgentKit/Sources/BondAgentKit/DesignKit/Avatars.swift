import SwiftUI
import UIKit

// Аватары: агент, логотипы бумаг и знаки демо-эмитентов.
// Официальные логотипы берутся там же, где их берёт приложение Т-Инвестиций, — с CDN брендов T-Invest
// по имени `brand.logoName` из InstrumentsService. В проект картинки не копируются.

enum BrandCDN {
    /// `logoName` приходит из API как «vtb.png»; на CDN лежат размеры x160, x320 и x640.
    static func url(_ logo: String) -> URL? {
        let name = logo.hasSuffix(".png") ? String(logo.dropLast(4)) : logo
        return URL(string: "https://invest-brands.cdn-tinkoff.ru/\(name)x160.png")
    }

    private static let cache = NSCache<NSString, UIImage>()
    static func cached(_ logo: String) -> UIImage? { cache.object(forKey: logo as NSString) }
    static func load(_ logo: String) async -> UIImage? {
        if let hit = cached(logo) { return hit }
        guard let u = url(logo), let (data, resp) = try? await URLSession.shared.data(from: u),
              (resp as? HTTPURLResponse)?.statusCode == 200, let img = UIImage(data: data) else { return nil }
        cache.setObject(img, forKey: logo as NSString)
        return img
    }
}

/// Круглый логотип бренда с запасным видом, пока картинка не загрузилась или если её нет.
public struct BrandLogo<Fallback: View>: View {
    let logo: String?
    var size: CGFloat = 48
    @ViewBuilder var fallback: Fallback
    @State private var image: UIImage?

    public init(logo: String?, size: CGFloat = 48, @ViewBuilder fallback: () -> Fallback) {
        self.logo = logo
        self.size = size
        self.fallback = fallback()
    }
    public var body: some View {
        ZStack {
            if let img = image ?? logo.flatMap(BrandCDN.cached) {
                Image(uiImage: img).resizable().scaledToFill()
            } else {
                fallback
            }
        }
        .frame(width: size, height: size).clipShape(Circle())
        .task(id: logo) {
            guard let logo else { image = nil; return }
            image = await BrandCDN.load(logo)
        }
    }
}

// MARK: - Агент

/// Аватар облигационного агента: жёлтый круг и тёмный «визор» с двумя глазами.
public struct AgentAva: View {
    var size: CGFloat = 48
    public init(size: CGFloat = 48) {
        self.size = size
    }
    public var body: some View {
        let s = size
        ZStack {
            Circle().fill(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xF7C600)], startPoint: .top, endPoint: .bottom))
            Capsule().fill(Color(hex: 0x1C1C1E)).frame(width: s * 0.055, height: s * 0.14).offset(y: -s * 0.25)
            Circle().fill(Color(hex: 0x1C1C1E)).frame(width: s * 0.11, height: s * 0.11).offset(y: -s * 0.33)
            RoundedRectangle(cornerRadius: s * 0.15, style: .continuous)
                .fill(LinearGradient(colors: [Color(hex: 0x2E2E31), Color(hex: 0x141416)], startPoint: .top, endPoint: .bottom))
                .frame(width: s * 0.62, height: s * 0.42).offset(y: s * 0.05)
            HStack(spacing: s * 0.13) {
                Capsule().fill(T.yellow).frame(width: s * 0.095, height: s * 0.17)
                Capsule().fill(T.yellow).frame(width: s * 0.095, height: s * 0.17)
            }
            .offset(y: s * 0.05)
        }
        .frame(width: size, height: size).clipShape(Circle())
        .accessibilityHidden(true)
    }
}

// MARK: - Облигации

/// Знак демо-эмитента. Эмитенты в демо-рынке вымышленные, поэтому официальных логотипов у них нет:
/// у каждого свой символ и фирменный цвет.
private let ISSUER_MARKS: [String: (String, UInt32)] = [
    "Энерготранс": ("bolt.fill", 0xF29F05), "Межрегион-Сеть": ("powerplug.fill", 0x1E6FD9), "Энергосбыт-Центр": ("lightbulb.fill", 0xE8732A),
    "Телеком-Линк": ("antenna.radiowaves.left.and.right", 0x7A3FF2),
    "Вектор Лизинг": ("car.fill", 0x00A3A3), "Восток-Лизинг": ("key.fill", 0xD9483B),
    "Северный металл": ("hammer.fill", 0x4A6FA5),
    "Нива-Агро": ("leaf.fill", 0x3E9B2E), "Восток-Агро": ("carrot.fill", 0xE07B1A),
    "Банк Меридиан": ("building.columns.fill", 0x1F3A93), "Финтех-Кредит": ("creditcard.fill", 0x00A372),
    "Ритейл Плюс": ("cart.fill", 0xE0559A),
    "ГородСтрой": ("building.2.fill", 0x8C6D3F), "ДевелопментГрупп": ("house.fill", 0x5A5A8C),
    "Химпром-Юг": ("flask.fill", 0x1FA8C8),
    "ТрансЛогистик": ("shippingbox.fill", 0x2E5FD0), "Порт-Сервис": ("ferry.fill", 0x0E7C86),
    "Нефтесервис": ("drop.fill", 0xC8501A), "Цифра-Холдинг": ("cpu.fill", 0x5B4BE0), "МикроЗайм": ("banknote.fill", 0x9B2C2C),
]

public struct BondAva: View {
    let b: Bond
    var size: CGFloat = 48
    public init(b: Bond, size: CGFloat = 48) {
        self.b = b
        self.size = size
    }
    public var body: some View {
        if b.gov {
            // ОФЗ — настоящий эмитент: официальный логотип Минфина из T-Invest.
            BrandLogo(logo: "minfin", size: size) {
                Text("ОФЗ").font(.app(size * 0.25, .bold)).foregroundStyle(.white)
                    .frame(width: size, height: size).background(Color(hex: 0x00A651))
            }
        } else {
            let mark = ISSUER_MARKS[b.issuer]
            let c = mark.map { Color(hex: $0.1) } ?? avaColor(b.sector)
            ZStack {
                LinearGradient(colors: [c, c.opacity(0.72)], startPoint: .topLeading, endPoint: .bottomTrailing)
                if let mark { Image(systemName: mark.0).font(.system(size: size * 0.40, weight: .bold)).foregroundStyle(.white) }
                else { Text(String(b.issuer.prefix(1))).font(.app(size * 0.36, .bold)).foregroundStyle(.white) }
            }
            .frame(width: size, height: size).clipShape(Circle())
        }
    }
}

/// Аватар позиции из T-Invest: логотип бренда, если он известен, иначе первая буква.
struct InstrumentAva: View {
    let logo: String?
    let title: String
    var size: CGFloat = 48
    var body: some View {
        BrandLogo(logo: logo, size: size) {
            Text(String(title.prefix(1))).font(.app(size * 0.36, .bold)).foregroundStyle(.white)
                .frame(width: size, height: size).background(Color(hex: 0x48484A))
        }
    }
}
