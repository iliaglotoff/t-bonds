import SwiftUI
import UIKit

/// Язык клавиатуры чата: сначала русский, а если клиент переключил язык сам — тот, что он выбрал,
/// до конца работы приложения.
enum ChatKeyboard {
    @MainActor static var language = "ru"

    /// Смайлы и диктовка — не язык, их выбор запоминать не нужно.
    static func language(of mode: String?) -> String? {
        guard let mode, mode != "emoji", mode != "dictation" else { return nil }
        return mode.split(whereSeparator: { $0 == "-" || $0 == "_" }).first.map(String.init)
    }

    /// Подходящая клавиатура среди включённых на телефоне; nil — такой нет, остаётся системная.
    static func index(of language: String, in modes: [String?]) -> Int? {
        modes.firstIndex { Self.language(of: $0) == language }
    }
}

/// Доступ к самому полю: перед отправкой применяет исправление, которое клавиатура предлагает для последнего слова.
@MainActor final class ChatFieldLink {
    weak var view: UITextView?

    /// Текст с исправленным последним словом; nil — поля на экране нет.
    func finishedText() -> String? {
        guard let view else { return nil }
        // Смена выделения заставляет клавиатуру принять предложенное исправление — как пробел, но без лишнего пробела.
        if view.isFirstResponder {
            view.inputDelegate?.selectionWillChange(view)
            view.inputDelegate?.selectionDidChange(view)
        }
        return view.text
    }
}

/// Поле ввода чата: растёт до четырёх строк, дальше прокручивается. На UITextView — только так полю
/// можно указать язык клавиатуры.
struct ChatField: UIViewRepresentable {
    @Binding var text: String
    @Binding var focus: Bool
    let link: ChatFieldLink
    var font: UIFont = AppFont.ui(17, .regular)
    var maxLines = 4

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> ChatTextView {
        let view = ChatTextView()
        view.delegate = context.coordinator
        link.view = view
        view.font = font
        view.textColor = .white
        view.backgroundColor = .clear
        view.textContainerInset = .zero
        view.textContainer.lineFragmentPadding = 0
        view.isScrollEnabled = true
        view.alwaysBounceVertical = false
        view.showsVerticalScrollIndicator = false
        view.accessibilityLabel = "Сообщение"
        view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return view
    }

    func updateUIView(_ view: ChatTextView, context: Context) {
        context.coordinator.field = self
        if view.text != text { view.text = text }
        // Поле ещё не на экране (чат только открывается): фокус возьмёт само, когда появится.
        view.wantsFocus = focus
        guard view.isFirstResponder != focus, view.window != nil else { return }
        // Фокус меняется после обновления экрана, иначе SwiftUI получит изменение состояния посреди отрисовки.
        DispatchQueue.main.async {
            let wanted = context.coordinator.field.focus
            guard view.isFirstResponder != wanted else { return }
            if wanted { view.becomeFirstResponder() } else { view.resignFirstResponder() }
        }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: ChatTextView, context: Context) -> CGSize? {
        guard let width = proposal.width, width.isFinite, width > 0 else { return nil }
        let line = ceil(font.lineHeight)
        guard !uiView.text.isEmpty else { return CGSize(width: width, height: line) }
        let fit = uiView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height
        return CGSize(width: width, height: min(max(fit, line), ceil(font.lineHeight * CGFloat(maxLines))))
    }

    @MainActor final class Coordinator: NSObject, UITextViewDelegate {
        var field: ChatField
        init(_ field: ChatField) { self.field = field }

        func textViewDidChange(_ view: UITextView) { field.text = view.text }
        func textViewDidBeginEditing(_ view: UITextView) { if !field.focus { field.focus = true } }
        func textViewDidEndEditing(_ view: UITextView) { if field.focus { field.focus = false } }
    }
}

final class ChatTextView: UITextView {
    override init(frame: CGRect, textContainer: NSTextContainer?) {
        super.init(frame: frame, textContainer: textContainer)
        NotificationCenter.default.addObserver(self, selector: #selector(inputModeChanged),
                                               name: UITextInputMode.currentInputModeDidChangeNotification, object: nil)
    }

    @available(*, unavailable) required init?(coder: NSCoder) { fatalError() }

    /// Фокус, который попросили до появления поля на экране.
    var wantsFocus = false

    override func didMoveToWindow() {
        super.didMoveToWindow()
        guard window != nil, wantsFocus, !isFirstResponder else { return }
        DispatchQueue.main.async { [weak self] in
            guard let self, self.window != nil, self.wantsFocus, !self.isFirstResponder else { return }
            _ = self.becomeFirstResponder()
        }
    }

    /// Язык подсказываем только в момент открытия клавиатуры: если отвечать им и во время набора,
    /// глобус перестаёт переключать язык.
    private var opening = false

    override func becomeFirstResponder() -> Bool {
        guard !isFirstResponder else { return super.becomeFirstResponder() }
        opening = true
        let done = super.becomeFirstResponder()
        DispatchQueue.main.async { [weak self] in self?.opening = false }
        return done
    }

    override var textInputMode: UITextInputMode? {
        guard opening else { return super.textInputMode }
        let modes = UITextInputMode.activeInputModes
        guard let i = ChatKeyboard.index(of: ChatKeyboard.language, in: modes.map(\.primaryLanguage)) else { return super.textInputMode }
        return modes[i]
    }

    @objc private func inputModeChanged() {
        guard isFirstResponder, !opening, let language = ChatKeyboard.language(of: super.textInputMode?.primaryLanguage) else { return }
        ChatKeyboard.language = language
    }
}
