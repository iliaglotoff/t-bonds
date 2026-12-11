import SwiftUI

public struct PINView: View {
    @EnvironmentObject private var store: AppStore
    @State private var digits = ""
    @State private var firstPIN: String?
    @State private var mismatch = false
    @Environment(\.scenePhase) private var phase
    public init() {}
    public var body: some View {
        // On short screens like iPhone SE the full-size layout is taller than the safe area
        // and pushes the avatar under the status bar, so spacing and keys shrink there.
        GeometryReader { geo in
            content(compact: geo.size.height < 720)
        }
        .background(Color.black.ignoresSafeArea())
        .task { if phase == .active { await store.unlockWithBiometrics(automatically: true) } }
        .onChange(of: phase) {
            if phase == .background { digits = ""; firstPIN = nil; mismatch = false }
            if phase == .active { Task { await store.unlockWithBiometrics(automatically: true) } }
        }
    }
    private func content(compact: Bool) -> some View {
        let keyHeight: CGFloat = compact ? 56 : 64
        return TimelineView(.periodic(from: .now, by: 1)) { timeline in
            let seconds = max(0, Int(ceil((store.pinRetryAt ?? .distantPast).timeIntervalSince(timeline.date))))
            VStack(spacing: compact ? 12 : 24) {
                Spacer(minLength: compact ? 8 : 20)
                AgentAva(size: compact ? 48 : 64)
                Text(store.pinNeedsSetup ? (firstPIN == nil ? "Создайте PIN" : "Повторите PIN") : "Введите PIN")
                    .font(.app(28, .semibold))
                Text(store.pinNeedsSetup ? "Четыре цифры для быстрого входа" : "T-Bonds")
                    .font(F.body).foregroundStyle(T.muted)
                HStack(spacing: 18) {
                    ForEach(0..<4) { i in
                        Circle().fill(i < digits.count ? T.yellow : T.card2).frame(width: 14, height: 14)
                    }
                }.padding(.vertical, compact ? 6 : 12).accessibilityLabel("Введено цифр: \(digits.count) из 4")
                Text(seconds > 0 ? "Попробуйте через \(seconds) сек." : mismatch ? "PIN не совпадает. Попробуйте ещё раз" : store.pinError ?? " ")
                    .font(F.sm).foregroundStyle(T.red).multilineTextAlignment(.center).frame(minHeight: compact ? 36 : 44)
                Spacer(minLength: compact ? 4 : 12)
                LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: 3), spacing: compact ? 10 : 12) {
                    ForEach(1...9, id: \.self) { number in key(String(number), disabled: seconds > 0, height: keyHeight) }
                    if !store.pinNeedsSetup, store.biometricLoginAvailable {
                        Button { Task { await store.unlockWithBiometrics() } } label: {
                            Image(systemName: store.biometricKind.symbol).font(.system(size: 28))
                                .foregroundStyle(T.yellow).frame(maxWidth: .infinity, minHeight: keyHeight)
                        }.buttonStyle(.plain).disabled(store.biometricInProgress)
                            .accessibilityLabel("Войти с " + store.biometricKind.title)
                    } else { Color.clear.frame(height: keyHeight) }
                    key("0", disabled: seconds > 0, height: keyHeight)
                    Button { if !digits.isEmpty { digits.removeLast() } } label: {
                        Image(systemName: "delete.left").font(.system(size: 23)).frame(maxWidth: .infinity, minHeight: keyHeight)
                    }.buttonStyle(.plain).accessibilityLabel("Удалить цифру")
                }
                Button("Войти по паролю") { firstPIN = nil; digits = ""; store.usePasswordInsteadOfPIN() }
                    .font(F.sm).foregroundStyle(T.muted).padding(.vertical, compact ? 8 : 14)
                Spacer(minLength: compact ? 4 : 12)
            }.padding(.horizontal, 36).frame(maxWidth: 400).frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
    private func key(_ value: String, disabled: Bool, height: CGFloat) -> some View {
        Button {
            guard digits.count < 4 else { return }
            digits += value; mismatch = false; store.pinError = nil
            if digits.count == 4 {
                if store.pinNeedsSetup && firstPIN == nil { firstPIN = digits; digits = "" }
                else if store.pinNeedsSetup && firstPIN != digits { mismatch = true; firstPIN = nil; digits = "" }
                else if !store.submitPIN(digits) { digits = "" }
            }
        } label: {
            Text(value).font(.app(30, .medium)).frame(maxWidth: .infinity, minHeight: height)
                .background(T.card, in: RoundedRectangle(cornerRadius: 20))
        }.buttonStyle(.plain).disabled(disabled).accessibilityLabel(value)
    }
}
