import SwiftUI

// «Мой профиль»: тип инвестиционного профиля, ограничения, поручения агенту и справка о профилях.

/// Страница с цветной шапкой и чёрным листом под ней.
/// Пока шапка на экране, стрелка «назад» лежит на ней; когда лист доезжает до верха, появляется чёрная строка с названием.
struct HeroPage<Backdrop: View, Hero: View, Content: View>: View {
    let title: String
    var darkArrow = false
    @ViewBuilder var backdrop: Backdrop
    @ViewBuilder var hero: Hero
    @ViewBuilder var content: Content
    @State private var collapsed = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        ScrollView {
            VStack(spacing: -30) {
                hero.frame(maxWidth: .infinity)
                    .background { backdrop }
                    .clipped()
                VStack(spacing: 14) { content }
                    .padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 24)
                    .frame(maxWidth: .infinity)
                    .background(Color.black)
                    .clipShape(UnevenRoundedRectangle(topLeadingRadius: 30, topTrailingRadius: 30, style: .continuous))
            }
            .containerRelativeFrame(.horizontal)
        }
        .scrollIndicators(.hidden)
        .onScrollGeometryChange(for: Bool.self) { g in g.contentOffset.y + g.contentInsets.top > 250 } action: { _, v in
            withAnimation(.easeOut(duration: 0.18)) { collapsed = v }
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .overlay(alignment: .top) {
            ZStack {
                if collapsed { Text(title).font(.app(17, .semibold)).foregroundStyle(.white).transition(.opacity) }
                HStack {
                    Button { dismiss() } label: {
                        Image(systemName: "arrow.left").font(.system(size: 21, weight: .medium))
                            .foregroundStyle(darkArrow && !collapsed ? Color.black.opacity(0.8) : .white)
                            .frame(width: 44, height: 44, alignment: .leading)
                    }.buttonStyle(.plain).accessibilityLabel("Назад")
                    Spacer()
                }
            }
            .frame(height: 44).padding(.horizontal, 16)
            .background { if collapsed { Color.black.ignoresSafeArea(edges: .top) } }
        }
    }
}

/// Кнопка «назад» для страниц без шапки.
struct HeroBack: View {
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        Button { dismiss() } label: {
            Image(systemName: "arrow.left").font(.system(size: 21, weight: .medium)).foregroundStyle(.white)
                .frame(width: 44, height: 44, alignment: .leading)
        }
        .buttonStyle(.plain).accessibilityLabel("Назад")
        .padding(.horizontal, 16)
    }
}

// MARK: - Мой профиль

private enum ProfileFAQ: String, Identifiable { case howLong, howUpdate; var id: String { rawValue } }

struct ProfileHubView: View {
    @EnvironmentObject var s: AppStore
    @State private var faq: ProfileFAQ?
    @State private var editKey: RuleKey?

