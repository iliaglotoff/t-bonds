import XCTest
@testable import BondAgentKit

final class ProfileAssessmentTests: XCTestCase {
    private let baseline: [QuizStep: [String]] = [
        .goal: ["growth"], .horizon: ["84"], .age: ["24_40"], .knowledge: ["cert"],
        .savings: ["gt10m"], .income: ["gt500"], .expenses: ["lt30"],
        .obligations: ["none"], .coupons: ["reinvest"], .risk: ["2"], .experience: ["bonds", "stocks"],
        .issuer: ["10"], .issues: ["10"], .gov: ["any"], .sectors: ["none"], .buy: ["market"]
    ]

    private func questionnaire(_ overrides: [QuizStep: [String]] = [:]) -> QuizState {
        var quiz = QuizState()
        for (index, step) in QuizStep.allCases.enumerated() {
            quiz.step = index
            for answer in overrides[step] ?? baseline[step] ?? [] {
                XCTAssertTrue(step.options.contains { $0.id == answer })
                quiz.pick(answer)
            }
            XCTAssertTrue(quiz.canGoOn)
        }
        return quiz
    }

    private func checkScale(_ initial: QuizState, cap: Int) {
        var quiz = initial
        for level in 1...7 {
            quiz.risk = level
            let result = assessProfile(quiz)
            XCTAssertEqual(result.kind.level, min(level, cap))
            XCTAssertEqual(result.why != nil, level > cap)
        }
    }

    func testEachTypeCanBeReachedAndAppliedToAnExistingProfile() {
        var quiz = questionnaire()
        var previous = Decl()
        for (index, kind) in ProfileKind.allCases.enumerated() {
            quiz.risk = index + 1
            XCTAssertEqual(assessProfile(quiz).kind, kind)
            previous = declFromQuiz(quiz, base: previous)
            XCTAssertEqual(previous.kind, kind)
            XCTAssertEqual(previous.min_rating, kind.minRating)
            XCTAssertEqual(previous.max_drawdown_pct, kind.drawdown)
            XCTAssertEqual(previous.risk_level, quiz.risk)
        }
    }

