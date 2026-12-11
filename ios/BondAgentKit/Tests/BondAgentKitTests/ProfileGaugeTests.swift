import XCTest
import SwiftUI
import SceneKit
@testable import BondAgentKit

@MainActor
final class ProfileGaugeTests: XCTestCase {
    private final class Selection: ObservableObject { @Published var level = 1 }
    private struct Preview: View {
        @ObservedObject var selection: Selection
        var body: some View {
            ProfileGauge(level: selection.level)
                .frame(width: 224, height: 224)
        }
    }

    func testNeedleTravelsBetweenColoredMarks() async throws {
        let selection = Selection()
        let host = UIHostingController(rootView: Preview(selection: selection))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 320, height: 320))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        try await Task.sleep(nanoseconds: 300_000_000)
        func sceneView(in view: UIView) -> SCNView? {
            if let scene = view as? SCNView { return scene }
            return view.subviews.compactMap { sceneView(in: $0) }.first
        }
        let view = try XCTUnwrap(sceneView(in: host.view))
        // Step the same scene explicitly so a busy simulator cannot skip the intermediate frame.
        let scene = try XCTUnwrap(view.scene)
        view.scene = nil
        let renderer = SCNRenderer(device: view.device, options: nil)
        renderer.scene = scene
        var sceneTime: TimeInterval = 0
        renderer.update(atTime: sceneTime)
        let root = scene.rootNode
        let stick = try XCTUnwrap(root.childNodes(passingTest: { node, _ in node.geometry is SCNCapsule }).first)
        let needle = try XCTUnwrap(stick.parent)
        let marks = try XCTUnwrap(needle.parent).childNodes.filter { $0.geometry is SCNBox }
        XCTAssertEqual(marks.count, 7)
        func angle(_ node: SCNNode) -> Float {
            let axis = node.presentation.simdTransform.columns.1
            return atan2(-axis.x, axis.y)
        }
        for (mark, kind) in zip(marks, ProfileKind.allCases) {
            let color = try XCTUnwrap(mark.geometry?.firstMaterial?.diffuse.contents as? UIColor)
            var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
            XCTAssertTrue(color.getRed(&r, green: &g, blue: &b, alpha: &a))
            let rgb = UInt32(round(r * 255)) << 16 | UInt32(round(g * 255)) << 8 | UInt32(round(b * 255))
            XCTAssertEqual(rgb, kind.tintHex)
        }
        for level in Array(2...7) + Array((1...6).reversed()) + [7, 1] {
            let old = angle(needle)
            let mark = marks[level - 1].position
            let target = atan2(-mark.x, mark.y)
            selection.level = level
            let clock = ContinuousClock()
            let deadline = clock.now + .seconds(5)
            while needle.action(forKey: "profileRotation") == nil && clock.now < deadline {
                try await Task.sleep(for: .milliseconds(10))
            }
            let action = try XCTUnwrap(needle.action(forKey: "profileRotation"))
            renderer.update(atTime: sceneTime)
            sceneTime += action.duration / 2
            renderer.update(atTime: sceneTime)
            let progress = (angle(needle) - old) / (target - old)
            XCTAssertTrue(progress > 0.01 && progress < 0.99, "Expected an intermediate angle on the way to level \(level)")
            sceneTime += action.duration
            renderer.update(atTime: sceneTime)
            XCTAssertEqual(angle(needle), target, accuracy: 0.01, "Expected the needle to reach level \(level)")
        }
    }
}