    var body: some View {
        let kind = s.decl?.kind
        HeroPage(title: "Мой профиль") {
            Color.black
        } hero: {
            hero(kind)
        } content: {
            Card(spacing: 14) {
                Text("Инвестиционный профиль").font(F.h3)
                Button { if let kind { s.open(.profileKind(kind.rawValue)) } else { s.startOnboarding() } } label: {
                    HStack(spacing: 14) {
                        if let kind { ArtImage(art: .medal(kind), size: 46) }
                        else { Image(systemName: "questionmark").font(.system(size: 17, weight: .semibold)).foregroundStyle(T.muted)
                            .frame(width: 46, height: 46).background(Circle().fill(T.card2)) }
                        Text(kind?.name ?? "Не определён").font(.app(18)).foregroundStyle(kind == nil ? T.muted : .white)
                        Spacer(minLength: 8)
                        Image(systemName: "chevron.right").font(.system(size: 15, weight: .semibold)).foregroundStyle(.white)
                    }
                    .contentShape(Rectangle())
                }.buttonStyle(PressStyle())
                if kind != nil {
                    SecondaryButton("Пройти анкету заново") { s.startOnboarding() }
                }
            }
            if kind != nil, let d = s.decl {
                Card(padding: 20, spacing: 0) {
                    Text("Ограничения").font(F.h3).padding(.bottom, 4)
                    ForEach(RuleKey.profileKeys) { k in
                        Button { s.draft = d; editKey = k } label: { KVRow(label: k.label, value: k.value(d), chevron: true) }.buttonStyle(.plain)
                        if k != RuleKey.profileKeys.last { Divider2() }
                    }
                }
                profileQuestions
            }
            QACard(title: "Вопросы о профиле", about: "о профиле", onAsk: { s.askOwnQuestion() }) {
                faqRow("Виды профилей", "Какие бывают и чем отличаются") { s.open(.profileKinds) }
                faqRow("Срок действия", "Профиль не устаревает") { faq = .howLong }
                faqRow("Обновление профиля", "Когда пройти анкету заново") { faq = .howUpdate }
            }
        }
        .safeAreaInset(edge: .bottom) {
            if kind == nil { Dock { PrimaryButton("Определить профиль") { s.startOnboarding() } } }
            else if s.decl?.confirmed == false { Dock { PrimaryButton("Подтвердить профиль") { s.profileConfirmDraft() } } }
            else { Dock { PrimaryButton(s.hasPortfolio ? "Вложить свободные средства" : "Собрать портфель") { s.startPortfolioSetup() } } }
        }
        .sheet(item: $faq) { f in
            FAQSheet(title: f == .howLong ? "Как долго действует мой профиль?" : "Как обновить профиль?",
                     text: f == .howLong
                        ? "Он не устаревает. Агент придерживается профиля, пока вы сами не решите его обновить.\n\nЕсли цели или отношение к риску изменились, пройдите анкету заново."
                        : "Пройдите анкету заново. Если новый профиль отличается от прежнего, агент сверит с ним портфель и предложит изменения.",
                     button: f == .howLong ? "Понятно" : "Обновить профиль") {
                faq = nil
                if f == .howUpdate { DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { s.startOnboarding() } }
            }
            .fittedSheet().presentationBackground(T.card).presentationDragIndicator(.visible)
        }
        .sheet(item: $editKey, onDismiss: { s.profileSaveEdits() }) { k in
            EditSheet(key: k).environmentObject(s)
                .fittedSheet(limit: SheetSize.tall)
                .presentationBackground(T.card)
        }
    }

    private func hero(_ kind: ProfileKind?) -> some View {
        VStack(spacing: 0) {
            ProfileGauge(level: kind?.level ?? 0)
                .frame(width: 224, height: 224)
                .background {
                    RadialGradient(colors: [T.yellow.opacity(0.24), T.yellow.opacity(0.07), .clear],
                                   center: .center, startRadius: 30, endRadius: 290)
                        .frame(width: 580, height: 580)
                        .allowsHitTesting(false)
                }
                .padding(.top, 42)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(kind.map { "Уровень риска \($0.level) из 7" } ?? "Профиль не определен")
            Text("Мой профиль").font(.app(30, .bold)).foregroundStyle(.white).padding(.top, 4)
            HStack(spacing: 8) {
                Button { s.openProfileChat("Подбери облигации по моему профилю") } label: {
                    heroTile("square.stack.3d.up.fill", "Подберет\nоблигации")
                }
                Button { s.openProfileChat("Когда и сколько купонов придет по моему портфелю?") } label: {
                    heroTile("calendar", "Посчитает\nвыплаты")
                }
                Button { s.openProfileChat("Какие риски сейчас есть в моем портфеле?") } label: {
                    heroTile("bell.fill", "Предупредит\nо рисках")
                }
            }
            .buttonStyle(PressStyle())
            .padding(.horizontal, 16).padding(.top, 18).padding(.bottom, 38)
        }
        .frame(maxWidth: .infinity)
    }

    private func heroTile(_ icon: String, _ text: String) -> some View {
        VStack(spacing: 6) {
            Image(systemName: icon).font(.system(size: 17, weight: .semibold))
            Text(text).font(.app(14)).multilineTextAlignment(.center).lineSpacing(1)
        }
        .foregroundStyle(.white)
        .frame(maxWidth: .infinity, minHeight: 88)
        .background(T.card).clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    private func faqRow(_ title: String, _ sub: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { QARow(title: title, sub: sub) }.buttonStyle(.plain)
    }

    private var profileQuestions: some View {
        return Card(padding: 20, spacing: 14) {
            Text("Поручения агенту").font(F.h3)
            VStack(spacing: 8) {
                ForEach(profileChatSuggestions(s.chat), id: \.title) { suggestion in
                    Button { s.openProfileChat(suggestion.prompt) } label: {
                        HStack {
                            Text(suggestion.title).font(.app(16)).foregroundStyle(.white).multilineTextAlignment(.leading)
                            Spacer(minLength: 8)
                            Image(systemName: "arrow.up.right").font(.system(size: 13, weight: .semibold)).foregroundStyle(T.muted)
                        }
                        .padding(.horizontal, 16).padding(.vertical, 10).frame(minHeight: 48)
                        .background(T.card2).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }.buttonStyle(PressStyle())
                }
            }
            CardButton("Свой запрос") { s.openProfileChat() }
        }
    }

}

struct FAQSheet: View {
    let title: String
    let text: String
    let button: String
    let action: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.app(24, .bold)).fixedSize(horizontal: false, vertical: true).padding(.top, 30)
            Text(text).font(.app(17)).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            PrimaryButton(button, action: action)
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
    }
}

