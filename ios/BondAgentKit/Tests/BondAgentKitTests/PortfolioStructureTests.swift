import XCTest
@testable import BondAgentKit

/// Срезы «Структуры портфеля»: из каких групп состоит кольцо и что попадёт в список по нажатию.
final class PortfolioStructureTests: XCTestCase {
    private func overview(cash: Double = 4000, _ bonds: [[String: Any]], issuers: [[String: Any]] = []) throws -> BOverview {
        let positions = bonds.enumerated().map { i, b in b.merging(["uid": "u\(i)", "quantity": 1]) { old, _ in old } }
        let json: [String: Any] = ["account_id": "a", "cash": cash, "positions": positions, "issuers": issuers,
                                   "bonds_value": bonds.reduce(0.0) { $0 + (($1["value"] as? Double) ?? 0) }]
        return try JSONDecoder().decode(BOverview.self, from: JSONSerialization.data(withJSONObject: json))
    }

    private let account: [[String: Any]] = [
        ["name": "ВИС ФИНАНС БО-П13", "issuer": "ВИС ФИНАНС", "value": 2000.0, "maturity": "2029-06-10", "rating": "A+", "sector": "Девелопмент"],
        ["name": "ПГК 003Р-01", "issuer": "ПГК", "value": 1000.0, "maturity": "2028-09-14", "rating": "AA", "sector": "Транспорт"],
        ["name": "ХК Новотранс 002Р-01", "issuer": "ХК Новотранс", "value": 1000.0, "maturity": "2028-10-16", "rating": "A+", "sector": "Транспорт"],
        ["name": "ОФЗ 26238", "issuer": "ОФЗ", "value": 1500.0, "maturity": "2041-05-15", "sector": "Государство"],
        ["name": "Неведомая 001Р-01", "value": 500.0],
    ]

    func testIssuersAreSharesOfTheAccountWithRublesAndTheLimitMark() throws {
        let o = try overview(account, issuers: [["name": "ВИС ФИНАНС", "value": 2000, "share_pct": 20, "over_limit": true]])
        let groups = PortfolioStructure.groups(o, cut: .issuers)
        XCTAssertEqual(groups.map(\.title), ["ВИС ФИНАНС", "ОФЗ", "ПГК", "ХК Новотранс", "Неведомая", "Рубли"])
        XCTAssertEqual(groups.map { $0.share.rounded() }, [20, 15, 10, 10, 5, 40])
        XCTAssertEqual(groups.reduce(0) { $0 + $1.share }, 100, accuracy: 0.001)
        XCTAssertEqual(groups.filter(\.overLimit).map(\.title), ["ВИС ФИНАНС"])
        XCTAssertEqual(groups.last?.isCash, true)
        XCTAssertEqual(groups.first?.positions.map(\.title), ["ВИС ФИНАНС БО-П13"])   // это и покажет список по нажатию
    }

    func testSectorsJoinBondsOfOneIndustryAndUnknownGoesLast() throws {
        let groups = PortfolioStructure.groups(try overview(account), cut: .sectors)
        XCTAssertEqual(groups.map(\.title), ["Девелопмент", "Транспорт", "Государство", PortfolioStructure.noSector, "Рубли"])
        XCTAssertEqual(groups[1].positions.count, 2)
        XCTAssertEqual(groups[1].value, 2000)
    }

    func testRatingGoesFromTheMostReliableAndIsNeverInvented() throws {
        let groups = PortfolioStructure.groups(try overview(account), cut: .rating)
        // ОФЗ — отдельной группой без рейтинга; бумага без найденного рейтинга так и названа.
        XCTAssertEqual(groups.map(\.title), ["ОФЗ", "AA", "A+", PortfolioStructure.noRating, "Рубли"])
        XCTAssertEqual(groups[2].value, 3000)
    }

    func testManyIssuersCollapseIntoOthers() throws {
        let many: [[String: Any]] = (1...9).map { ["name": "Компания\($0) 001Р-01", "issuer": "Компания\($0)", "value": Double(1000 - $0)] }
        let groups = PortfolioStructure.groups(try overview(cash: 0, many), cut: .issuers)
        XCTAssertEqual(groups.count, PortfolioStructure.maxGroups)
        XCTAssertEqual(groups.last?.title, "Другие · 4")
        XCTAssertEqual(groups.last?.positions.count, 4)
        XCTAssertEqual(groups.reduce(0) { $0 + $1.value }, many.reduce(0.0) { $0 + ($1["value"] as! Double) })
    }

    func testOldServerWithoutIssuerStillGroupsByTheNameOfTheBond() throws {
        let o = try overview([["name": "ХК Новотранс 002Р-01", "value": 1000.0], ["name": "ХК Новотранс БО-03", "value": 500.0]])
        XCTAssertEqual(PortfolioStructure.groups(o, cut: .issuers).map(\.title), ["ХК Новотранс", "Рубли"])
    }
}
