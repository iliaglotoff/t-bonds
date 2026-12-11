import SwiftUI

struct ChatMarkdownTable: Equatable {
    let headers: [String]
    let rows: [[String]]
}

enum ChatMarkdownBlock: Equatable {
    case paragraph(String)
    case heading(Int, String)
    case unordered([String])
    case ordered([String], start: Int = 1)
    case quote(String)
    case code(language: String?, text: String)
    case table(ChatMarkdownTable)
    case divider
}

/// Small, deterministic Markdown parser for chat messages. HTML is deliberately not rendered.
enum ChatMarkdownParser {
    static func parse(_ source: String) -> [ChatMarkdownBlock] {
        let lines = source.replacingOccurrences(of: "\r\n", with: "\n").split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var blocks: [ChatMarkdownBlock] = []
        var paragraph: [String] = []
        var unordered: [String] = []
        var ordered: [String] = []
        var orderedStart = 1
        var index = 0

        func flushParagraph() {
            let text = paragraph.joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { blocks.append(.paragraph(text)) }
            paragraph.removeAll(keepingCapacity: true)
        }
        func flushLists() {
            if !unordered.isEmpty { blocks.append(.unordered(unordered)); unordered.removeAll(keepingCapacity: true) }
            if !ordered.isEmpty { blocks.append(.ordered(ordered, start: orderedStart)); ordered.removeAll(keepingCapacity: true) }
        }
        func flushText() { flushParagraph(); flushLists() }

        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.hasPrefix("```") {
                flushText()
                let language = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                var code: [String] = []
                index += 1
                while index < lines.count && !lines[index].trimmingCharacters(in: .whitespaces).hasPrefix("```") {
                    code.append(lines[index]); index += 1
                }
                blocks.append(.code(language: language.isEmpty ? nil : language, text: code.joined(separator: "\n")))
                index += index < lines.count ? 1 : 0
                continue
            }
            if isTableHeader(lines, at: index) {
                flushText()
                let headers = cells(line)
                index += 2
                var rows: [[String]] = []
                while index < lines.count {
                    let candidate = lines[index]
                    guard candidate.contains("|"), !candidate.trimmingCharacters(in: .whitespaces).isEmpty else { break }
                    let row = cells(candidate)
                    guard !row.isEmpty else { break }
                    rows.append(Array((row + Array(repeating: "", count: headers.count)).prefix(headers.count)))
                    index += 1
                }
                blocks.append(.table(ChatMarkdownTable(headers: headers, rows: Array(rows.prefix(30)))))
                continue
            }
            if let heading = heading(trimmed) {
                flushText(); blocks.append(.heading(heading.0, heading.1)); index += 1; continue
            }
            if ["---", "***", "___"].contains(trimmed) {
                flushText(); blocks.append(.divider); index += 1; continue
            }
            if trimmed.hasPrefix(">") {
                flushText()
                var quote: [String] = []
                while index < lines.count {
                    let value = lines[index].trimmingCharacters(in: .whitespaces)
                    guard value.hasPrefix(">") else { break }
                    quote.append(String(value.dropFirst()).trimmingCharacters(in: .whitespaces))
                    index += 1
                }
                blocks.append(.quote(quote.joined(separator: "\n")))
                continue
            }
            if let item = unorderedItem(trimmed) {
                flushParagraph(); if !ordered.isEmpty { flushLists() }
                unordered.append(item); index += 1; continue
            }
            if let item = orderedItem(trimmed) {
                flushParagraph(); if !unordered.isEmpty { flushLists() }
                if ordered.isEmpty { orderedStart = item.number }
                ordered.append(item.text); index += 1; continue
            }
            if !ordered.isEmpty, ChatInlineMath.isFormulaLine(trimmed) {
                ordered[ordered.count - 1] += "\n" + trimmed
                index += 1; continue
            }
            if trimmed.isEmpty {
                if let following = lines[(index + 1)...].first(where: {
                    !$0.trimmingCharacters(in: .whitespaces).isEmpty
                }), !ordered.isEmpty {
                    let next = following.trimmingCharacters(in: .whitespaces)
                    if orderedItem(next) != nil || ChatInlineMath.isFormulaLine(next) {
                        index += 1; continue
                    }
                }
                flushText(); index += 1; continue
            }
            flushLists()
            paragraph.append(trimmed)
            index += 1
        }
        flushText()
        return blocks
    }

    private static func heading(_ line: String) -> (Int, String)? {
        let count = line.prefix(while: { $0 == "#" }).count
        guard (1...6).contains(count), line.dropFirst(count).first == " " else { return nil }
        return (count, String(line.dropFirst(count + 1)))
    }

    private static func unorderedItem(_ line: String) -> String? {
        let item = line.dropFirst()
        guard let marker = line.first, "-*+•".contains(marker), item.first?.isWhitespace == true else { return nil }
        return item.trimmingCharacters(in: .whitespaces)
    }

    private static func orderedItem(_ line: String) -> (number: Int, text: String)? {
        guard let dot = line.firstIndex(of: "."), dot != line.startIndex else { return nil }
        let number = line[..<dot]
        let rest = line[line.index(after: dot)...]
        guard number.allSatisfy(\.isNumber), let start = Int(number),
              (0...999_999_999).contains(start), rest.first == " " else { return nil }
        return (start, String(rest.dropFirst()))
    }

    private static func cells(_ line: String) -> [String] {
        var text = line.trimmingCharacters(in: .whitespaces)
        if text.hasPrefix("|") { text.removeFirst() }
        if text.hasSuffix("|") { text.removeLast() }
        return text.split(separator: "|", omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: .whitespaces) }
    }

    private static func isTableHeader(_ lines: [String], at index: Int) -> Bool {
        guard index + 1 < lines.count, lines[index].contains("|") else { return false }
        let separator = cells(lines[index + 1])
        let headers = cells(lines[index])
        guard !headers.isEmpty, headers.count == separator.count else { return false }
        return separator.allSatisfy { cell in
            let dashes = cell.trimmingCharacters(in: CharacterSet(charactersIn: ":"))
            return dashes.count >= 3 && dashes.allSatisfy { $0 == "-" }
        }
    }
}

