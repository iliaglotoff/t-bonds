import Foundation

/// Keeps layout-driven scrolling separate from the reader's gestures.
struct ChatScrollFollow {
    private(set) var followsBottom = true
    private var userIsScrolling = false

    mutating func userScrollBegan() {
        userIsScrolling = true
        followsBottom = false
    }

    mutating func userScrollEnded(distanceFromBottom: CGFloat) {
        guard userIsScrolling else { return }
        userIsScrolling = false
        followsBottom = distanceFromBottom <= 48
    }

    /// Вопрос, к которому прокрутить ленту после ответа агента. Высокая карточка (купоны, корзина)
    /// иначе выталкивает вопрос и текст ответа за верх экрана, и кажется, что ничего не произошло.
    /// Короткий ответ ScrollView всё равно прижмёт к низу.
    static func replyAnchor(_ msgs: [ChatMsg]) -> UUID? {
        guard msgs.count >= 2, msgs[msgs.count - 1].me == false, msgs[msgs.count - 2].me else { return nil }
        return msgs[msgs.count - 2].id
    }
}
