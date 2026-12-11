import XCTest
@testable import BondAgentKit

final class BuildingPortfolioTests: XCTestCase {
    func testArcMakesOneTurnPerPeriod() {
        let turn = BuildingPortfolio.turn
        XCTAssertEqual(BuildingPortfolio.head(at: 0), 0, accuracy: 1e-9)
        XCTAssertEqual(BuildingPortfolio.head(at: turn / 4), 0.25, accuracy: 1e-9)
        XCTAssertEqual(BuildingPortfolio.head(at: turn * 2.5), 0.5, accuracy: 1e-9)
        XCTAssertEqual(BuildingPortfolio.head(at: -turn / 4), 0.75, accuracy: 1e-9)
    }

    /// Объёмный знак начинает качаться из позы снимка (нулевой поворот), поэтому подмена снимка не видна.
    func testSwayStartsFromTheSnapshotPose() {
        XCTAssertEqual(CoinStage.swayStart, 0.6863, accuracy: 1e-3)
        XCTAssertGreaterThan(CoinStage.swayTo, 0)
        XCTAssertLessThan(CoinStage.swayFrom, 0)
    }

    /// Клиент со счётом без связи ждёт сервер и не видит демо-сумм; демо — только без аккаунта.
    func testSignedInClientWithoutServerNeverGetsDemoMoney() {
        XCTAssertEqual(SetupSource.of(online: true, serverAccount: true), .account)
        XCTAssertEqual(SetupSource.of(online: false, serverAccount: true), .waitingForServer)
        XCTAssertEqual(SetupSource.of(online: false, serverAccount: false), .demo)
    }

    private func basket(_ count: Int, topUp: Double? = nil) -> BBasket {
        var b = BBasket(request_id: "t")
        b.legs = (0..<count).map { BBasket.Leg(name: "Компания\($0) 001Р-01", amount_rub: 1000) }
        b.top_up_rub = topUp
        return b
    }

    private func decl(issues: Int) -> Decl {
        var d = Decl()
        d.min_issues = issues
        return d
    }

    /// Шторка после сборки появляется только когда облигаций меньше, чем в профиле: остальные параметры
    /// сервер соблюдает всегда, и серверные пояснения в шторку не попадают.
    func testNoticeAppearsOnlyWhenBondsAreMissing() {
        var full = basket(12)
        full.warnings = ["По условиям профиля к покупке подготовлено 9 598 ₽. На счёте останется 444 ₽."]
        XCTAssertTrue(BasketNotice(basket: full, decl: decl(issues: 12)).isEmpty)
        XCTAssertTrue(BasketNotice(basket: basket(10), decl: nil).isEmpty)

        let short = BasketNotice(basket: basket(10, topUp: 1800), decl: decl(issues: 12))
        XCTAssertFalse(short.isEmpty)
        XCTAssertEqual([short.collected, short.required], [10, 12])
        XCTAssertEqual(short.subtitle, "Не хватает \(rub(1800))")
        XCTAssertTrue(short.line.contains("пополните счёт на") && short.line.contains("соберите портфель заново"))

        let noMoneyFix = BasketNotice(basket: basket(4), decl: decl(issues: 10))
        XCTAssertEqual(noMoneyFix.subtitle, "Не хватает 6 облигаций")
        XCTAssertEqual(noMoneyFix.line, "В профиле от 10 облигаций, а под его условия сейчас подходит только 4.")
    }