// MARK: - Какие бывают профили

struct ProfileKindsView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Text("Какие бывают профили?").font(.app(30, .bold)).fixedSize(horizontal: false, vertical: true)
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 14), GridItem(.flexible())], spacing: 14) {
                    ForEach(ProfileKind.allCases) { k in
                        Button { s.open(.profileKind(k.rawValue)) } label: {
                            ZStack(alignment: .bottomTrailing) {
                                T.card
                                RadialGradient(colors: [k.tint.opacity(0.5), .clear], center: UnitPoint(x: 0.82, y: 0.86), startRadius: 0, endRadius: 96)
                                ArtImage(art: .medal(k), size: 78).offset(x: 8, y: 10)
                                Text(k.name).font(.app(16)).foregroundStyle(.white).multilineTextAlignment(.leading)
                                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).padding(14)
                            }
                            .frame(height: 124)
                            .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                        }.buttonStyle(PressStyle())
                    }
                }
            }
            .padding(.horizontal, 16).padding(.bottom, 24)
        }
        .scrollIndicators(.hidden)
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .top) { HStack { HeroBack(); Spacer() }.background(Color.black) }
    }
}

// MARK: - Страница профиля

/// Профиль крупно: медаль в его цвете, «Ваша цель», «Допустимый риск». Тот же экран показывает результат анкеты.
struct ProfileKindPage<Footer: View>: View {
    let kind: ProfileKind
    var subtitle = "Инвестпрофиль"
    /// Почему профиль осторожнее выбранного на шкале.
    var note: String? = nil
    @ViewBuilder var footer: Footer

    var body: some View {
        HeroPage(title: kind.name) {
            ZStack {
                Color.black
                LinearGradient(stops: [.init(color: kind.tint.opacity(0.6), location: 0), .init(color: kind.tint.opacity(0.55), location: 0.66),
                                       .init(color: kind.tint.opacity(0.2), location: 0.84), .init(color: .clear, location: 1)],
                               startPoint: .topTrailing, endPoint: .bottomLeading)
            }
        } hero: {
            ZStack(alignment: .bottom) {
                ArtImage(art: .medal(kind), size: 330, floats: true)
                    .frame(maxWidth: .infinity, alignment: .trailing).offset(x: 62, y: -66)
                VStack(spacing: 8) {
                    Text(kind.name).font(.app(30, .bold)).multilineTextAlignment(.center).minimumScaleFactor(0.8)
                    Text(subtitle).font(.app(17)).foregroundStyle(Color.white.opacity(0.78))
                }
                .foregroundStyle(.white).padding(.horizontal, 16).padding(.bottom, 58)
            }
            .frame(height: 400)
        } content: {
            if let note {
                HStack(alignment: .top, spacing: 12) {
                    Image(systemName: "info.circle.fill").font(.system(size: 20)).foregroundStyle(T.orange)
                    Text("Профиль осторожнее выбранного на шкале: \(note).").font(.app(15)).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                }
                .padding(18).background(T.ysoft).clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
            }
            Card(spacing: 8) {
                Text("Ваша цель").font(.app(19, .bold))
                Text(kind.goal).font(.app(17)).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
            }
            Card(spacing: 8) {
                Text("Допустимый риск").font(.app(19, .bold))
                Text(kind.riskText).font(.app(17)).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
            }
        }
        .safeAreaInset(edge: .bottom) { footer }
    }
}

extension ProfileKindPage where Footer == EmptyView {
    init(kind: ProfileKind) { self.init(kind: kind) { EmptyView() } }
}

struct ProfileDetailsView: View {
    @EnvironmentObject var s: AppStore
    let kind: ProfileKind
    var body: some View {
        ProfileKindPage(kind: kind) {
            if s.decl?.kind == kind {
                Dock { PrimaryButton("Пройти анкету заново") { s.startOnboarding() } }
            }
        }
    }
}
