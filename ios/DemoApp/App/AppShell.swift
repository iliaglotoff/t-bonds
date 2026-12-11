import SwiftUI
import BondAgentKit
import UIKit
import UserNotifications

@main
struct BondAgentApp: App {
    @UIApplicationDelegateAdaptor(MonitoringPushDelegate.self) private var push
    @StateObject private var store = AppStore()
    @StateObject private var shell = HostStore()
    init() {
        let nav = UINavigationBarAppearance()
        nav.configureWithOpaqueBackground()
        nav.backgroundColor = .black
        nav.shadowColor = .clear
        nav.titleTextAttributes = [.foregroundColor: UIColor.white, .font: AppFont.ui(17, .semibold)]
        nav.largeTitleTextAttributes = [.foregroundColor: UIColor.white, .font: AppFont.ui(34, .bold)]
        let back = UIBarButtonItemAppearance()
        back.normal.titleTextAttributes = [.foregroundColor: UIColor.clear]
        back.highlighted.titleTextAttributes = [.foregroundColor: UIColor.clear]
        nav.backButtonAppearance = back
        UINavigationBar.appearance().standardAppearance = nav
        UINavigationBar.appearance().scrollEdgeAppearance = nav
        UINavigationBar.appearance().compactAppearance = nav
        UINavigationBar.appearance().tintColor = .white
    }
    var body: some Scene {
        WindowGroup {
            RootView()
                .scrollBounceBehavior(.basedOnSize, axes: .horizontal)
                .environmentObject(store).environmentObject(shell).environmentObject(push)
                .preferredColorScheme(.dark).font(.app(17))
        }
    }
}

extension Notification.Name { static let deviceDidShake = Notification.Name("deviceDidShake") }
extension UIWindow {
    open override func motionEnded(_ motion: UIEvent.EventSubtype, with event: UIEvent?) {
        if motion == .motionShake { NotificationCenter.default.post(name: .deviceDidShake, object: nil) }
        super.motionEnded(motion, with: event)
    }
}

struct RootView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    @EnvironmentObject var push: MonitoringPushDelegate
    @Environment(\.scenePhase) private var phase
    @State private var backgroundSince: Date?
    var body: some View {
        Group {
            if s.restoringSession {
                ZStack {
                    Color.black.ignoresSafeArea()
                    ProgressView().tint(.white).accessibilityLabel("Открываем приложение")
                }
            } else if s.accountUser == nil {
                AuthenticationView()
            } else if s.pinLocked {
                PINView()
            } else {
                SignedInRootView()
            }
        }
        .overlay { if phase == .background { Color.black.ignoresSafeArea().accessibilityHidden(true) } }
        .onAppear { s.host = shell; shell.session = s }
        .task { await s.restoreSession() }
        .onChange(of: phase) {
            if phase == .background {
                backgroundSince = Date()
                s.didEnterBackground()
                Task { await s.persistState() }
            } else if phase == .active, let since = backgroundSince {
                backgroundSince = nil
                if !s.pinLocked, Date().timeIntervalSince(since) >= 60 {
                    Task { await s.resumeSession() }
                }
            }
        }
        .task(id: phase) {
            guard phase == .active else { return }
            let settings = await UNUserNotificationCenter.current().notificationSettings()
            if settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional {
                UIApplication.shared.registerForRemoteNotifications()
            } else if s.accountUser != nil { await s.unregisterMonitoringPush() }
        }
        .task(id: PushSync(token: push.token, user: s.accountUser?.id, online: s.beOnline)) {
            guard let token = push.token, s.accountUser != nil, s.beOnline,
                  let environment = Bundle.main.object(forInfoDictionaryKey: "TBondsAPNsEnvironment") as? String else { return }
            do { try await s.registerMonitoringPush(token, environment: environment) }
            catch { /* The test button reports a missing registration. */ }
        }
        .onChange(of: pendingAlert, initial: true) {
            if let id = pendingAlert {
                push.eventID = nil
                shell.open(.monitoringAlert(id))
            }
        }
    }

    private var pendingAlert: String? { !s.restoringSession && !s.pinLocked && s.accountUser != nil ? push.eventID : nil }
}