    /// Докупка: минимум облигаций из профиля относится ко всему счёту, а не к одной корзине.
    func testNoticeCountsBondsAlreadyOnTheAccount() {
        func position(_ ticker: String, type: String = "bond", quantity: Double = 1) -> BPosition {
            BPosition(instrument_uid: ticker, figi: nil, ticker: ticker, name: ticker, instrument_type: type,
                      quantity: quantity, current_price: 1000, average_price: 1000, expected_yield: 0)
        }
        var topUp = BBasket(request_id: "t")
        topUp.legs = [BBasket.Leg(instrument_id: "NEW1_TQCB", name: "Новая 001Р-01"), BBasket.Leg(instrument_id: "OLD0_TQCB", name: "Старая 001Р-01")]
        let account = BPortfolio(account_id: "a", total: 12_000, bonds: 10_000, currencies: 2_000, expected_yield: 0,
                                 positions: (0..<10).map { position("OLD\($0)") } + [position("RUB000UTSTOM", type: "currency"), position("SOLD", quantity: 0)])
        // Десять выпусков на счёте, один из них докупается: в корзину не входят девять.
        XCTAssertEqual(BasketNotice.heldIssues(account, besides: topUp), 9)
        XCTAssertEqual(BasketNotice.heldIssues(nil, besides: topUp), 0)
        XCTAssertTrue(BasketNotice(basket: topUp, decl: decl(issues: 10), held: 9).isEmpty)

        let short = BasketNotice(basket: topUp, decl: decl(issues: 10), held: 5)
        XCTAssertEqual([short.collected, short.required], [7, 10])
        XCTAssertEqual(short.subtitle, "Не хватает 3 облигаций")
        XCTAssertEqual(short.line, "В профиле от 10 облигаций. На счёте уже 5, эта покупка добавит 2.")
    }

    /// Подпись корзины следует типу заявок, который сервер зафиксировал при сборке.
    func testBuyModeFollowsTheOrderTypeOfTheBasket() {
        var b = BBasket(request_id: "t")
        b.price_policy = BuyMode.market
        XCTAssertEqual(BuyMode.text(basket: b), "По рынку")
        b.order_type = "ORDER_TYPE_MARKET"
        XCTAssertEqual(BuyMode.text(basket: b), "По рынку")
        b.order_type = "ORDER_TYPE_LIMIT"; b.environment = "production"
        XCTAssertEqual(BuyMode.text(basket: b), "Лимитная заявка")
        XCTAssertEqual(ProposalSummary.rows(basket: b, decl: nil).first { $0.label == "Покупка" }?.value, "Лимитная заявка")
        var weekly = BBasket(request_id: "w")
        weekly.price_policy = BuyMode.weekVWAP
        XCTAssertEqual(BuyMode.text(basket: weekly), "Лимитная заявка")
        var old = BBasket(request_id: "o")
        old.legs = []
        var d = Decl(); d.buy_price_mode = BuyMode.weekVWAP
        XCTAssertEqual(BuyMode.text(basket: old, decl: d), "Лимитная заявка")
    }

    /// Сводка портфеля — строки «что — сколько»; оранжевым только то, что вышло за профиль.
    func testAccountShowsTheSameFactsTheClientSawWhenBuilding() throws {
        // Тот же набор бумаг: сначала как собранный портфель, потом как облигации на счёте.
        var b = BBasket(request_id: "t")
        b.avg_yield_pct = 16.2
        b.legs = [BBasket.Leg(name: "Селигдар 001Р-06", rating: "BBB+ · АКРА", maturity: "2031-03-16", amount_rub: 990),
                  BBasket.Leg(name: "АФК Система БО 001Р-23", rating: "AA- · АКРА", maturity: "2029-03-01", amount_rub: 1000),
                  BBasket.Leg(instrument_id: "SU26238RMFS4_TQOB", name: "ОФЗ 26238", maturity: "2030-05-15", amount_rub: 900)]
        let held = try JSONDecoder().decode([BOverviewPosition].self, from: Data("""
            [{"name": "Селигдар 001Р-06", "rating": "BBB+", "maturity": "2031-03-16", "issuer": "Селигдар", "value": 990},
             {"name": "АФК Система БО 001Р-23", "rating": "AA-", "maturity": "2029-03-01", "issuer": "АФК Система", "value": 1000},
             {"name": "ОФЗ 26238", "ticker": "SU26238RMFS4", "maturity": "2030-05-15", "issuer": "ОФЗ", "value": 900}]
            """.utf8))
        var d = Decl()
        d.min_issues = 5; d.min_rating = "BB-"; d.horizon_months = 84       // профиль допускает от BB- и срок 7 лет
        let today = ISO8601DateFormatter.dateOnly.date(from: "2026-11-29")!
        let built = ProposalSummary.rows(basket: b, decl: d, today: today).filter { !["Покупка", "Останется на счёте"].contains($0.label) }
        let account = PortfolioFacts.rows(papers: held.map(\.fact), yield: 16.2, decl: d, today: today)
        XCTAssertEqual(account, built)
        // Показан рейтинг бумаг, а не рамка профиля: «от BBB+», не «от BB-»; погашение — самое позднее среди бумаг.
        XCTAssertEqual(account.map(\.value), [pct(16.2), "3", "от BBB+", "до 16.03.2031"])
        XCTAssertEqual(account.filter(\.outside).map(\.label), ["Облигаций"])   // бумаг меньше, чем просит профиль

        // Бумага ниже рамки профиля и бумага дольше срока профиля помечаются так же, как при сборке.
        d.min_rating = "A"; d.horizon_months = 36
        XCTAssertEqual(PortfolioFacts.rows(papers: held.map(\.fact), yield: nil, decl: d, today: today).filter(\.outside).map(\.label),
                       ["Облигаций", "Рейтинг", "Погашение"])
        XCTAssertTrue(held[2].fact.isOFZ)
        XCTAssertFalse(held[0].fact.isOFZ)
    }

