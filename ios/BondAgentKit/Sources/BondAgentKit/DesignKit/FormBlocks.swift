import SwiftUI
import UIKit

// Поля ввода, сегменты, заметки и вывод JSON.

struct JSONText: View {
    let v: JSONValue
    var body: some View {
        Text(v.pretty()).font(F.mono).foregroundStyle(Color(hex: 0xC7C7CC))
            .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
            .padding(12).background(Color.black.opacity(0.35)).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}

struct Note: View {
    let text: String
    var icon = "info.circle.fill"
    var color = T.blue
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).foregroundStyle(color).frame(width: 22)
            Text(text).font(F.sm).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct SectionTitle: View {
    let t: String
    var body: some View { Text(t).font(F.h3).padding(.top, 8) }
}

struct Field2: View {
    let label: String
    @Binding var text: String
    var placeholder = ""
    var keyboard: UIKeyboardType = .default
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(F.xs).foregroundStyle(T.muted)
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(Color(hex: 0x5A5A5E)))
                .font(F.body).keyboardType(keyboard).autocorrectionDisabled().textInputAutocapitalization(.never)
                .padding(.horizontal, 14).frame(height: 46).background(T.card2).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
    }
}

/// Сегменты в стиле приложения.
struct Segments: View {
    let items: [(String, String)]
    @Binding var selected: String
    /// Число в жёлтом кружке рядом с названием сегмента: сколько дел в нём ждёт клиента.
    var badges: [String: Int] = [:]
    /// Подложка: на карточке сегменты лежат на её втором тоне.
    var fill = T.card
    var body: some View {
        HStack(spacing: 4) {
            ForEach(items, id: \.0) { it in
                let count = badges[it.0] ?? 0
                Button { withAnimation(.easeOut(duration: 0.15)) { selected = it.0 } } label: {
                    HStack(spacing: 6) {
                        Text(it.1).font(.app(15, .semibold)).lineLimit(1).minimumScaleFactor(0.8)
                            .foregroundStyle(selected == it.0 ? .white : Color(hex: 0xBDBDC2))
                        if count > 0 {
                            Text("\(count)").font(.app(12, .medium)).foregroundStyle(.black)
                                .frame(minWidth: 18, minHeight: 18).background(Circle().fill(T.yellow))
                        }
                    }
                    .frame(maxWidth: .infinity, minHeight: 38)
                    .background(selected == it.0 ? Color(hex: 0x48484A) : .clear)
                    .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                }.buttonStyle(.plain)
                .accessibilityLabel(it.1)
                .accessibilityValue(count > 0 ? "Ждёт действия: \(count)" : "")
                .accessibilityAddTraits(selected == it.0 ? .isSelected : [])
            }
        }
        .padding(4).background(fill).clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

// MARK: - Шаги агента
