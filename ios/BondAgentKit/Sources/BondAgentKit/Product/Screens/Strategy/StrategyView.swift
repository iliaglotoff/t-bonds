import SwiftUI
import UIKit

// Главный экран продукта. Что на нём — зависит от того, где клиент:
// профиля нет — страница о продукте; профиль есть, портфеля нет — «Мой профиль»; портфель есть — сам портфель.

struct ProductView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        if s.decl?.kind == nil { MarketingView() }
        else if s.hasPortfolio { if s.beOnline { SandboxPortfolioView() } else { AccountView() } }
        else { ProfileHubView() }
    }
}

// MARK: - Страница о продукте (первый контакт)

struct MarketingView: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.dismiss) private var dismiss
    @State private var terms = false
    private let logos = ["minfin.png", "RU0007661625.png", "RU0009029540.png", "RU0007775219.png"]

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                hero
                Card(spacing: 12) {
                    Text("Что важно знать").font(F.h3).padding(.bottom, 2)
                    HStack(alignment: .top, spacing: 12) {
                        VStack(spacing: 12) {
                            tile("7 профилей", "От ОФЗ до высокодоходных облигаций", height: 176) { scale }
                            tile("\(QuizStep.allCases.count) вопросов", "И профиль готов", height: 104)
                        }
                        VStack(spacing: 12) {
                            tile("1 000 ₽", "Достаточно для старта", height: 104)
                            tile("Каждый день", "Проверка рейтингов, доходности и оферт", height: 176) { watch }
                        }
                    }
                    HStack(spacing: 10) {
                        Text("ОФЗ и компании").font(.app(17, .semibold))
                        Spacer(minLength: 8)
                        HStack(spacing: -12) {
                            ForEach(logos, id: \.self) { l in
                                BrandLogo(logo: l, size: 40) { Circle().fill(T.opt) }
                                    .overlay(Circle().stroke(T.card2, lineWidth: 2))
                            }
                        }
                    }
                    .padding(.horizontal, 18).frame(minHeight: 68)
                    .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                    CardButton("Какие бывают профили") { s.open(.profileKinds) }
                }
                Card(spacing: 20) {
                    Text("Как это работает").font(F.h3)
                    row("person.crop.circle.badge.checkmark", "Профиль вместо готовой стратегии", "Цель, срок и риск задаёте вы")
                    row("square.stack.3d.up.fill", "Портфель под профиль", "Агент подберёт облигации по рейтингу и сроку")
                    row("bell.badge.fill", "Агент следит за бумагами", "Заметит снижение рейтинга или доходности и предложит замену")
                    row("hand.tap.fill", "Сделки только с вашего согласия", "Каждое изменение подтверждаете вы")
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 110)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .top) {
            HStack {
                Button { dismiss() } label: {
                    Image(systemName: "chevron.left").font(.system(size: 21, weight: .semibold)).frame(width: 44, height: 44, alignment: .leading)
                }.accessibilityLabel("Назад")
                Spacer()
                Button { s.toggleFavorite("agent") } label: {
                    Image(systemName: s.isFavorite("agent") ? "star.fill" : "star").font(.system(size: 20, weight: .semibold)).frame(width: 44, height: 44, alignment: .trailing)
                }.accessibilityLabel("Избранное")
            }
            .buttonStyle(.plain).foregroundStyle(.white).padding(.horizontal, 16).background(Color.black)
        }
        .overlay(alignment: .bottom) {
            FloatDock { PrimaryButton("Подключить T-Bonds") { terms = true } }
        }
        .sheet(isPresented: $terms) {
            TermsSheet { terms = false; DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.startOnboarding() } }
                .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
        }
    }

    private var hero: some View {
        VStack(spacing: 0) {
            ZStack {
                Ellipse().fill(T.yellow.opacity(0.16)).frame(width: 190, height: 26).blur(radius: 16).offset(y: 112)
                ArtImage(art: .coin, size: 236, floats: true)
            }
            .frame(height: 248)
            Text("T-Bonds").font(.app(34, .bold)).padding(.top, 8)
            Text("Агент соберёт портфель облигаций под ваш профиль и будет следить за ним")
                .font(.app(17)).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                .padding(.top, 10).padding(.horizontal, 12).padding(.bottom, 22)
        }
        .frame(maxWidth: .infinity)
    }

    /// Шкала профилей: семь цветов от серебра к красному.
    private var scale: some View {
        HStack(spacing: 5) {
            ForEach(ProfileKind.allCases) { k in
                Capsule().fill(k.tint).frame(height: 26 + CGFloat(k.level) * 5)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
    }

    /// Что проверяет агент: три значка в ряд.
    private var watch: some View {
        HStack(spacing: 8) {
            ForEach(["star.leadinghalf.filled", "percent", "calendar"], id: \.self) { i in
                Group {
                    // Процент — тот же знак, что в «Налогах», а не системный.
                    if i == "percent" { PercentGlyph().fill(.white).frame(width: 16, height: 16) }
                    else { Image(systemName: i).font(.system(size: 15, weight: .semibold)).foregroundStyle(.white) }
                }
                .frame(width: 38, height: 38).background(Circle().fill(T.opt))
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
    }

    private func tile(_ big: String, _ sub: String, height: CGFloat) -> some View { tile(big, sub, height: height) { EmptyView() } }
    private func tile<Extra: View>(_ big: String, _ sub: String, height: CGFloat, @ViewBuilder extra: () -> Extra) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(big).font(.app(18, .semibold)).lineLimit(1).minimumScaleFactor(0.8)
            Text(sub).font(.app(14)).foregroundStyle(Color(hex: 0xC7C7CC)).fixedSize(horizontal: false, vertical: true)
            extra()
        }
        .padding(16)
        .frame(maxWidth: .infinity, minHeight: height, maxHeight: height, alignment: .topLeading)
        .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func row(_ icon: String, _ title: String, _ sub: String) -> some View {
        HStack(alignment: .top, spacing: 16) {
            Image(systemName: icon).font(.system(size: 17, weight: .semibold)).foregroundStyle(.white)
                .frame(width: 44, height: 44).background(Circle().fill(T.card2))
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.app(18, .medium)).fixedSize(horizontal: false, vertical: true)
                Text(sub).font(.app(14)).foregroundStyle(T.muted).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
    }
}

/// «Убедитесь, что вам подходят условия» — перед анкетой.
struct TermsSheet: View {
    let onContinue: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Убедитесь, что вам подходят условия").font(.app(22, .bold)).fixedSize(horizontal: false, vertical: true).padding(.top, 30)
            VStack(alignment: .leading, spacing: 4) {
                Text("— Вкладываете деньги, которые не понадобятся до конца срока")
                Text("— Понимаете, что цена облигаций может временно снижаться")
            }
            .font(.app(17)).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            PrimaryButton("Продолжить", action: onContinue)
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}