private struct PushSync: Equatable {
    let token: Data?
    let user: String?
    let online: Bool
}

@MainActor
final class MonitoringPushDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate, ObservableObject {
    @Published var token: Data?
    @Published var eventID: String?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken token: Data) {
        self.token = token
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse, withCompletionHandler completionHandler: @escaping () -> Void) {
        if let id = response.notification.request.content.userInfo["event_id"] as? String {
            Task { @MainActor in self.eventID = id }
        }
        completionHandler()
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
        willPresent notification: UNNotification, withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }
}

struct SignedInRootView: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    /// Пока открыта клавиатура, нижнее меню скрыто: иначе оно встаёт между полем ввода и клавиатурой.
    @State private var keyboardUp = false

    /// Клавиатура на экране, если её конечная рамка начинается выше нижнего края экрана.
    private static func keyboardVisible(_ note: Notification) -> Bool {
        guard let frame = note.userInfo?[UIResponder.keyboardFrameEndUserInfoKey] as? CGRect, frame.height > 0 else { return false }
        let screen = (note.object as? UIScreen)?.bounds.height ?? UIScreen.main.bounds.height
        return frame.minY < screen - 1
    }

    @ViewBuilder
    private func destination(_ route: Route, in tab: AppTab) -> some View {
        if HostStore.hidesTabBar(route, in: tab) {
            RouteView(route: route)
        } else {
            RouteView(route: route).tabBarSpace(!keyboardUp)
        }
    }

    var body: some View {
        ZStack(alignment: .top) {
            // Экраны всегда во всю высоту, меню лежит поверх: оно появляется и исчезает, не меняя их размера.
            TabView(selection: $shell.tab) {
                NavigationStack(path: $shell.portfolioPath) {
                    PortfolioView().tabBarSpace(!keyboardUp).navigationDestination(for: Route.self) { route in
                        destination(route, in: .portfolio)
                    }
                }
                .toolbar(.hidden, for: .tabBar).tag(AppTab.portfolio)

                NavigationStack(path: $shell.buyPath) {
                    CatalogView().tabBarSpace(!keyboardUp).navigationDestination(for: Route.self) { route in
                        destination(route, in: .buy)
                    }
                }
                .toolbar(.hidden, for: .tabBar).tag(AppTab.buy)

                NavigationStack(path: $shell.chatPath) {
                    ChatsView().tabBarSpace(!keyboardUp).navigationDestination(for: Route.self) { route in
                        destination(route, in: .chat)
                    }
                }
                .toolbar(.hidden, for: .tabBar).tag(AppTab.chat)

                NavigationStack(path: $shell.profilePath) {
                    ProfileView().tabBarSpace(!keyboardUp).navigationDestination(for: Route.self) { route in
                        destination(route, in: .profile)
                    }
                }
                .toolbar(.hidden, for: .tabBar).tag(AppTab.profile)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            // Клавиатура меню не поднимает: пока она открыта, меню скрыто.
            VStack(spacing: 0) {
                Spacer(minLength: 0)
                if shell.showTabBar && !keyboardUp { TabBar() }
            }
            .ignoresSafeArea(.keyboard, edges: .bottom)

            if let p = shell.pushMsg {
                PushBanner(p: p).padding(.horizontal, 8).padding(.top, 4)
                    .transition(.move(edge: .top).combined(with: .opacity)).zIndex(2)
            }
            if let t = shell.toastText {
                VStack {
                    Spacer()
                    Text(t).font(F.sm).padding(.horizontal, 16).padding(.vertical, 11)
                        .background(Color(hex: 0x3A3A3C)).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .padding(.bottom, 110)
                }
                .allowsHitTesting(false).transition(.opacity).zIndex(3)
            }
        }
        .background(Color.black.ignoresSafeArea())
        // Видимость считаем по конечной рамке клавиатуры: при закрытии свайпом по ленте
        // пара «покажется / скроется» приходит не так, как при обычном закрытии, и меню не возвращалось.
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillChangeFrameNotification)) { keyboardUp = Self.keyboardVisible($0) }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidChangeFrameNotification)) { keyboardUp = Self.keyboardVisible($0) }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardUp = false }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidHideNotification)) { _ in keyboardUp = false }
        .animation(.spring(response: 0.4, dampingFraction: 0.85), value: shell.pushMsg?.id)
        .animation(.easeOut(duration: 0.2), value: shell.toastText)
        .sheet(isPresented: $shell.showDemo) {
            DemoPanel()
                .environmentObject(s).environmentObject(shell)
                .presentationDetents([.height(620)])
                .presentationBackground(T.card)
                .presentationDragIndicator(.visible)
                .presentationCornerRadius(28)
                .accessibilityAction(.escape) { shell.showDemo = false }
        }
        .sheet(isPresented: $shell.topUpSheet) {
            if s.usesServerAccount { TradingAccountFundingView().environmentObject(s).presentationBackground(T.card) }
            else { TopUpSheet().environmentObject(s).environmentObject(shell).presentationBackground(T.card) }
        }
        .agentPresentation()
        .onAppear { s.host = shell }
        .onReceive(NotificationCenter.default.publisher(for: .deviceDidShake)) { _ in shell.showDemo = true }

    }
}

