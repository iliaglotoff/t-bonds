#!/usr/bin/env bash
# Собирает пакет BondAgentKit отдельно от демо-приложения.
# Если продукт сошлётся на экран или состояние оболочки (DemoApp/), сборка упадёт:
# в пакете оболочки просто нет.
set -euo pipefail
cd "$(dirname "$0")/../BondAgentKit"
xcodebuild -scheme BondAgentKit -destination 'generic/platform=iOS Simulator' \
  -derivedDataPath ../build/package -quiet build
echo "BondAgentKit собирается без оболочки."
