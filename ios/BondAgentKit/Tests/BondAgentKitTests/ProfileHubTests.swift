import XCTest
@testable import BondAgentKit

/// Раздел «Профиль»: что написано на плитках, куда они ведут и сколько из них ждут клиента.
final class ProfileHubTests: XCTestCase {
    private func state(_ change: (inout ProfileHub.State) -> Void = { _ in }) -> ProfileHub.State {
        var state = ProfileHub.State()
        state.online = true; state.tradingMode = "Песочница"; state.model = "GPT-4o mini"
        state.profile = "Рациональный"; state.account = "Счёт T-Bonds"
        change(&state)
        return state
    }
    private func tile(_ id: String, _ tab: ProfileHub.Tab, _ state: ProfileHub.State) -> ProfileHub.Tile? {
        ProfileHub.tiles(tab, state).first { $0.id == id }
    }

    func testTabsFollowTheReferenceOrder() {
        XCTAssertEqual(ProfileHub.Tab.allCases.map(\.title), ["Настройки", "Профиль", "Инфо"])
    }

    func testSettingsTilesShowTheChosenValuesAndOpenTheirScreens() {
        let tiles = ProfileHub.tiles(.settings, state())
        XCTAssertEqual(tiles.map(\.title), ["Уведомления агента", "Вход и авторизация", "Торговый режим", "Модель ИИ", "Чат с агентом"])
        XCTAssertEqual(tiles.map(\.subtitle), ["Сделки и сигналы по счёту", "Вход по PIN", "Песочница", "GPT-4o mini", "Очистить историю"])
        XCTAssertEqual(tiles.map(\.target), [.screen(.monitoringSettings), .screen(.loginSettings), .screen(.tradingSettings),
                                             .screen(.modelSettings), .clearChat])
        XCTAssertFalse(tiles.contains { $0.attention })
    }

    func testSettingsDescribeTheChoiceUntilTheServerAnswers() {
        let waiting = state { $0.tradingMode = nil; $0.model = nil }
        XCTAssertEqual(tile("trading", .settings, waiting)?.subtitle, "Песочница или реальный счёт")
        XCTAssertEqual(tile("model", .settings, waiting)?.subtitle, "Модель, которая отвечает в чате")
    }

    func testLoginTileNamesHowTheClientEnters() {
        XCTAssertEqual(tile("login", .settings, state { $0.biometricLogin = true })?.subtitle, "Вход по Face ID")
        XCTAssertEqual(tile("login", .settings, state { $0.biometricLogin = true; $0.biometry = "Touch ID" })?.subtitle, "Вход по Touch ID")
        XCTAssertEqual(tile("login", .settings, state())?.subtitle, "Вход по PIN")
    }

    func testChatCannotBeClearedOffline() {
        XCTAssertNil(tile("chat", .settings, state { $0.online = false }))
    }

    func testConfirmedProfileNeedsNothingFromTheClient() {
        let confirmed = state()
        XCTAssertEqual(tile("profile", .profile, confirmed)?.subtitle, "Рациональный")
        XCTAssertEqual(tile("profile", .profile, confirmed)?.target, .investmentProfile)
        XCTAssertEqual(ProfileHub.attention(.profile, confirmed), 0)
    }

    func testUnconfirmedOrMissingProfileIsCountedOnTheTab() {
        let changed = state { $0.profileConfirmed = false }
        XCTAssertEqual(tile("profile", .profile, changed)?.subtitle, "Рациональный, ждёт подтверждения")
        XCTAssertEqual(tile("profile", .profile, changed)?.attention, true)
        XCTAssertEqual(ProfileHub.attention(.profile, changed), 1)

        let missing = state { $0.profile = nil }
        XCTAssertEqual(tile("profile", .profile, missing)?.subtitle, "Не определён, пройдите анкету")
        XCTAssertEqual(ProfileHub.attention(.profile, missing), 1)
        XCTAssertEqual(ProfileHub.attention(.settings, missing), 0)
        XCTAssertEqual(ProfileHub.attention(.info, missing), 0)
    }

    func testInvestorStatusExplainsWhatTheAgentOffers() {
        XCTAssertEqual(tile("status", .profile, state())?.subtitle, "Неквалифицированный")
        XCTAssertEqual(tile("status", .profile, state { $0.qualified = true })?.subtitle, "Квалифицированный")
        XCTAssertEqual(tile("status", .profile, state())?.target, .investorStatus)
        XCTAssertTrue(ProfileHub.statusText(qualified: false).contains("без статуса квалифицированного инвестора"))
        XCTAssertTrue(ProfileHub.statusText(qualified: true).contains("все облигации"))
    }

    func testAccountsTileNamesTheChosenAccount() {
        XCTAssertEqual(tile("accounts", .profile, state())?.subtitle, "Счёт T-Bonds")
        XCTAssertEqual(tile("accounts", .profile, state { $0.otherAccounts = 2 })?.subtitle, "Счёт T-Bonds и ещё 2")
        XCTAssertEqual(tile("accounts", .profile, state { $0.account = nil })?.subtitle, "Счёт не выбран")
        XCTAssertEqual(tile("accounts", .profile, state { $0.account = nil; $0.online = false })?.subtitle, "Доступны после входа")
        XCTAssertEqual(tile("accounts", .profile, state())?.target, .screen(.settings))
        XCTAssertEqual(tile("orders", .profile, state())?.target, .screen(.orders))
    }

    func testAccountWithoutANameShowsItsLastDigits() {
        XCTAssertEqual(BAccount(id: "2000123456", name: "", balance: 0).title, "Счёт ••••3456")
        XCTAssertEqual(BAccount(id: "2000123456", name: "Брокерский счёт", balance: 0).title, "Брокерский счёт")
    }

    func testDemoTileAppearsOnlyWhenTheHostHasAPanel() {
        XCTAssertEqual(ProfileHub.tiles(.info, state()).map(\.id), ["knowledge", "developer"])
        XCTAssertEqual(ProfileHub.tiles(.info, state { $0.demo = true }).map(\.id), ["knowledge", "developer", "demo"])
        XCTAssertEqual(tile("knowledge", .info, state())?.target, .screen(.knowledge))
        XCTAssertEqual(tile("developer", .info, state())?.target, .screen(.developer))
    }
}
