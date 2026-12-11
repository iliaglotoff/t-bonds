import XCTest
@testable import BondAgentKit

final class MarkdownMessageTests: XCTestCase {
    func testParsesHeadingsListsQuoteAndCode() {
        let blocks = ChatMarkdownParser.parse("""
        ## Результат

        - Первый **выпуск**
        - Второй выпуск

        1. Проверить цену
        2. Подтвердить заявку

        > Данные на текущую дату

        ```json
        {"status":"pending"}
        ```
        """)
        XCTAssertEqual(blocks, [
            .heading(2, "Результат"),
            .unordered(["Первый **выпуск**", "Второй выпуск"]),
            .ordered(["Проверить цену", "Подтвердить заявку"]),
            .quote("Данные на текущую дату"),
            .code(language: "json", text: "{\"status\":\"pending\"}"),
        ])
    }

    func testParsesGFMTableAndCapsRows() {
        let rows = (1...35).map { "| Бумага \($0) | \($0)% |" }.joined(separator: "\n")
        let blocks = ChatMarkdownParser.parse("""
        | Выпуск | Доходность |
        | --- | ---: |
        \(rows)
        """)
        guard case .table(let table) = blocks.first else { return XCTFail("Expected table") }
        XCTAssertEqual(table.headers, ["Выпуск", "Доходность"])
        XCTAssertEqual(table.rows.count, 30)
        XCTAssertEqual(table.rows.first, ["Бумага 1", "1%"])
    }

    func testParsesCouponReplyAsSeparateListItems() {
        let blocks = ChatMarkdownParser.parse("""
        Ближайшие купоны:
        • 17.12.2026 — Авто Финанс Банк БО-001Р-15, 1 074 ₽ до налога
        •\u{00A0}22.12.2026 — Европлан 001Р-09, 1 436 ₽ до налога

        Даты • суммы до налога
        """)
        XCTAssertEqual(blocks, [
            .paragraph("Ближайшие купоны:"),
            .unordered([
                "17.12.2026 — Авто Финанс Банк БО-001Р-15, 1 074 ₽ до налога",
                "22.12.2026 — Европлан 001Р-09, 1 436 ₽ до налога",
            ]),
            .paragraph("Даты • суммы до налога"),
        ])
    }

    func testKeepsPlainTextAsOneParagraphAndUnclosedFenceAsCode() {
        XCTAssertEqual(ChatMarkdownParser.parse("Обычный\nперенесённый текст"), [.paragraph("Обычный перенесённый текст")])
        XCTAssertEqual(ChatMarkdownParser.parse("```\nкод"), [.code(language: nil, text: "код")])
    }
    func testMathAndOrderedContinuations() {
        let blocks = ChatMarkdownParser.parse(#"""
        1. Маяк

        \[ 4 \times 37,50 = 150 \]

        2. Волна

        \( 3 \times 20 = 60 \)
        """#)
        XCTAssertEqual(blocks, [.ordered([
            #"Маяк"# + "\n" + #"\[ 4 \times 37,50 = 150 \]"#,
            #"Волна"# + "\n" + #"\( 3 \times 20 = 60 \)"#,
        ])])
        XCTAssertEqual(ChatMarkdownParser.parse("3. Третья строка"), [.ordered(["Третья строка"], start: 3)])
        XCTAssertEqual(ChatInlineMath.render(#"\(4 \times 37,50\) и `\times`"#), #"4 × 37,50 и `\times`"#)
    }
}
