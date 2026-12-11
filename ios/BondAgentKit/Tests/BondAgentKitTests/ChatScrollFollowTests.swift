import XCTest
@testable import BondAgentKit

final class ChatScrollFollowTests: XCTestCase {
    func testTouchPausesFollowing() {
        var follow = ChatScrollFollow()
        XCTAssertTrue(follow.followsBottom)
        follow.userScrollBegan()
        XCTAssertFalse(follow.followsBottom)
    }

    func testReadingHistoryRemainsPausedAcrossFurtherLayoutChanges() {
        var follow = ChatScrollFollow()
        follow.userScrollBegan()
        follow.userScrollEnded(distanceFromBottom: 600)
        // Stream growth, completion, cards and keyboard layout must not re-enable following.
        follow.userScrollEnded(distanceFromBottom: 0) // Non-user idle notification.
        XCTAssertFalse(follow.followsBottom)
    }

    func testReturningToBottomResumesFollowing() {
        var follow = ChatScrollFollow()
        follow.userScrollBegan()
        follow.userScrollEnded(distanceFromBottom: 600)
        XCTAssertFalse(follow.followsBottom)
        follow.userScrollBegan()
        follow.userScrollEnded(distanceFromBottom: 20)
        XCTAssertTrue(follow.followsBottom)
    }

    func testFinishedReplyScrollsToTheQuestion() {
        let question = ChatMsg(me: true, text: "Когда и сколько купонов придёт по моему портфелю?")
        let reply = ChatMsg(me: false, text: "За 90 дней — 29 купонов")
        XCTAssertEqual(ChatScrollFollow.replyAnchor([ChatMsg(me: false, text: "Привет"), question, reply]), question.id)
        // Вопрос ещё без ответа и пустой чат прокручиваются к низу.
        XCTAssertNil(ChatScrollFollow.replyAnchor([reply, question]))
        XCTAssertNil(ChatScrollFollow.replyAnchor([reply]))
        XCTAssertNil(ChatScrollFollow.replyAnchor([]))
    }

    func testMomentumAndBottomBounceDoNotInterruptGesture() {
        var follow = ChatScrollFollow()
        follow.userScrollBegan() // tracking
        follow.userScrollBegan() // interacting
        follow.userScrollBegan() // decelerating
        XCTAssertFalse(follow.followsBottom)
        follow.userScrollEnded(distanceFromBottom: -12)
        XCTAssertTrue(follow.followsBottom)
    }
}