struct RouteView: View {
    @EnvironmentObject var s: AppStore
    let route: Route
    var body: some View {
        destination.background(NavigationEdgeSwipe().allowsHitTesting(false))
    }
    @ViewBuilder private var destination: some View {
        switch route {
        case .agent(let screen): AgentScreenView(screen: screen)
        case .bonds: BondsView()
        case .bond(let id): BondDetailView(id: id)
        case .smart: SmartView()
        case .marketList(let k): MarketListView(kind: k)
        case .operations:
            if s.usesServerAccount { AgentScreenView(screen: .orders) } else { OperationsView() }
        case .analytics:
            if s.usesServerAccount { AgentScreenView(screen: .sandboxPortfolio) } else { AnalyticsView() }
        case .favorites: FavoritesView()
        }
    }
}

/// Use the navigation controller's interactive transition even when a page draws its own back button.
private struct NavigationEdgeSwipe: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> Controller { Controller() }
    func updateUIViewController(_ controller: Controller, context: Context) {}

    final class Controller: UIViewController, UIGestureRecognizerDelegate {
        private weak var recognizer: UIGestureRecognizer?
        private weak var previousDelegate: UIGestureRecognizerDelegate?
        private var wasEnabled = false

        override func viewDidAppear(_ animated: Bool) {
            super.viewDidAppear(animated)
            guard let gesture = navigationController?.interactivePopGestureRecognizer,
                  gesture.delegate !== self else { return }
            recognizer = gesture
            previousDelegate = gesture.delegate
            wasEnabled = gesture.isEnabled
            gesture.delegate = self
            gesture.isEnabled = true
        }
        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            guard let gesture = recognizer, gesture.delegate === self else { return }
            gesture.delegate = previousDelegate
            // Disabling the recognizer here would cancel a pop in progress.
            if gesture.state == .possible { gesture.isEnabled = wasEnabled }
        }
        func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            guard let nav = navigationController else { return false }
            return nav.viewControllers.count > 1 && nav.transitionCoordinator == nil && nav.presentedViewController == nil
        }
    }
}

private extension View {
    /// Место под нижнее меню: невидимая копия меню, поэтому высота совпадает на любом экране.
    /// Сверху запас: кнопка у нижнего края страницы не встаёт к меню вплотную.
    func tabBarSpace(_ shown: Bool) -> some View {
        safeAreaInset(edge: .bottom, spacing: 0) {
            if shown { TabBar().hidden().allowsHitTesting(false).accessibilityHidden(true).padding(.top, 6) }
        }
    }
}

