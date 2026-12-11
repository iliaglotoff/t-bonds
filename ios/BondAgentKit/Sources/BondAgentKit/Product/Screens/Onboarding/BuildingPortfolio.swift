import SwiftUI
import SceneKit

/// Экран ожидания, пока сервер собирает портфель: объёмный знак агента покачивается,
/// вокруг него плавно идёт дуга с тающим хвостом. Сервер отвечает одним запросом и этапов
/// не сообщает, поэтому дуга не заполняется и долю готовности не показывает.
struct BuildingPortfolio: View {
    /// Фиксированный момент цикла, сек. Для тестов и превью; nil — анимация идёт по часам.
    var at: Double? = nil
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// Время одного оборота дуги, сек.
    nonisolated static let turn: Double = 1.8
    /// Длина дуги в долях окружности.
    static let arc = 0.34

    /// Положение головы дуги в момент `t`: доля оборота от верхней точки по часовой стрелке.
    nonisolated static func head(at t: Double) -> Double {
        let p = t.truncatingRemainder(dividingBy: turn) / turn
        return p < 0 ? p + 1 : p
    }

    private static let coin: CGFloat = 168, ringSize: CGFloat = 176, line: CGFloat = 5
    /// Объёмная сцена уже отрисовала первый кадр; до этого виден готовый снимок знака в той же позе.
    @State private var live = false

    /// Готовит знак заранее, пока клиент ещё на экране суммы: снимок в кэш и объёмную сцену с шейдерами.
    /// Иначе сцена собирается в первых кадрах ожидания и дуга запинается.
    static func prewarm(scale: CGFloat) {
        Task { _ = await ArtRenderer.image(.coin, px: Int((coin * min(scale, 3)).rounded())) }
        CoinStage.load { _ in }
    }

    var body: some View {
        let still = at ?? (reduceMotion ? 0 : nil)
        VStack(spacing: 26) {
            ZStack {
                if let still {
                    arc(still)
                    ArtImage(art: .coin, size: Self.coin)
                } else {
                    TimelineView(.animation) { tl in arc(tl.date.timeIntervalSinceReferenceDate) }
                    ArtImage(art: .coin, size: Self.coin).opacity(live ? 0 : 1)
                    SwayingCoin { withAnimation(.easeOut(duration: 0.2)) { live = true } }
                        .frame(width: Self.coin, height: Self.coin)
                        .opacity(live ? 1 : 0)
                }
            }
            .frame(width: Self.ringSize, height: Self.ringSize)
            Text("Собираем портфель").font(F.h3)
        }
        .accessibilityElement(children: .combine)
    }

    private func arc(_ t: Double) -> some View {
        // Градиент идёт вдоль дуги от прозрачного хвоста к жёлтой голове; поворачивается вся дуга целиком.
        // За головой цвет сразу гаснет, иначе скруглённый конец хвоста окрашивается с другого края градиента.
        Circle().trim(from: 0, to: Self.arc)
            .stroke(AngularGradient(stops: [.init(color: T.yellow.opacity(0), location: 0),
                                            .init(color: T.yellow, location: Self.arc),
                                            .init(color: T.yellow, location: Self.arc + 0.02),
                                            .init(color: T.yellow.opacity(0), location: Self.arc + 0.03),
                                            .init(color: T.yellow.opacity(0), location: 1)], center: .center),
                    style: StrokeStyle(lineWidth: Self.line, lineCap: .round))
            .rotationEffect(.degrees(-90 + 360 * (Self.head(at: t) - Self.arc)))
            .padding(Self.line / 2)
    }
}

/// Объёмный знак агента в том же свете, что и остальные иллюстрации; медленно поворачивается из стороны в сторону.
/// Сцена приходит готовой из `CoinStage`, а показывается только после первого отрисованного кадра.
private struct SwayingCoin: UIViewRepresentable {
    var onReady: () -> Void

    func makeUIView(context: Context) -> SCNView {
        let view = SCNView()
        view.backgroundColor = .clear
        view.isOpaque = false
        view.antialiasingMode = .multisampling4X
        view.isUserInteractionEnabled = false
        CoinStage.load { stage in
            view.prepare([stage.scene]) { _ in
                DispatchQueue.main.async {
                    view.scene = stage.scene
                    view.pointOfView = stage.camera
                    stage.restartSway()
                    view.isPlaying = true
                    // Кадр с готовой сценой уходит на экран со следующим проходом отрисовки.
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { onReady() }
                }
            }
        }
        return view
    }

    func updateUIView(_ view: SCNView, context: Context) {}

    static func dismantleUIView(_ view: SCNView, coordinator: ()) {
        view.isPlaying = false
        view.scene = nil
    }
}

/// Объёмная сцена знака. Собирается один раз в фоне и переиспользуется при следующих сборках портфеля.
final class CoinStage {
    let scene: SCNScene
    let camera: SCNNode
    private let pivot = SCNNode()

    private static let queue = DispatchQueue(label: "tbonds.coin-stage", qos: .userInitiated)
    private static var built: CoinStage?
    private static var waiting: [(CoinStage) -> Void] = []

    private init() {
        (scene, camera) = ArtRenderer.makeStudioScene()
        pivot.addChildNode(ArtRenderer.productCoin())
        scene.rootNode.addChildNode(pivot)
    }

    /// Отдаёт сцену на главном потоке; при первом вызове собирает её в фоне.
    static func load(_ done: @escaping (CoinStage) -> Void) {
        if let built { done(built); return }
        waiting.append(done)
        guard waiting.count == 1 else { return }
        queue.async {
            let stage = CoinStage()
            DispatchQueue.main.async {
                built = stage
                let all = waiting
                waiting = []
                all.forEach { $0(stage) }
            }
        }
    }

    /// Покачивание начинается с нулевого поворота — в той же позе, что и снимок знака, — и сразу в движении.
    func restartSway() {
        let sway = CABasicAnimation(keyPath: "eulerAngles.y")
        sway.fromValue = Self.swayFrom
        sway.toValue = Self.swayTo
        sway.duration = Self.swayDuration
        sway.autoreverses = true
        sway.repeatCount = .infinity
        sway.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        sway.timeOffset = Self.swayStart * Self.swayDuration
        pivot.removeAnimation(forKey: "sway")
        pivot.addAnimation(sway, forKey: "sway")
    }

    static let swayFrom = -0.62, swayTo = 0.16, swayDuration = 1.5

    /// Доля полупериода, на которой кривая easeInEaseOut (0.42, 0, 0.58, 1) проходит через нулевой поворот.
    static let swayStart: Double = {
        let target = -swayFrom / (swayTo - swayFrom)
        func bezier(_ s: Double, _ p1: Double, _ p2: Double) -> Double {
            3 * (1 - s) * (1 - s) * s * p1 + 3 * (1 - s) * s * s * p2 + s * s * s
        }
        var lo = 0.0, hi = 1.0
        for _ in 0..<40 {
            let mid = (lo + hi) / 2
            if bezier(mid, 0, 1) < target { lo = mid } else { hi = mid }
        }
        return bezier((lo + hi) / 2, 0.42, 0.58)
    }()
}
