import SwiftUI
import SceneKit
import Metal

// Объёмная графика продукта: медальон T-Bonds, спидометр риска и медали профилей.
// Сцена собирается из простых тел SceneKit и снимается в картинку один раз; дальше картинка берётся из памяти.

enum Art: Hashable {
    /// Жёлтый медальон продукта в серебряном ободе.
    case coin
    /// Тот же медальон, повёрнутый на три четверти: стоит на постаменте, видна толщина обода.
    case coinTurned
    /// Медаль профиля в его металле: щит у спокойных, молния у рискованных.
    case medal(ProfileKind)
    /// Налоги: знак процента на жёлтом диске в серебряном ободе.
    case tax

    var key: String {
        switch self {
        case .coin: return "coin"
        case .coinTurned: return "coin-turned"
        case .medal(let k): return "medal-\(k.rawValue)"
        case .tax: return "tax"
        }
    }
}

enum ArtRenderer {
    private static let cache = NSCache<NSString, UIImage>()
    private static let queue = DispatchQueue(label: "tbonds.art3d", qos: .userInitiated)
    private static let device = MTLCreateSystemDefaultDevice()

    static func cached(_ art: Art, px: Int) -> UIImage? { cache.object(forKey: "\(art.key)@\(px)" as NSString) }

    static func image(_ art: Art, px: Int) async -> UIImage? {
        if let c = cached(art, px: px) { return c }
        return await withCheckedContinuation { cont in
            queue.async {
                if let c = cached(art, px: px) { cont.resume(returning: c); return }
                let img = render(art, px: px)
                if let img { cache.setObject(img, forKey: "\(art.key)@\(px)" as NSString) }
                cont.resume(returning: img)
            }
        }
    }

    private static func render(_ art: Art, px: Int) -> UIImage? {
        guard let device else { return nil }
        let (scene, cam) = makeStudioScene()
        let model: SCNNode
        switch art {
        case .coin: model = productCoin()
        case .coinTurned:
            model = productCoin()
            model.eulerAngles = SCNVector3(-0.1, 0.62, 0.02)
        case .medal(let kind): model = medal(kind)
        case .tax: model = percent()
        }
        scene.rootNode.addChildNode(model)

        let r = SCNRenderer(device: device, options: nil)
        r.scene = scene
        r.pointOfView = cam
        r.autoenablesDefaultLighting = false
        return r.snapshot(atTime: 0, with: CGSize(width: px, height: px), antialiasingMode: .multisampling4X)
    }

    static func makeStudioScene() -> (SCNScene, SCNNode) {
        let scene = SCNScene()
        scene.background.contents = UIColor.clear
        scene.lightingEnvironment.contents = studio
        scene.lightingEnvironment.intensity = 1.5

        let cam = SCNNode()
        cam.camera = SCNCamera()
        cam.camera?.fieldOfView = 24
        cam.camera?.wantsHDR = false
        cam.position = SCNVector3(0, 0, 6.4)
        scene.rootNode.addChildNode(cam)

        let key = SCNNode()
        key.light = SCNLight()
        key.light?.type = .directional
        key.light?.intensity = 900
        key.eulerAngles = SCNVector3(-0.7, -0.5, 0)
        scene.rootNode.addChildNode(key)

        return (scene, cam)
    }

