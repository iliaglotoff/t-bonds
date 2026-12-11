import SwiftUI

// Анкета инвестиционного профиля: один вопрос на экран, счётчик шагов, результат с подтверждением.

struct QuestionnaireView: View {
    @EnvironmentObject var s: AppStore
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var leaving = false
    @State private var pendingStep: QuizStep?

    var body: some View {
        let step = s.quiz.current
        let total = QuizStep.allCases.count
        VStack(spacing: 0) {
            HStack {
                if s.quiz.step > 0 {
                    Button { withAnimation(.easeOut(duration: 0.2)) { s.quizBack() } } label: {
                        Image(systemName: "arrow.left").font(.system(size: 21, weight: .medium)).foregroundStyle(.white)
                            .frame(width: 44, height: 44, alignment: .leading)
                    }.buttonStyle(.plain).accessibilityLabel("Назад")
                }
                Spacer()
                Button("Закрыть") { pendingStep = nil; leaving = true }.font(.app(17)).foregroundStyle(T.blue)
            }
            .frame(height: 44).padding(.horizontal, 16)
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color(hex: 0x2C2C2E))
                    Capsule().fill(T.blue).frame(width: g.size.width * CGFloat(s.quiz.step + 1) / CGFloat(total))
                }
            }
            .frame(height: 8).padding(.horizontal, 16).padding(.top, 14)
            .animation(.easeOut(duration: 0.25), value: s.quiz.step)

            ScrollView {
                VStack(alignment: .leading, spacing: 26) {
                    HStack(alignment: .top, spacing: 12) {
                        Text(step.title).font(.app(30, .bold)).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Text("\(s.quiz.step + 1)/\(total)").font(.app(15)).foregroundStyle(T.muted).padding(.top, 10)
                    }
                    options(step)
                }
                .padding(.horizontal, 16).padding(.top, 26).padding(.bottom, 24)
                .id(step)
                .transition(.opacity)
            }
            .scrollIndicators(.hidden)
            .simultaneousGesture(DragGesture(minimumDistance: 20).onEnded { drag in
                let dx = drag.translation.width
                guard abs(dx) > 1.6 * abs(drag.translation.height),
                      abs(dx) > 64 || abs(drag.velocity.width) > 550 else { return }
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.2)) {
                    if dx > 0 { s.quizBack() }
                    else if s.quiz.canGoOn, s.quiz.step < total - 1 { s.quizNext() }
                }
            })
        }
        .background(Color.black)
        .toolbar(.hidden, for: .navigationBar)
        .safeAreaInset(edge: .bottom) {
            Dock {
                PrimaryButton("Далее", disabled: !s.quiz.canGoOn) {
                    advance(from: step)
                }
            }
        }
        .task(id: pendingStep) {
            guard let selected = pendingStep else { return }
            // Выбранный ответ успевает показаться отмеченным: при 230 мс отметку было не разглядеть.
            do { try await Task.sleep(for: .milliseconds(450)) } catch { return }
            guard pendingStep == selected else { return }
            advance(from: selected)
        }
        .onChange(of: step) { _, _ in pendingStep = nil }
        .onDisappear { pendingStep = nil }
        .alert("Прервать определение профиля?", isPresented: $leaving) {
            Button("Остаться", role: .cancel) {}
            Button("Прервать") { s.closeOnboarding(toCatalog: false) }
        }
        .interactiveDismissDisabled()
    }

    private func advance(from step: QuizStep) {
        guard s.quiz.current == step, s.quiz.canGoOn, !leaving, s.obPath.last != .result else { return }
        pendingStep = nil
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.2)) { s.quizNext() }
    }

    private func options(_ step: QuizStep) -> some View {
        VStack(spacing: 10) {
            ForEach(s.quiz.options(for: step)) { o in
                let on = s.quiz.picked(step).contains(o.id)
                Button {
                    guard s.quiz.current == step, pendingStep == nil else { return }
                    s.quiz.pick(o.id)
                    if !step.multi { pendingStep = step }
                } label: {
                    HStack(spacing: 14) {
                        HStack(alignment: .center, spacing: 8) {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(o.label).font(.app(17)).foregroundStyle(.white).multilineTextAlignment(.leading)
                                if let detail = o.detail {
                                    Text(detail).font(.app(14)).foregroundStyle(T.muted).multilineTextAlignment(.leading)
                                }
                            }
                            if step.recommendedOption == o.id {
                                Text("Рекомендуется")
                                    .font(.app(13, .medium))
                                    .foregroundStyle(T.blue)
                                    .padding(.horizontal, 8).padding(.vertical, 3)
                                    .background(T.blue.opacity(0.15), in: Capsule())
                            }
                        }
                        Spacer(minLength: 8)
                        PickMark(on: on, square: step.multi)
                    }
                    .padding(.horizontal, 20).padding(.vertical, o.detail == nil ? 20 : 14)
                    .frame(maxWidth: .infinity)
                    .background(T.card).clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(T.blue, lineWidth: on ? 2 : 0))
                    .contentShape(Rectangle())
                }.buttonStyle(PressStyle())
            }
        }
    }
}

/// Отметка варианта: кружок, если ответ один; квадрат, если можно несколько.
struct PickMark: View {
    let on: Bool
    var square = false
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: square ? 7 : 13, style: .continuous)
        ZStack {
            shape.fill(on ? T.blue : Color.clear)
            shape.strokeBorder(on ? T.blue : Color(hex: 0x5A5A5E), lineWidth: 2)
            if on { Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)).foregroundStyle(.white) }
        }
        .frame(width: 26, height: 26)
    }
}

/// Результат анкеты: профиль, который клиент подтверждает или проходит заново.
struct ProfileResultView: View {
    @EnvironmentObject var s: AppStore
    var body: some View {
        let r = assessProfile(s.quiz)
        ProfileKindPage(kind: r.kind, subtitle: "Ваш инвестиционный профиль", note: r.why) {
            Dock {
            if let error = s.profileSaveError {
                Text(error).font(F.sm).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true)
            }
            PrimaryButton(s.profileSaving ? "Сохраняем профиль…" : "Сохранить профиль", disabled: s.profileSaving) {
                Task { await s.profileConfirm() }
            }
            SecondaryButton("Пройти заново") { s.startOnboarding() }.disabled(s.profileSaving)
            }
        .interactiveDismissDisabled(s.profileSaving)
        }
    }
}