    func testProposalRowsReadAsPlainFacts() {
        var b = BBasket(request_id: "t")
        b.avg_yield_pct = 18.9
        b.cash_left_rub = 444
        b.legs = [BBasket.Leg(name: "Селигдар 001Р-06", rating: "BBB+ · АКРА", maturity: "2031-11-21", amount_rub: 990),
                  BBasket.Leg(name: "АФК Система БО 001Р-23", rating: "AA- · АКРА", maturity: "2029-03-01", amount_rub: 1000)]
        var d = Decl()
        d.min_issues = 2; d.min_rating = "BB-"; d.horizon_months = 84
        let today = ISO8601DateFormatter.dateOnly.date(from: "2026-11-28")!
        let rows = ProposalSummary.rows(basket: b, decl: d, today: today)
        XCTAssertEqual(rows.map(\.label), ["Доходность к погашению", "Облигаций", "Рейтинг", "Погашение", "Покупка", "Останется на счёте"])
        XCTAssertEqual(rows.map(\.value), [pct(18.9), "2", "от BBB+", "до 21.11.2031", "По рынку", rub(444)])
        b.price_policy = BuyMode.weekVWAP
        XCTAssertEqual(ProposalSummary.rows(basket: b, decl: d, today: today).first { $0.label == "Покупка" }?.value, "Лимитная заявка")
        b.price_policy = nil
        XCTAssertFalse(rows.contains(where: \.outside))

        d.min_issues = 12
        XCTAssertEqual(ProposalSummary.rows(basket: b, decl: d, today: today).filter(\.outside).map(\.label), ["Облигаций"])
        // Докупка: выпуски, которые уже есть на счёте, идут в минимум профиля вместе с корзиной.
        XCTAssertEqual(ProposalSummary.rows(basket: b, decl: d, held: 9, today: today).filter(\.outside).map(\.label), ["Облигаций"])
        let topUp = ProposalSummary.rows(basket: b, decl: d, held: 10, today: today)
        XCTAssertFalse(topUp.contains(where: \.outside))
        XCTAssertEqual(topUp.first { $0.label == "Облигаций" }?.value, "2")
        b.legs = [BBasket.Leg(name: "ОФЗ 26238", maturity: "2029-03-01", amount_rub: 990)]
        XCTAssertEqual(ProposalSummary.rows(basket: b, decl: nil, today: today).first { $0.label == "Рейтинг" }?.value, "ОФЗ")
    }

    func testCompositionBarKeepsSmallSharesVisibleAndFitsTheWidth() {
        let even = ProposalSummary.segments(Array(repeating: 1000, count: 10), room: 318)
        XCTAssertEqual(even.count, 10)
        XCTAssertEqual(even.reduce(0, +) + 9 * 2, 318, accuracy: 0.01)
        let skewed = ProposalSummary.segments([9800, 50, 50, 100], room: 318)
        XCTAssertTrue(skewed.allSatisfy { $0 >= 3.9 })
        XCTAssertLessThanOrEqual(skewed.reduce(0, +) + 3 * 2, 318.01)
        XCTAssertTrue(ProposalSummary.segments([], room: 318).isEmpty)
    }