    /// Студийный свет для отражений: светлый верх, тёмный низ и две мягкие панели.
    private static let studio: UIImage = {
        let size = CGSize(width: 512, height: 256)
        return UIGraphicsImageRenderer(size: size).image { ctx in
            let g = ctx.cgContext
            let colors = [UIColor(white: 0.92, alpha: 1), UIColor(white: 0.42, alpha: 1), UIColor(white: 0.06, alpha: 1)].map { $0.cgColor } as CFArray
            if let grad = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(), colors: colors, locations: [0, 0.5, 1]) {
                g.drawLinearGradient(grad, start: .zero, end: CGPoint(x: 0, y: size.height), options: [])
            }
            UIColor.white.setFill()
            g.fill(CGRect(x: 60, y: 28, width: 120, height: 54))
            g.fill(CGRect(x: 330, y: 44, width: 90, height: 40))
            UIColor(white: 1, alpha: 0.5).setFill()
            g.fill(CGRect(x: 210, y: 150, width: 150, height: 18))
        }
    }()

    // MARK: материалы и тела

    static func mat(_ hex: UInt32, metal: CGFloat, rough: CGFloat) -> SCNMaterial {
        let m = SCNMaterial()
        m.lightingModel = .physicallyBased
        m.diffuse.contents = UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255, blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        m.metalness.contents = metal
        m.roughness.contents = rough
        return m
    }

    /// Диск лицом к камере: толщина вдоль оси Z.
    static func disc(radius: CGFloat, depth: CGFloat, _ m: SCNMaterial, z: Float = 0) -> SCNNode {
        let c = SCNCylinder(radius: radius, height: depth)
        c.radialSegmentCount = 96
        c.materials = [m]
        let n = SCNNode(geometry: c)
        n.eulerAngles.x = .pi / 2
        n.position.z = z
        return n
    }

    static func ring(radius: CGFloat, pipe: CGFloat, _ m: SCNMaterial, z: Float = 0) -> SCNNode {
        let t = SCNTorus(ringRadius: radius, pipeRadius: pipe)
        t.ringSegmentCount = 96; t.pipeSegmentCount = 32
        t.materials = [m]
        let n = SCNNode(geometry: t)
        n.eulerAngles.x = .pi / 2
        n.position.z = z
        return n
    }

    /// Плоская фигура, выдавленная на камеру.
    static func relief(_ path: UIBezierPath, depth: CGFloat, _ m: SCNMaterial, z: Float) -> SCNNode {
        path.flatness = 0.004
        let s = SCNShape(path: path, extrusionDepth: depth)
        s.chamferRadius = depth < 0.08 ? 0 : min(0.03, depth / 3)
        s.materials = [m]
        let n = SCNNode(geometry: s)
        n.position.z = z + Float(depth) / 2
        return n
    }

    private static func roundedRect(_ r: CGRect, radius: CGFloat) -> UIBezierPath { UIBezierPath(roundedRect: r, cornerRadius: radius) }

    // MARK: медальон продукта

    /// Объёмная версия аватара агента: жёлтый диск, тёмный «визор» с двумя глазами и антенна.
    static func productCoin() -> SCNNode {
        let root = SCNNode()
        let silver = mat(0xD8DADF, metal: 1, rough: 0.22)
        let yellow = mat(0xFFD91A, metal: 0, rough: 0.34)
        let dark = mat(0x2A2A2D, metal: 0, rough: 0.45)
        root.addChildNode(disc(radius: 1.0, depth: 0.26, silver))
        root.addChildNode(ring(radius: 1.0, pipe: 0.1, silver, z: 0.1))
        root.addChildNode(disc(radius: 0.9, depth: 0.06, yellow, z: 0.14))
        root.addChildNode(relief(roundedRect(CGRect(x: -0.5, y: -0.42, width: 1.0, height: 0.66), radius: 0.2), depth: 0.1, dark, z: 0.17))
        for x in [-0.17, 0.17] as [CGFloat] {
            root.addChildNode(relief(roundedRect(CGRect(x: x - 0.075, y: -0.22, width: 0.15, height: 0.27), radius: 0.075), depth: 0.05, yellow, z: 0.27))
        }
        root.addChildNode(relief(roundedRect(CGRect(x: -0.04, y: 0.24, width: 0.08, height: 0.22), radius: 0.04), depth: 0.08, dark, z: 0.17))
        root.addChildNode(relief(UIBezierPath(ovalIn: CGRect(x: -0.09, y: 0.42, width: 0.18, height: 0.18)), depth: 0.1, dark, z: 0.17))
        root.eulerAngles = SCNVector3(-0.16, 0.34, 0.03)
        return root
    }

    // MARK: медаль профиля

    static func shield() -> UIBezierPath {
        let p = UIBezierPath()
        p.move(to: CGPoint(x: 0, y: 0.5))
        p.addCurve(to: CGPoint(x: 0.44, y: 0.36), controlPoint1: CGPoint(x: 0.16, y: 0.42), controlPoint2: CGPoint(x: 0.3, y: 0.38))
        p.addLine(to: CGPoint(x: 0.44, y: 0.02))
        p.addCurve(to: CGPoint(x: 0, y: -0.54), controlPoint1: CGPoint(x: 0.44, y: -0.26), controlPoint2: CGPoint(x: 0.24, y: -0.44))
        p.addCurve(to: CGPoint(x: -0.44, y: 0.02), controlPoint1: CGPoint(x: -0.24, y: -0.44), controlPoint2: CGPoint(x: -0.44, y: -0.26))
        p.addLine(to: CGPoint(x: -0.44, y: 0.36))
        p.addCurve(to: CGPoint(x: 0, y: 0.5), controlPoint1: CGPoint(x: -0.3, y: 0.38), controlPoint2: CGPoint(x: -0.16, y: 0.42))
        p.close()
        return p
    }

    private static func bolt() -> UIBezierPath {
        let p = UIBezierPath()
        let pts: [(CGFloat, CGFloat)] = [(0.14, 0.58), (-0.34, -0.06), (-0.04, -0.06), (-0.16, -0.58), (0.34, 0.1), (0.04, 0.1)]
        p.move(to: CGPoint(x: pts[0].0, y: pts[0].1))
        for q in pts.dropFirst() { p.addLine(to: CGPoint(x: q.0, y: q.1)) }
        p.close()
        return p
    }

    private static func medal(_ k: ProfileKind) -> SCNNode {
        let root = SCNNode()
        let body = mat(k.tintHex, metal: 1, rough: 0.3)
        let face = mat(k.tintHex, metal: 1, rough: 0.5)
        let sign = mat(k.tintHex, metal: 1, rough: 0.16)
        root.addChildNode(disc(radius: 1.0, depth: 0.26, body))
        root.addChildNode(ring(radius: 1.0, pipe: 0.1, body, z: 0.1))
        root.addChildNode(disc(radius: 0.9, depth: 0.06, face, z: 0.13))
        root.addChildNode(ring(radius: 0.74, pipe: 0.025, sign, z: 0.17))
        root.addChildNode(relief(k.calm ? shield() : bolt(), depth: 0.14, sign, z: 0.16))
        // Чем рискованнее профиль, тем сильнее медаль развёрнута.
        root.eulerAngles = SCNVector3(-0.14, k.calm ? 0.3 : 0.46, k.calm ? 0.02 : -0.1)
        return root
    }

    // MARK: цели

    static func box(_ w: CGFloat, _ h: CGFloat, _ l: CGFloat, chamfer: CGFloat = 0.02, _ m: SCNMaterial,
                            at p: SCNVector3 = SCNVector3Zero) -> SCNNode {
        let b = SCNBox(width: w, height: h, length: l, chamferRadius: chamfer)
        b.materials = [m]
        let n = SCNNode(geometry: b)
        n.position = p
        return n
    }

    static func poly(_ pts: [(CGFloat, CGFloat)]) -> UIBezierPath {
        let p = UIBezierPath()
        p.move(to: CGPoint(x: pts[0].0, y: pts[0].1))
        for q in pts.dropFirst() { p.addLine(to: CGPoint(x: q.0, y: q.1)) }
        p.close()
        return p
    }

    /// Фигура в плоскости XY, выдавленная симметрично вдоль Z.
    static func slab(_ path: UIBezierPath, depth: CGFloat, chamfer: CGFloat = 0.02, _ m: SCNMaterial) -> SCNNode {
        path.flatness = 0.004
        let s = SCNShape(path: path, extrusionDepth: depth)
        s.chamferRadius = chamfer
        s.materials = [m]
        return SCNNode(geometry: s)
    }

    private static let silverM = { mat(0xD8DADF, metal: 1, rough: 0.24) }
    private static let yellowM = { mat(0xFFD91A, metal: 0, rough: 0.36) }
    private static let darkM = { mat(0x2A2A2D, metal: 0, rough: 0.45) }

    // MARK: налоги

    private static func percent() -> SCNNode {
        let root = SCNNode()
        let silver = silverM(), dark = darkM()
        root.addChildNode(disc(radius: 1.0, depth: 0.24, silver))
        root.addChildNode(ring(radius: 1.0, pipe: 0.1, silver, z: 0.1))
        root.addChildNode(disc(radius: 0.9, depth: 0.06, yellowM(), z: 0.13))
        for (x, y) in [(Float(-0.31), Float(0.3)), (0.31, -0.3)] {
            let zero = ring(radius: 0.17, pipe: 0.065, dark, z: 0.2)
            zero.position.x = x; zero.position.y = y
            root.addChildNode(zero)
        }
        let bar = box(0.13, 1.12, 0.12, chamfer: 0.05, dark, at: SCNVector3(0, 0, 0.2))
        bar.eulerAngles.z = -.pi / 4
        root.addChildNode(bar)
        root.eulerAngles = SCNVector3(-0.14, 0.38, 0.03)
        return root
    }

    // MARK: спидометр

    static func gauge() -> (body: SCNNode, needle: SCNNode) {
        let root = SCNNode()
        // Цвета продукта: серебряный корпус, жёлтый циферблат, тёмные шкала и стрелка — как у медальона T-Bonds.
        let white = mat(0xD8DADF, metal: 1, rough: 0.22)
        let dial = mat(0xFFD91A, metal: 0, rough: 0.34)
        let fill = mat(0xF2B300, metal: 0, rough: 0.4)
        let blue = mat(0x2A2A2D, metal: 0, rough: 0.45)

        let tube = SCNTube(innerRadius: 0.8, outerRadius: 1.0, height: 0.46)
        tube.radialSegmentCount = 96
        tube.materials = [white]
        let rim = SCNNode(geometry: tube)
        rim.eulerAngles.x = .pi / 2
        root.addChildNode(rim)
        root.addChildNode(ring(radius: 0.9, pipe: 0.1, white, z: 0.23))
        root.addChildNode(disc(radius: 0.82, depth: 0.06, dial, z: -0.02))

        // Нижняя заливка циферблата.
        let seg = UIBezierPath()
        let a = asin(0.36 / 0.78)
        seg.addArc(withCenter: .zero, radius: 0.78, startAngle: .pi + a, endAngle: 2 * .pi - a, clockwise: true)
        seg.close()
        root.addChildNode(relief(seg, depth: 0.02, fill, z: 0.012))

        // Дуга шкалы и семь делений: слева направо растёт риск.
        let arc = UIBezierPath(arcCenter: .zero, radius: 0.56, startAngle: .pi * 1.02, endAngle: -.pi * 0.02, clockwise: false)
        let stroked = UIBezierPath(cgPath: arc.cgPath.copy(strokingWithWidth: 0.035, lineCap: .round, lineJoin: .round, miterLimit: 1))
        root.addChildNode(relief(stroked, depth: 0.02, blue, z: 0.012))
        for kind in ProfileKind.allCases {
            let angle = CGFloat(gaugeRotation(kind.level)) + .pi / 2
            let mark = SCNBox(width: 0.085, height: 0.15, length: 0.035, chamferRadius: 0.018)
            let color = mat(kind.tintHex, metal: 0, rough: 0.65)
            color.lightingModel = .constant
            mark.materials = [color]
            let tick = SCNNode(geometry: mark)
            tick.position = SCNVector3(Float(cos(angle) * 0.63), Float(sin(angle) * 0.63), 0.045)
            tick.eulerAngles.z = gaugeRotation(kind.level)
            root.addChildNode(tick)
        }

        let needle = SCNNode()
        let cap = SCNCapsule(capRadius: 0.05, height: 0.6)
        cap.materials = [blue]
        let stick = SCNNode(geometry: cap)
        stick.position.y = 0.24
        needle.addChildNode(stick)
        needle.position.z = 0.1
        root.addChildNode(needle)
        root.addChildNode(disc(radius: 0.11, depth: 0.1, blue, z: 0.1))

        root.eulerAngles = SCNVector3(-0.18, -0.42, 0.04)
        return (root, needle)
    }

    static func gaugeRotation(_ level: Int) -> Float {
        let last = ProfileKind.allCases.count - 1
        return .pi / 2 - Float(max(0, min(last, level - 1))) * .pi / Float(last)
    }
}

