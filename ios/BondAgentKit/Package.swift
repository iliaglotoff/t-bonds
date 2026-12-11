// swift-tools-version: 6.0
import PackageDescription

// Облигационный агент — модули продукта для встраивания в приложение Т-Инвестиций.
// Product/   — ядро, данные, состояние, граница с хозяином, экраны и точки встраивания.
// DesignKit/ — шрифт, цвета, компоненты, логотипы, график.
let package = Package(
    name: "BondAgentKit",
    defaultLocalization: "ru",
    platforms: [.iOS(.v18)],
    products: [
        .library(name: "BondAgentKit", targets: ["BondAgentKit"]),
    ],
    targets: [
        .target(
            name: "BondAgentKit",
            resources: [.process("DesignKit/Fonts"), .process("DesignKit/GoalImages")],
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
        .testTarget(name: "BondAgentKitTests", dependencies: ["BondAgentKit"], resources: [.copy("Fixtures")]),
    ]
)
