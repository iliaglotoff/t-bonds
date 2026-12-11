import XCTest
@testable import BondAgentKit

final class ChatKeyboardTests: XCTestCase {
    func testLanguageIsReadWithoutRegion() {
        XCTAssertEqual(ChatKeyboard.language(of: "ru-RU"), "ru")
        XCTAssertEqual(ChatKeyboard.language(of: "en_US"), "en")
        XCTAssertEqual(ChatKeyboard.language(of: "ru"), "ru")
    }

    func testEmojiAndDictationAreNotLanguages() {
        XCTAssertNil(ChatKeyboard.language(of: "emoji"))
        XCTAssertNil(ChatKeyboard.language(of: "dictation"))
        XCTAssertNil(ChatKeyboard.language(of: nil))
    }

    func testRussianKeyboardIsFoundAmongEnabledOnes() {
        XCTAssertEqual(ChatKeyboard.index(of: "ru", in: ["en-US", "emoji", "ru-RU"]), 2)
        XCTAssertNil(ChatKeyboard.index(of: "ru", in: ["en-US", "emoji", nil]))
    }
}