enum ChatInlineMath {
    private static let tokens = [
        (#"\times"#, "×"), (#"\cdot"#, "·"), (#"\div"#, "÷"),
        (#"\leq"#, "≤"), (#"\geq"#, "≥"), (#"\pm"#, "±"),
        (#"\("#, ""), (#"\)"#, ""), (#"\["#, ""), (#"\]"#, ""),
    ]
    private static let inlineCode = try? NSRegularExpression(pattern: #"(?<!`)(`+)[^`].*?\1(?!`)"#)

    static func isFormulaLine(_ text: String) -> Bool {
        text.hasPrefix(#"\["#) || text.hasPrefix(#"\("#)
            || (text.contains("=") && tokens.prefix(6).contains { text.contains($0.0) })
    }

    static func render(_ source: String) -> String {
        var result = ""
        var start = source.startIndex
        let matches = inlineCode?.matches(in: source, range: NSRange(source.startIndex..., in: source)) ?? []
        for match in matches {
            guard let range = Range(match.range, in: source) else { continue }
            result += replaceTokens(String(source[start..<range.lowerBound]))
            result += source[range]
            start = range.upperBound
        }
        return result + replaceTokens(String(source[start...]))
    }

    private static func replaceTokens(_ text: String) -> String {
        tokens.reduce(text) { $0.replacingOccurrences(of: $1.0, with: $1.1) }
    }
}

private func safeInlineMarkdown(_ source: String, size: CGFloat = 17) -> AttributedString {
    // Foundation's inline mode gives us emphasis, code and links without executing HTML.
    let escaped = ChatInlineMath.render(source).replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;")
    guard var value = try? AttributedString(
        markdown: escaped,
        options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
    ) else { return AttributedString(source) }
    for run in value.runs {
        if run.inlinePresentationIntent?.contains(.stronglyEmphasized) == true {
            value[run.range].font = .app(size, .semibold)
        }
        if run.inlinePresentationIntent?.contains(.code) == true {
            value[run.range].font = .system(size: max(12, size - 2), design: .monospaced)
            value[run.range].foregroundColor = T.orange
        }
        if let link = run.link, !["http", "https"].contains(link.scheme?.lowercased() ?? "") {
            value[run.range].link = nil
        }
    }
    return value
}

/// Место под время в конце последней строки пузыря: текст занимает всю ширину,
/// а время встаёт справа от последней строки или под ней, если строка заполнена, — как в чате поддержки.
enum BubbleTail {
    /// Время в сером пузыре агента.
    static let time = "\u{00A0}\u{00A0}\u{00A0}00:00"
    /// Время и галочки в синем пузыре клиента.
    static let timeAndChecks = "\u{00A0}\u{00A0}\u{00A0}00:00\u{00A0}✓✓"
}

struct MarkdownMessage: View, Equatable {
    let source: String
    var hideTables = false
    /// Невидимый хвост последней строки (см. BubbleTail); nil — место под время не нужно.
    var tail: String? = nil

    private var blocks: [ChatMarkdownBlock] {
        ChatMarkdownParser.parse(source).filter { block in
            if case .table = block { return !hideTables }
            return true
        }
    }

    var body: some View {
        let blocks = blocks
        let endsWithText: Bool = { if case .paragraph = blocks.last { return true }; return false }()
        // Пузырь обнимает текст: короткая реплика не растягивается на всю ширину.
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { i, block in
                if let tail, endsWithText, i == blocks.count - 1, case .paragraph(let text) = block {
                    let inline = safeInlineMarkdown(text)
                    (Text(inline) + Text(tail).font(.app(12)).foregroundColor(.clear))
                        .font(.app(17)).tint(T.blue).fixedSize(horizontal: false, vertical: true)
                        .accessibilityLabel(Text(String(inline.characters)))
                } else {
                    blockView(block)
                }
            }
        }
        // После списка, таблицы или кода время встаёт отдельной строкой под ними.
        .padding(.bottom, tail != nil && !endsWithText ? 16 : 0)
    }

    @ViewBuilder private func blockView(_ block: ChatMarkdownBlock) -> some View {
        switch block {
        case .paragraph(let text):
            Text(safeInlineMarkdown(text)).font(.app(17)).tint(T.blue).fixedSize(horizontal: false, vertical: true)
        case .heading(let level, let text):
            Text(safeInlineMarkdown(text, size: headingSize(level))).font(.app(headingSize(level), .bold))
                .fixedSize(horizontal: false, vertical: true).padding(.top, level <= 2 ? 3 : 0)
        case .unordered(let items):
            VStack(alignment: .leading, spacing: 5) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in listRow("•", item) }
            }
        case .ordered(let items, let start):
            VStack(alignment: .leading, spacing: 5) {
                ForEach(Array(items.enumerated()), id: \.offset) { index, item in listRow("\(start + index).", item) }
            }
        case .quote(let text):
            HStack(alignment: .top, spacing: 10) {
                RoundedRectangle(cornerRadius: 2).fill(T.blue).frame(width: 3)
                Text(safeInlineMarkdown(text)).font(.app(16)).foregroundStyle(T.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        case .code(let language, let text):
            VStack(alignment: .leading, spacing: 6) {
                if let language { Text(language.uppercased()).font(.app(11, .semibold)).foregroundStyle(T.muted) }
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(text).font(.system(size: 14, design: .monospaced)).foregroundStyle(Color.white.opacity(0.92))
                        .textSelection(.enabled).fixedSize(horizontal: true, vertical: true)
                }
            }
            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.black.opacity(0.28)).clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        case .table(let table):
            markdownTable(table)
        case .divider:
            Rectangle().fill(Color.white.opacity(0.14)).frame(height: 1).padding(.vertical, 2)
        }
    }

    private func headingSize(_ level: Int) -> CGFloat { level == 1 ? 22 : level == 2 ? 20 : 18 }

    private func listRow(_ marker: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(marker).font(.app(16, .semibold)).foregroundStyle(T.muted).frame(minWidth: 18, alignment: .trailing)
            Text(safeInlineMarkdown(text, size: 16)).font(.app(16)).tint(T.blue).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func markdownTable(_ table: ChatMarkdownTable) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 8) {
                GridRow {
                    ForEach(Array(table.headers.enumerated()), id: \.offset) { _, cell in
                        Text(safeInlineMarkdown(cell, size: 13)).font(.app(13, .semibold)).foregroundStyle(T.muted)
                    }
                }
                ForEach(Array(table.rows.enumerated()), id: \.offset) { _, row in
                    Divider().gridCellUnsizedAxes(.horizontal)
                    GridRow {
                        ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                            Text(safeInlineMarkdown(cell, size: 14)).font(.app(14)).lineLimit(3)
                                .frame(maxWidth: 220, alignment: .leading)
                        }
                    }
                }
            }
            .padding(10)
        }
        .background(Color.black.opacity(0.18)).clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }
}
