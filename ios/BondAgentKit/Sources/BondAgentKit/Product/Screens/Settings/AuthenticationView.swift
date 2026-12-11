import SwiftUI

public struct AuthenticationView: View {
    @EnvironmentObject private var store: AppStore
    @State private var registering = false
    @State private var username = ""
    @State private var password = ""
    @State private var confirmation = ""
    @State private var busy = false
    @State private var error: String?
    @FocusState private var focused: Field?
    private enum Field { case username, password, confirmation }

    public init() {}

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                AgentAva(size: 64).padding(.top, 40)
                VStack(alignment: .leading, spacing: 10) {
                    Text("T-Bonds").font(.app(34, .bold))
                    Text(registering ? "Создайте аккаунт" : "Войдите в свой аккаунт").font(.app(24, .semibold))
                }
                Picker("Аккаунт", selection: $registering) {
                    Text("Вход").tag(false)
                    Text("Регистрация").tag(true)
                }.pickerStyle(.segmented).disabled(busy)

                VStack(alignment: .leading, spacing: 16) {
                    field("Логин") {
                        TextField("Логин", text: $username)
                            .textContentType(.username).textInputAutocapitalization(.never)
                            .autocorrectionDisabled().focused($focused, equals: .username)
                            .submitLabel(.next).onSubmit { focused = .password }
                    }
                    if registering { Text("3–40 символов: латинские буквы, цифры, точка, дефис или подчёркивание.").font(F.xs).foregroundStyle(T.muted) }
                    field("Пароль") {
                        SecureField(registering ? "Не менее 10 символов" : "Пароль", text: $password)
                            .textContentType(registering ? .newPassword : .password)
                            .focused($focused, equals: .password)
                            .submitLabel(registering ? .next : .go)
                            .onSubmit { if registering { focused = .confirmation } else { submit() } }
                    }
                    if registering {
                        field("Повторите пароль") {
                            SecureField("Повторите пароль", text: $confirmation)
                                .textContentType(.newPassword).focused($focused, equals: .confirmation)
                                .submitLabel(.go).onSubmit { submit() }
                        }
                    }
                }.disabled(busy)
                if let error { Text(error).font(F.sm).foregroundStyle(T.red).fixedSize(horizontal: false, vertical: true) }
                PrimaryButton(busy ? "Подключаемся…" : registering ? "Создать аккаунт" : "Войти") { submit() }
                    .disabled(busy || username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || password.isEmpty)
                if busy { ProgressView().tint(T.yellow).frame(maxWidth: .infinity) }
            }
            .padding(.horizontal, 24).padding(.bottom, 32)
            .frame(maxWidth: 520)
            .frame(maxWidth: .infinity)
        }
        .background(Color.black.ignoresSafeArea())
        .onChange(of: registering) { error = nil; confirmation = "" }
    }

    private func field<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(F.sm).foregroundStyle(T.muted)
            content().font(F.body).padding(16).background(T.card).clipShape(RoundedRectangle(cornerRadius: 14))
        }
    }

    private func submit() {
        guard !busy else { return }
        if registering && password != confirmation { error = "Пароли не совпадают"; return }
        if registering && password.count < 10 { error = "Пароль должен содержать не меньше 10 символов"; return }
        focused = nil; error = nil; busy = true
        Task {
            do {
                try await store.authenticate(username: username.trimmingCharacters(in: .whitespacesAndNewlines), password: password, register: registering)
                password = ""; confirmation = ""
            } catch BackendError.unauthorized { self.error = "Неверный логин или пароль" }
            catch { self.error = error.localizedDescription }
            busy = false
        }
    }
}
