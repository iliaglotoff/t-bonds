import SwiftUI
import UIKit
import CoreText

// Шрифт интерфейса. Фирменный шрифт Т-Инвестиций закрыт, поэтому берём близкий по форме
// открытый Onest (SIL OFL 1.1, Fonts/OFL-Onest.txt): широкий, мягкий, без резких засечек.
// Жирность ниже системной, как в приложении банка: заголовки полужирные, крупные цифры — bold.
/// Шрифт лежит в ресурсах пакета; при сборке исходников без SwiftPM — в бандле приложения.
#if SWIFT_PACKAGE
private let fontBundle = Bundle.module
#else
private let fontBundle = Bundle.main
#endif

public enum AppFont {
    private static let base: CTFontDescriptor? = {
        guard let url = fontBundle.url(forResource: "Onest", withExtension: "ttf"),
              let ds = CTFontManagerCreateFontDescriptorsFromURL(url as CFURL) as? [CTFontDescriptor] else { return nil }
        return ds.first
    }()
    private static var cache: [String: UIFont] = [:]
    private static let lock = NSLock()

    /// Значение оси wght для веса SwiftUI. Крупный текст чуть плотнее, мелкий — легче.
    static func wght(_ w: Font.Weight, _ size: CGFloat) -> CGFloat {
        switch w {
        case .ultraLight, .thin: return 250
        case .light: return 320
        case .medium: return 500
        case .semibold: return size >= 22 ? 620 : 580
        case .bold: return size >= 28 ? 700 : 640
        case .heavy, .black: return 760
        default: return 400
        }
    }

    public static func ui(_ size: CGFloat, _ w: Font.Weight = .regular) -> UIFont {
        let v = wght(w, size)
        let key = "\(size)|\(v)"
        lock.lock(); defer { lock.unlock() }
        if let f = cache[key] { return f }
        guard let base else { return .systemFont(ofSize: size) }
        let d = CTFontDescriptorCreateCopyWithVariation(base, 0x77676874 as CFNumber, v) // 'wght'
        let f = CTFontCreateWithFontDescriptor(d, size, nil) as UIFont
        cache[key] = f
        return f
    }
}

extension Font {
    public static func app(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font { Font(AppFont.ui(size, weight)) }
}