    func testNewLimitsRequireAnswersAndSurviveARetake() throws {
        var quiz = QuizState()
        let sector = try XCTUnwrap(SECTORS.first)
        for (step, answer) in [(QuizStep.issuer, "5"), (.issues, "12"), (.gov, "max:20"), (.sectors, sector)] {
            quiz.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: step))
            XCTAssertFalse(quiz.canGoOn)
            quiz.pick(answer)
            XCTAssertTrue(quiz.canGoOn)
        }
        var saved = declFromQuiz(quiz, base: nil)
        XCTAssertEqual(saved.max_issuer_share_pct, 5)
        XCTAssertEqual(saved.min_issues, 12)
        XCTAssertEqual(saved.min_gov_share_pct, 0)
        XCTAssertEqual(saved.max_gov_share_pct, 20)
        XCTAssertEqual(saved.excluded_sectors, [sector])
        saved.max_issuer_share_pct = 7.5
        var retake = QuizState(previous: saved)
        XCTAssertEqual(retake.picked(.issuer), ["7.5"])
        XCTAssertTrue(retake.options(for: .issuer).contains { $0.id == "7.5" })
        retake.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: .sectors))
        retake.pick("none")
        retake.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: .gov))
        XCTAssertEqual(retake.picked(.gov), ["max:20"])
        retake.pick(GovShare.any)
        let updated = declFromQuiz(retake, base: saved)
        XCTAssertEqual(updated.max_issuer_share_pct, 7.5)
        XCTAssertEqual(updated.min_issues, 12)
        XCTAssertEqual(updated.min_gov_share_pct, 0)
        XCTAssertEqual(updated.max_gov_share_pct, 100)
        XCTAssertTrue(updated.excluded_sectors.isEmpty)
    }

    func testStructureQuestionsComeLastAndRecommendationsAreOptional() throws {
        XCTAssertEqual(Array(QuizStep.allCases.suffix(5)), [.issuer, .issues, .sectors, .gov, .buy])
        for step in [QuizStep.issuer, .issues, .buy] {
            let recommended = try XCTUnwrap(step.recommendedOption)
            XCTAssertTrue(step.options.contains { $0.id == recommended })
            var quiz = QuizState()
            quiz.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: step))
            XCTAssertFalse(quiz.canGoOn)
            quiz.pick(try XCTUnwrap(step.options.first { $0.id != recommended }).id)
            XCTAssertTrue(quiz.canGoOn)
        }
    }

    func testUnlimitedIssuerChoiceSurvivesRetake() {
        let quiz = questionnaire([.issuer: ["100"]])
        let saved = declFromQuiz(quiz, base: nil)
        XCTAssertEqual(saved.max_issuer_share_pct, 100)
        let retake = QuizState(previous: saved)
        XCTAssertEqual(retake.picked(.issuer), ["100"])
        XCTAssertEqual(retake.options(for: .issuer).last?.label, "Без лимита на одну компанию")
    }

    func testEverySingleChoiceAtEveryRiskLevel() {
        let limits: [QuizStep: [String: Int]] = [
            .goal: ["save": 4], .horizon: ["12": 4], .age: ["60p": 5],
            .knowledge: ["none": 5, "basic": 6], .savings: ["none": 3],
            .income: ["none": 4], .expenses: ["gt100": 2, "50_100": 5],
            .obligations: ["gt50": 2, "30_50": 5]
        ]
        for step in QuizStep.allCases where !step.multi {
            for option in step.options {
                checkScale(questionnaire([step: [option.id]]), cap: limits[step]?[option.id] ?? 7)
            }
        }
    }

    func testEveryExperienceCombinationWithEveryKnowledgeLevel() {
        let instruments = QuizStep.experience.options.map(\.id).filter { $0 != "none" }
        for mask in 0..<(1 << instruments.count) {
            let choices = instruments.enumerated().compactMap { index, id in
                mask & (1 << index) != 0 ? id : nil
            }
            let experience = choices.isEmpty ? ["none"] : choices
            for knowledge in QuizStep.knowledge.options {
                let hasExperience = experience.contains { $0 != "deposits" && $0 != "none" }
                let cap: Int
                if knowledge.id == "none" { cap = hasExperience ? 5 : 3 }
                else if !hasExperience { cap = 5 }
                else if ["cert", "edu"].contains(knowledge.id), experience.contains("bonds"),
                        experience.contains("stocks") || experience.contains("margin") { cap = 7 }
                else { cap = 6 }
                checkScale(questionnaire([.experience: experience, .knowledge: [knowledge.id]]), cap: cap)
            }
        }
    }

    func testStrictestLimitWinsAndNoExperienceIsExclusive() {
        var quiz = questionnaire([.horizon: ["12"], .savings: ["none"], .obligations: ["gt50"]])
        checkScale(quiz, cap: 2)
        quiz.step = QuizStep.allCases.firstIndex(of: .experience)!
        quiz.pick("none")
        XCTAssertEqual(quiz.picked(.experience), ["none"])
        quiz.pick("bonds")
        XCTAssertEqual(quiz.picked(.experience), ["bonds"])
        quiz.pick("bonds")
        XCTAssertFalse(quiz.canGoOn)
    }

    func testRiskIsAnOrdinaryQuestionWithOneOptionPerProfile() throws {
        var quiz = QuizState()
        quiz.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: .risk))
        XCTAssertEqual(QuizStep.risk.options.map(\.id), ["1", "2", "3", "4", "5", "6", "7"])
        XCTAssertFalse(quiz.canGoOn)
        quiz.pick("5")
        XCTAssertTrue(quiz.canGoOn)
        XCTAssertEqual(quiz.risk, 5)
        XCTAssertEqual(declFromQuiz(quiz, base: nil).answers?["risk"], ["5"])
    }

    func testOfzShareChoicesMapToProfileBounds() {
        XCTAssertEqual(QuizStep.gov.options.map(\.label),
                       ["Без ОФЗ", "До 10%", "До 20%", "До 30%", "До 50%", "От 50%", "Без минимальной доли"])
        var d = Decl()
        for (id, minShare, maxShare) in [("none", 0.0, 0.0), ("max:30", 0, 30), ("min:50", 50, 100), ("any", 0, 100)] {
            GovShare.apply(id, to: &d)
            XCTAssertEqual(d.min_gov_share_pct, minShare)
            XCTAssertEqual(d.max_gov_share_pct, maxShare)
            XCTAssertEqual(GovShare.id(d), id)
        }
        d.min_gov_share_pct = 30; d.max_gov_share_pct = nil
        XCTAssertEqual(GovShare.id(d), "min:30")
        XCTAssertEqual(GovShare.label("min:30"), "От 30%")
        XCTAssertEqual(GovShare.text(d), "от 30%")
    }

    func testConservativeProfileCannotDropOfz() throws {
        var quiz = questionnaire([.risk: ["1"]])
        quiz.step = try XCTUnwrap(QuizStep.allCases.firstIndex(of: .gov))
        XCTAssertEqual(assessProfile(quiz).kind, .conservative)
        XCTAssertFalse(quiz.options(for: .gov).contains { $0.id == GovShare.none })
        var bold = questionnaire([.risk: ["5"]])
        bold.step = quiz.step
        XCTAssertTrue(bold.options(for: .gov).contains { $0.id == GovShare.none })
    }
}
