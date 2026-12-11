import XCTest
@testable import BondAgentKit

final class PortfolioChatCommandTests: XCTestCase {
    func testMenuOnlyShowsMatchingReports() {
        XCTAssertEqual(PortfolioChatCommand.matching("/"), [.review, .payouts, .rebalance])
        XCTAssertEqual(PortfolioChatCommand.matching(" /P "), [.review, .payouts])
        XCTAssertEqual(PortfolioChatCommand.matching("/re"), [.rebalance])
        XCTAssertEqual(PortfolioChatCommand.matching("/portfolio_review"), [.review])
        for text in ["", "продай", "купи /", "/неизвестно", "/rebalance_check купи"] {
            XCTAssertTrue(PortfolioChatCommand.matching(text).isEmpty)
        }
    }
}
