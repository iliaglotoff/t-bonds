import XCTest
@testable import BondAgentKit

final class FundProfileCardTests: XCTestCase {
    private func decl(issues: Int, share: Double) -> Decl {
        var d = Decl()
        d.min_issues = issues
        d.max_issuer_share_pct = share
        return d
    }

    func testIssuesFollowTheStricterOfCountAndIssuerLimit() {
        XCTAssertEqual(FundProfileCard.issues(decl(issues: 10, share: 10)), 10)
        XCTAssertEqual(FundProfileCard.issues(decl(issues: 10, share: 5)), 20)
        XCTAssertEqual(FundProfileCard.issues(decl(issues: 6, share: 15)), 7)
    }

    func testUnlimitedIssuerShareLeavesOnlyTheIssueCount() {
        XCTAssertEqual(FundProfileCard.issues(decl(issues: 8, share: 100)), 8)
        XCTAssertEqual(FundProfileCard.issues(decl(issues: 0, share: 100)), 1)
    }

    func testIssuerLimitIsCountedFromTheAccountOnceItHoldsBonds() {
        // Счёт на 10 009 ₽, покупка на 4 085 ₽: лимит 10% — это 1 001 ₽, а не 409 ₽.
        XCTAssertEqual(FundProfileCard.issuerLimit(amount: 4085, accountTotal: 10_009, sharePct: 10), 1000.9, accuracy: 0.01)
        XCTAssertEqual(FundProfileCard.issuerLimit(amount: 4085, accountTotal: nil, sharePct: 10), 408.5, accuracy: 0.01)
        XCTAssertEqual(FundProfileCard.issuerLimit(amount: 4085, accountTotal: 0, sharePct: 10), 408.5, accuracy: 0.01)
    }

    func testSliderStepGrowsWithTheAccount() {
        XCTAssertEqual(FundViewOnline.sliderStep(10_041), 100)
        XCTAssertEqual(FundViewOnline.sliderStep(100_000), 500)
        XCTAssertEqual(FundViewOnline.sliderStep(1_500_000), 10_000)
        XCTAssertEqual(FundViewOnline.sliderStep(900_000_000), 100_000)
    }
}
