import SwiftUI
import UIKit

// Подсказки под ответом агента: продолжения именно этого вопроса и этого ответа.
// Считает код по тексту последней пары сообщений и по тому, что приложено к ответу
// (подборка, покупка, поручение). Подсказка только отправляет вопрос агенту — сделку она не совершает.

private func followUp(_ title: String, _ prompt: String, draft: Bool = false) -> ChatContextAction {
    ChatContextAction(title: title, prompt: prompt, draft: draft)
}

private enum FollowUp {
    static let portfolio = followUp("Что у меня в портфеле?", "Что у меня в портфеле?")
    static let cash = followUp("Сколько свободно на счёте?", "Сколько свободных денег на счёте?")
    static let coupons = followUp("Ближайшие купоны", "Когда и сколько купонов придёт по моему портфелю?")
    static let offers = followUp("Оферты и погашения", "Какие оферты и погашения ближайшие в моём портфеле?")
    static let shares = followUp("Доли компаний", "Какие доли компаний в моём портфеле и есть ли превышения лимита?")
    static let tax = followUp("Налог с купонов", "Какой налог удержат с купонов по моему портфелю?")
    static func pick(_ hasProfile: Bool) -> ChatContextAction {
        hasProfile ? followUp("Подобрать по профилю", "Подбери облигации по моему профилю")
                   : followUp("Подобрать облигации", "Подбери надёжные облигации с рейтингом не ниже A-")
    }
}

/// До трёх продолжений последнего ответа агента; пусто — агент ещё не ответил.
func chatFollowUps(_ messages: [ChatMsg], hasProfile: Bool) -> [ChatContextAction] {
    guard let last = messages.last, !last.me else { return [] }
    let scenario = chatContextActions(messages)   // незавершённая продажа — свои продолжения
    if !scenario.isEmpty { return scenario }

    let answer = last.text.lowercased()
    let asked = messages.last(where: { $0.me })?.text ?? ""
    let question = asked.lowercased()
    func has(_ text: String, _ words: String...) -> Bool { words.contains { text.contains($0) } }
    var out: [ChatContextAction] = []

    if last.instruction != nil {
        out = [followUp("Ещё одно поручение", "Поручение: ", draft: true),
               followUp("Мои поручения", "Какие поручения я дал агенту?")]
    } else if has(answer, "не удалось получить", "не удалось загрузить", "попробуйте ещё раз", "попробуйте еще раз", "не ответил"), !asked.isEmpty {
        out = [followUp("Повторить вопрос", asked), FollowUp.portfolio]
    } else if has(answer, "работаю только с облигациями") {
        out = [FollowUp.pick(hasProfile), FollowUp.portfolio]
    } else if has(answer, "на указанный бюджет", "на бюджет", "увеличьте сумму", "изменить сумму", "не хватает", "недостаточно") {
        // На эту сумму купить не получилось: дальше — сколько денег есть и что уже куплено.
        // Сумму «на один лот» не предлагаем: лимиты профиля могут не пропустить и её.
        out = [FollowUp.cash, FollowUp.portfolio]
    } else if last.basket != nil {
        out = [followUp("Почему эти бумаги?", "Почему выбраны именно эти бумаги?"), FollowUp.cash]
    } else if last.table != nil {
        // Подборка: сузить её, не повторяя условие, которое клиент уже назвал.
        if !has(question, "офз") { out.append(followUp("Только ОФЗ", "Подбери только ОФЗ")) }
        if !has(question, "aa", "аа", "ааа", "aaa") { out.append(followUp("Рейтинг от AA", "Подбери облигации с рейтингом от AA")) }
        if !has(question, "год", "лет", "до 20") { out.append(followUp("Погашение до 2 лет", "Подбери облигации с погашением до 2 лет")) }
    } else if has(answer, "rgbi", "источник цен") || has(question, "график", "новост") {
        // Разбор цены и новостей одного выпуска: дальше — о нём же.
        out = [followUp("Параметры выпуска", "Покажи параметры этого выпуска: купон, погашение, оферта, рейтинг"),
               followUp("Доля в портфеле", "Какая доля этого выпуска в моём портфеле?")]
    } else if answer.hasPrefix("на счёте свободно") || has(question, "свободн", "остаток", "баланс") {
        out = [hasProfile ? followUp("Вложить по профилю", "Собери портфель по моему профилю на свободные деньги") : FollowUp.pick(false),
               FollowUp.portfolio]
    } else if has(question, "налог") {
        out = [FollowUp.coupons, FollowUp.portfolio]
    } else if has(question, "купон") {
        out = [FollowUp.tax, FollowUp.offers]
    } else if has(question, "оферт", "погаш") {
        out = [FollowUp.coupons, FollowUp.shares]
    } else if has(question, "портфел", "у меня", "на счёте", "на счете", "мои облигац", "доля", "доли", "лимит") {
        out = [FollowUp.coupons, FollowUp.offers, FollowUp.shares].filter { item in
            !(item == FollowUp.shares && has(question, "доля", "доли", "лимит"))
        }
    } else if has(answer, "решение за вами", "решаете вы", "решать вам") {
        out = [FollowUp.shares, followUp("Подобрать замену", "Подбери замену этой бумаге с рейтингом не ниже A-")]
    } else if has(question, "что такое", "как ", "почему", "зачем", "объясни", "чем ", "в чём", "в чем") {
        out = [followUp("Пример на цифрах", "Покажи это на примере с цифрами"), FollowUp.pick(hasProfile)]
    } else {
        out = [FollowUp.pick(hasProfile), FollowUp.portfolio]
    }
    return Array(out.prefix(3))
}