/// Интерактивна только стрелка. Камера и положение корпуса фиксированы.
struct ProfileGauge: UIViewRepresentable {
    let level: Int
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    final class Coordinator {
        var needle: SCNNode?
        var level: Int?
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> SCNView {
        let view = SCNView()
        let (scene, camera) = ArtRenderer.makeStudioScene()
        let gauge = ArtRenderer.gauge()
        gauge.needle.eulerAngles.z = ArtRenderer.gaugeRotation(level)
        gauge.needle.isHidden = level == 0
        scene.rootNode.addChildNode(gauge.body)
        view.backgroundColor = .clear
        view.isOpaque = false
        view.antialiasingMode = .multisampling4X
        view.scene = scene
        view.pointOfView = camera
        view.isUserInteractionEnabled = false
        context.coordinator.needle = gauge.needle
        context.coordinator.level = level
        return view
    }

    func updateUIView(_ view: SCNView, context: Context) {
        guard context.coordinator.level != level, let needle = context.coordinator.needle else { return }
        let previousLevel = context.coordinator.level
        context.coordinator.level = level
        let rotation = ArtRenderer.gaugeRotation(level)
        needle.removeAction(forKey: "profileRotation")
        needle.isHidden = level == 0
        if reduceMotion || previousLevel == 0 || level == 0 {
            needle.eulerAngles.z = rotation
            return
        }
        // The end marks are 180° apart. Follow the dial even on a full sweep.
        let action = SCNAction.rotateTo(x: 0, y: 0, z: CGFloat(rotation), duration: 0.45, usesShortestUnitArc: false)
        action.timingMode = .easeInEaseOut
        needle.runAction(action, forKey: "profileRotation")
    }
}

/// Картинка объёмного объекта. Пока сцена снимается, место пустое; затем объект проявляется.
struct ArtImage: View {
    let art: Art
    var size: CGFloat
    /// Лёгкое покачивание — для крупных объектов в шапке.
    var floats = false
    @State private var image: UIImage?
    @Environment(\.displayScale) private var scale
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let px = Int((size * min(scale, 3)).rounded())
        let img = image ?? ArtRenderer.cached(art, px: px)
        Group {
            if floats && !reduceMotion {
                // Анимация живёт только внутри картинки: переходы экрана и нажатия вокруг она не затрагивает.
                picture(img).phaseAnimator([false, true]) { v, up in v.offset(y: up ? -5 : 5) } animation: { _ in .easeInOut(duration: 2.6) }
            } else { picture(img) }
        }
        .frame(width: size, height: size)
        .task(id: art) { image = await ArtRenderer.image(art, px: px) }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    @ViewBuilder private func picture(_ img: UIImage?) -> some View {
        if let img { Image(uiImage: img).resizable().scaledToFit() } else { Color.clear }
    }
}
