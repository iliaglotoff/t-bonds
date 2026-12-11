import XCTest
@testable import BondAgentKit

#if canImport(UIKit)
import SwiftUI
import UIKit

final class TypingBubbleTests: XCTestCase {
    @MainActor
    func testStatusWrapsAndGrowsWithinTheChatColumn() {
        let column = CGSize(width: 240, height: 500)
        let short = UIHostingController(rootView: TypingBubble(status: "Анализирую"))
        let long = UIHostingController(rootView: TypingBubble(status: "Проверяю кредитные рейтинги"))

        let shortSize = short.sizeThatFits(in: column)
        let longSize = long.sizeThatFits(in: column)

        XCTAssertEqual(shortSize.height, 36, accuracy: 1)
        XCTAssertGreaterThan(longSize.height, shortSize.height)
        XCTAssertLessThanOrEqual(longSize.width, column.width)
    }
}
#endif