/// Продолжения последнего диалога и стартовые вопросы для профиля.
func profileChatSuggestions(_ messages: [ChatMsg]) -> [ChatContextAction] {
    var context: [ChatContextAction] = []
    if let end = messages.lastIndex(where: { !$0.me }),
       let start = messages[..<end].lastIndex(where: { $0.me }) {
        context = chatFollowUps(Array(messages[start...end]), hasProfile: true)
    }

    let selection = [
        followUp("Подбери облигации на мой срок\nс учетом моего уровня риска", FollowUp.pick(true).prompt),
        followUp("Подбери облигации компаний\nс рейтингом от AA и выше", "Подбери облигации с рейтингом от AA"),
        followUp("Подбери облигации Минфина\nна срок из моего профиля", "Подбери ОФЗ на срок из моего профиля")
    ]
    let payments = [
        followUp("Покажи, когда придут купоны\nи сколько я получу по портфелю", FollowUp.coupons.prompt),
        followUp("Рассчитай, сколько налога удержат\nс купонов по моим облигациям", FollowUp.tax.prompt),
        followUp("Покажи ближайшие даты оферт\nи погашений по моим облигациям", FollowUp.offers.prompt)
    ]
    let portfolio = [
        followUp("Проверь, есть ли в портфеле\nкомпании с долей выше лимита", FollowUp.shares.prompt),
        followUp("Покажи, сколько денег на счете\nсвободно для покупки облигаций", FollowUp.cash.prompt),
        followUp("Покажи, какие облигации сейчас\nесть в моем портфеле", FollowUp.portfolio.prompt)
    ]
    let recent = Set(messages.suffix(12).filter(\.me).map(\.text))
    var trading = selection
    if let sale = context.first(where: { $0.title == "Подготовить продажу" }) {
        trading.insert(followUp("Подготовь продажу всех облигаций\nи покажи заявки до отправки", sale.prompt), at: 0)
    }
    return [trading, payments, portfolio].map { choices in
        let fresh = choices.filter { !recent.contains($0.prompt) }
        return context.lazy.compactMap { action in fresh.first { $0.prompt == action.prompt } }.first
            ?? fresh.first ?? choices[0]
    }
}

/// Подсказки занимают не больше двух рядов: первые три и последняя (переход «Все темы» или «Назад»).
func cappedReplies<T>(_ items: [T], limit: Int = 4) -> [T] {
    guard items.count > limit, let last = items.last else { return items }
    return Array(items.prefix(limit - 1)) + [last]
}

/// Ширина кнопки-подсказки: текст в одну строку и поля по 12 pt.
func replyChipWidth(_ title: String) -> CGFloat {
    ceil((title as NSString).size(withAttributes: [.font: AppFont.ui(16)]).width) + 24
}

/// Подсказки, которые помещаются в заданное число рядов. Последняя (переход «Все темы» или «Назад») остаётся всегда:
/// лишние убираются перед ней.
func repliesFittingRows<T>(_ items: [T], widths: [CGFloat], available: CGFloat, rows: Int = 2, spacing: CGFloat = 10) -> [T] {
    var kept = Array(items.indices)
    func rowCount(_ indices: [Int]) -> Int {
        var count = 1
        var x: CGFloat = 0
        for i in indices {
            if x > 0 && x + widths[i] > available { count += 1; x = 0 }
            x += widths[i] + spacing
        }
        return count
    }
    while kept.count > 1, rowCount(kept) > rows { kept.remove(at: kept.count - 2) }
    return kept.map { items[$0] }
}

/// Кнопки строками, прижатыми к правому краю, как варианты ответа в чате поддержки.
struct TrailingFlow: Layout {
    var spacing: CGFloat = 10

    private func rows(_ subviews: Subviews, width: CGFloat) -> [[(Int, CGSize)]] {
        var out: [[(Int, CGSize)]] = [[]]
        var x: CGFloat = 0
        for (i, v) in subviews.enumerated() {
            let sz = v.sizeThatFits(ProposedViewSize(width: width, height: nil))
            if x > 0 && x + sz.width > width { out.append([]); x = 0 }
            out[out.count - 1].append((i, sz))
            x += sz.width + spacing
        }
        return out
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let w = proposal.width ?? 380
        let r = rows(subviews, width: w)
        let h = r.reduce(CGFloat(0)) { $0 + ($1.map { $0.1.height }.max() ?? 0) } + spacing * CGFloat(max(r.count - 1, 0))
        return CGSize(width: w, height: h)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in rows(subviews, width: bounds.width) {
            let rowW = row.reduce(CGFloat(0)) { $0 + $1.1.width } + spacing * CGFloat(max(row.count - 1, 0))
            let rowH = row.map { $0.1.height }.max() ?? 0
            var x = bounds.maxX - rowW
            for (i, sz) in row {
                subviews[i].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(width: sz.width, height: sz.height))
                x += sz.width + spacing
            }
            y += rowH + spacing
        }
    }
}
