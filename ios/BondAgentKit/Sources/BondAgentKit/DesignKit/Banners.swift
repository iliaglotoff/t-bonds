import SwiftUI
import UIKit

// Баннеры каталога и иллюстрации к ним, нарисованные кодом.

public enum BannerArt { case none, coinsFlag, agent, chat }

struct Coin: View {
    var w: CGFloat
    var body: some View {
        let h = w * 0.40, t = w * 0.13
        ZStack {
            Ellipse().fill(Color(hex: 0xA8820C)).frame(width: w, height: h).offset(y: t)
            Rectangle().fill(LinearGradient(colors: [Color(hex: 0xB08A10), Color(hex: 0xE2B614), Color(hex: 0xA8820C)], startPoint: .leading, endPoint: .trailing))
                .frame(width: w, height: t).offset(y: t / 2)
            Ellipse().fill(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xF4C614)], startPoint: .topLeading, endPoint: .bottomTrailing))
                .frame(width: w, height: h)
            Ellipse().stroke(Color(hex: 0xD9AC0C), lineWidth: w * 0.022).frame(width: w * 0.76, height: h * 0.74)
        }
        .frame(width: w, height: h + t)
    }
}

public struct CoinStack: View {
    var n: Int
    var w: CGFloat
    public init(n: Int, w: CGFloat) {
        self.n = n
        self.w = w
    }
    public var body: some View {
        let step = w * 0.15
        ZStack(alignment: .bottom) {
            ForEach(0..<n, id: \.self) { i in Coin(w: w).offset(y: -CGFloat(i) * step) }
        }
        .frame(width: w, height: w * 0.53 + CGFloat(n - 1) * step, alignment: .bottom)
    }
}

struct BannerArtView: View {
    let art: BannerArt
    var body: some View {
        switch art {
        case .none: EmptyView()
        case .coinsFlag:
            ZStack(alignment: .bottom) {
                CoinStack(n: 3, w: 150).offset(x: -78, y: -6)
                CoinStack(n: 6, w: 160).offset(x: 34, y: -22)
                CoinStack(n: 2, w: 150).offset(x: 122, y: 4)
                ZStack(alignment: .topLeading) {
                    Rectangle().fill(LinearGradient(colors: [Color(hex: 0xE8E8EC), Color(hex: 0x8E8E93)], startPoint: .leading, endPoint: .trailing)).frame(width: 5, height: 150)
                    Path { p in p.move(to: CGPoint(x: 5, y: 4)); p.addLine(to: CGPoint(x: 82, y: 34)); p.addLine(to: CGPoint(x: 5, y: 66)); p.closeSubpath() }
                        .fill(LinearGradient(colors: [Color(hex: 0xA0A0A6), Color(hex: 0x5C5C61)], startPoint: .top, endPoint: .bottom))
                }
                .frame(width: 84, height: 150, alignment: .topLeading).offset(x: 72, y: -150)
            }
            .shadow(color: .black.opacity(0.25), radius: 16, y: 12)
        case .agent:
            ZStack(alignment: .bottom) {
                CoinStack(n: 5, w: 150).offset(x: -60, y: -4)
                CoinStack(n: 2, w: 150).offset(x: 78, y: 6)
                ZStack {
                    RoundedRectangle(cornerRadius: 34, style: .continuous)
                        .fill(LinearGradient(colors: [Color(hex: 0x4A4A4F), Color(hex: 0x232326)], startPoint: .top, endPoint: .bottom))
                        .frame(width: 132, height: 132)
                    RoundedRectangle(cornerRadius: 34, style: .continuous).stroke(Color.white.opacity(0.18), lineWidth: 1.5).frame(width: 132, height: 132)
                    Text("₽").font(.app(78, .bold)).foregroundStyle(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xF4C614)], startPoint: .top, endPoint: .bottom))
                }
                .rotationEffect(.degrees(-8)).offset(x: 62, y: -118)
            }
            .shadow(color: .black.opacity(0.3), radius: 16, y: 12)
        case .chat:
            ZStack {
                RoundedRectangle(cornerRadius: 40, style: .continuous)
                    .fill(LinearGradient(colors: [Color(hex: 0xFFE868), Color(hex: 0xEFC010)], startPoint: .top, endPoint: .bottom))
                    .frame(width: 210, height: 140).offset(x: 24, y: -18)
                VStack(alignment: .leading, spacing: 12) {
                    Capsule().fill(Color.black.opacity(0.75)).frame(width: 120, height: 10)
                    Capsule().fill(Color.black.opacity(0.4)).frame(width: 84, height: 10)
                }.offset(x: 4, y: -18)
                RoundedRectangle(cornerRadius: 30, style: .continuous)
                    .fill(LinearGradient(colors: [Color(hex: 0x56565B), Color(hex: 0x2A2A2D)], startPoint: .top, endPoint: .bottom))
                    .frame(width: 150, height: 96).offset(x: -70, y: 70)
                CoinStack(n: 3, w: 120).offset(x: 96, y: 96)
            }
            .offset(y: -46)
            .shadow(color: .black.opacity(0.3), radius: 16, y: 12)
        }
    }
}

/// Баннер как в «Начать инвестировать — просто»: надпись сверху, картинка, заголовок и подпись снизу.
public struct Banner: View {
    let eyebrow: String, title: String, sub: String
    let gold: Bool
    var art: BannerArt = .none
    var tall = false
    public init(eyebrow: String, title: String, sub: String, gold: Bool, art: BannerArt = .none, tall: Bool = false) {
        self.eyebrow = eyebrow
        self.title = title
        self.sub = sub
        self.gold = gold
        self.art = art
        self.tall = tall
    }
    public var body: some View {
        ZStack(alignment: .bottomLeading) {
            LinearGradient(colors: gold ? [Color(hex: 0x6A5814), Color(hex: 0x37301A), Color(hex: 0x1C1C1E)] : [Color(hex: 0x55555A), Color(hex: 0x8C8C91), Color(hex: 0xBDBDC2)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            if art != .none {
                BannerArtView(art: art).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center).offset(x: 40, y: tall ? 10 : 30)
            }
            LinearGradient(colors: [.clear, .black.opacity(gold ? 0.55 : 0.42)], startPoint: .center, endPoint: .bottom)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.app(tall ? 26 : 24, .bold)).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                Text(sub).font(.app(15)).multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
            }
            .foregroundStyle(.white).padding(18)
        }
        .overlay(alignment: .topLeading) {
            Text(eyebrow).font(.app(13)).kerning(0.4).foregroundStyle(Color.white.opacity(0.92)).padding(18)
        }
        .frame(maxWidth: .infinity).frame(height: tall ? 400 : 190)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
    }
}

// MARK: - Что купить
