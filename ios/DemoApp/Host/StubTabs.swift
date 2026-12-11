import SwiftUI
import BondAgentKit
import UIKit

// Вкладка «Профиль»: раздел продукта с демо-пультом хозяина.

struct ProfileView: View {
    @EnvironmentObject var shell: HostStore
    var body: some View {
        AccountHubView(onDemo: { shell.showDemo = true })
    }
}

// MARK: - Пульт демо