struct TabBar: View {
    @EnvironmentObject var s: AppStore
    @EnvironmentObject var shell: HostStore
    private let items: [(AppTab, String, String)] = [
        (.portfolio, "Портфель", "tab-portfolio"), (.buy, "Что купить", "tab-buy"),
        (.pulse, "Пульс", "tab-pulse"), (.chat, "Чат", "tab-chat"), (.profile, "Профиль", "tab-profile"),
    ]
    var body: some View {
        let n = s.pending.count
        HStack(spacing: 0) {
            ForEach(items, id: \.1) { it in
                Button { shell.selectTab(it.0) } label: {
                VStack(spacing: 4) {
                        ZStack(alignment: .topTrailing) {
                            // Знаки вкладок из референса Т-Инвестиций: серый — обычный, светлый — выбранный.
                            Image(it.2 + (shell.tab == it.0 ? "-on" : "-off")).resizable().interpolation(.high).scaledToFit()
                                .frame(width: 44, height: 30.75)
                            // У «Профиля» число — плитки, которые ждут клиента: например, неподтверждённый профиль.
                            let count = it.0 == .profile ? s.profileAttention : (it.0 == .portfolio || it.0 == .chat ? n : 0)
                            if count > 0 {
                                Text("\(count)").font(.app(12, .medium)).foregroundStyle(.black)
                                    .frame(minWidth: 18, minHeight: 18).background(Circle().fill(T.yellow)).offset(x: 6, y: 0)
                            }
                        }
                        Text(it.1).font(.app(11))
                    }
                .foregroundStyle(shell.tab == it.0 ? Color.white : T.muted)
                .frame(maxWidth: .infinity)
                .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(!it.0.isSelectable)
            }
        }
        .contentShape(Rectangle())
        .simultaneousGesture(DragGesture(minimumDistance: 14).onEnded { drag in
            let dx = drag.translation.width
            let selectable = items.map { $0.0 }.filter(\.isSelectable)
            guard abs(dx) > 1.5 * abs(drag.translation.height),
                  abs(dx) > 44 || abs(drag.velocity.width) > 500,
                  let index = selectable.firstIndex(of: shell.tab) else { return }
            let target = index + (dx < 0 ? 1 : -1)
            if selectable.indices.contains(target) { shell.selectTab(selectable[target]) }
        })
        .padding(.top, 8).padding(.bottom, 2)
        .background(T.tabbar.ignoresSafeArea(edges: .bottom))
        .overlay(alignment: .top) { Rectangle().fill(Color(hex: 0x1F1F21)).frame(height: 0.5) }
    }
}

struct PushBanner: View {
    @EnvironmentObject var shell: HostStore
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @GestureState private var dragY: CGFloat = 0
    let p: PushMsg
    var body: some View {
        Button { shell.pushTap() } label: {
            HStack(spacing: 10) {
                AgentAva(size: 30)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Событие T-Bonds").font(F.xs).foregroundStyle(T.muted)
                    Text(p.title ?? p.text).font(F.sm).lineLimit(2).multilineTextAlignment(.leading)
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.right").font(F.xs).foregroundStyle(T.muted)
            }
            .foregroundStyle(.white)
            .padding(.horizontal, 14).padding(.vertical, 9)
            .background(T.card, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
            .shadow(color: .black.opacity(0.35), radius: 8, y: 4)
        }
        .buttonStyle(PressStyle())
        .offset(y: dragY)
        .highPriorityGesture(DragGesture(minimumDistance: 8)
            .updating($dragY) { value, offset, transaction in
                transaction.animation = nil
                guard abs(value.translation.height) > abs(value.translation.width) else { return }
                offset = min(0, value.translation.height)
            }
            .onEnded { value in
                let dy = value.translation.height
                if dy < -abs(value.translation.width) && (dy < -36 || value.velocity.height < -500) {
                    withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) { shell.pushMsg = nil }
                }
            })
        .animation(reduceMotion || dragY != 0 ? nil : .snappy(duration: 0.2), value: dragY)
        .accessibilityAction(named: "Скрыть уведомление") { shell.pushMsg = nil }
    }
}