    /// В строке состава только доходность: рейтинг стоит значком на логотипе.
    func testBondCaptionShowsOnlyTheYield() {
        XCTAssertEqual(ProposalSummary.caption(yield: 22.2), "\(pct(22.2)) годовых")
        XCTAssertEqual(ProposalSummary.caption(yield: nil), "")
        XCTAssertFalse(ProposalSummary.caption(yield: 22.2).contains("рейтинг"))
    }

    /// Способ покупки — параметр профиля: вопрос анкеты, строка «Моего профиля» и то, что уходит на сервер.
    func testBuyModeComesFromTheQuestionnaireAndProfile() throws {
        XCTAssertEqual(QuizStep.allCases.last, .buy)
        XCTAssertEqual(QuizStep.buy.options.map(\.id), [BuyMode.market, BuyMode.weekVWAP])
        var quiz = QuizState()
        quiz.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: .buy))
        quiz.pick(BuyMode.weekVWAP)
        let decl = declFromQuiz(quiz, base: nil)
        XCTAssertEqual(decl.buy_price_mode, "week_vwap")
        XCTAssertEqual(RuleKey.buy.value(decl), "Лимитная заявка")
        XCTAssertTrue(RuleKey.profileKeys.contains(.buy))
        // Повторная анкета помнит прежний выбор; профиль без значения — «По текущей цене».
        XCTAssertEqual(QuizState(previous: decl).picked(.buy), [BuyMode.weekVWAP])
        XCTAssertEqual(BuyMode.text(Decl()), "По текущей цене")
        // В профиле и анкете выбор назван по цене, а не по типу заявки.
        XCTAssertEqual(RuleKey.buy.value(Decl()), "По текущей цене")
        XCTAssertEqual(QuizStep.buy.options.map(\.label), ["По текущей цене", "Лимитной заявкой"])
        var changed = decl
        RuleKey.buy.options(decl)[0].apply(&changed)
        XCTAssertEqual(changed.buy_price_mode, "market")
        let data = try JSONEncoder().encode(decl)
        XCTAssertTrue(String(decoding: data, as: UTF8.self).contains("\"buy_price_mode\":\"week_vwap\""))
    }

    func testExecResultWordsFollowTheNumberAndTheBuyMode() {
        func basket(_ n: Int, policy: String? = nil, status: String = "submitted", sent: Bool = true) -> BBasket {
            var b = BBasket(request_id: "t")
            b.status = status; b.price_policy = policy
            b.legs = (0..<n).map { BBasket.Leg(name: "Компания\($0) 001Р-01", amount_rub: 1000, status: sent ? "submitted" : "failed") }
            return b
        }
        XCTAssertEqual(ExecResult(basket: basket(1)).title, "Отправлена 1 заявка")
        XCTAssertEqual(ExecResult(basket: basket(2)).title, "Отправлено 2 заявки")
        XCTAssertEqual(ExecResult(basket: basket(10)).title, "Отправлено 10 заявок")
        XCTAssertEqual(ExecResult(basket: basket(11)).title, "Отправлено 11 заявок")
        XCTAssertEqual(ExecResult(basket: basket(21)).title, "Отправлена 21 заявка")
        XCTAssertEqual(ExecResult(basket: basket(10)).subtitle, "на \(rub(10_000))")
        let limit = ExecResult(basket: basket(10, policy: BuyMode.weekVWAP))
        XCTAssertEqual(limit.title, "Выставлено 10 заявок")
        XCTAssertTrue(limit.limit)
        XCTAssertTrue(limit.bannerText.contains("по рынку"))  // неисполненное за день агент предложит докупить
        XCTAssertEqual(ExecResult(basket: basket(3, sent: false)).kind, .failed)
        XCTAssertEqual(ExecResult(basket: basket(3, status: "stale", sent: false)).title, "Профиль изменился")
    }
}
