#!/usr/bin/env bash
# Reproducible macOS build for Daily Pilot's headless remote host (based on MIT-licensed onekb/OpenUU v0.12.3).
set -euo pipefail

SRC_DIR="${1:-$HOME/.daily-pilot/build/openuu-src}"
OUT_APP="${2:-$HOME/.daily-pilot/runtime/DailyPilotRemote.app}"

if [ -f "$HOME/.cargo/env" ]; then
  # shellcheck disable=SC1091
  source "$HOME/.cargo/env"
fi

if [ ! -d "$SRC_DIR/.git" ]; then
  mkdir -p "$(dirname "$SRC_DIR")"
  git clone --depth 1 --branch v0.12.3 https://github.com/onekb/OpenUU.git "$SRC_DIR"
fi

# Apply headless host runner + Swift 6.3 compatibility patches idempotently.
RUNNER_SWIFT="$SRC_DIR/apps/macos/Sources/OpenUUApp/App/HeadlessHostRunner.swift"
cat > "$RUNNER_SWIFT" <<'SWIFT'
import AppKit
import Foundation

/// Headless background host runner embedded for Daily Pilot (`--headless-host`).
/// Runs the full OpenUU MIT host core (QUIC/WebRTC, H.264/HEVC, audio, multi-display, CGEvent)
/// with NO Dock icon, NO Cmd+Tab entry, NO menu bar icon, and NO desktop window.
@MainActor
enum HeadlessHostRunner {
    static let flag = "--headless-host"

    private static var retainedAppState: AppState?
    private static var sigTermSource: DispatchSourceSignal?
    private static var sigIntSource: DispatchSourceSignal?

    private static func argValue(_ name: String) -> String? {
        let args = CommandLine.arguments
        var i = 1
        while i < args.count {
            if args[i] == name, i + 1 < args.count {
                return args[i + 1]
            }
            i += 1
        }
        return nil
    }

    static func runIfRequested() -> Bool {
        guard CommandLine.arguments.contains(flag) else { return false }

        let app = NSApplication.shared
        // Prohibited = completely invisible background agent (no Dock, no menu bar, no window switcher).
        app.setActivationPolicy(.prohibited)

        let portNum = UInt16(argValue("--port") ?? "") ?? 39481
        let envPin = (ProcessInfo.processInfo.environment["DAILY_PILOT_REMOTE_PIN"] ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let pinArg = (argValue("--pin") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let chosenPin = envPin.isEmpty ? pinArg : envPin

        let state = AppState()
        state.hostPort = portNum
        state.suppressAntiFraudWarning = true
        if !chosenPin.isEmpty {
            state.hostPIN = chosenPin
        }
        state.startHost()
        retainedAppState = state

        let msg = "DAILY_PILOT_REMOTE_READY port=\(state.hostPort) running=\(state.isHostRunning) screen=\(state.hasScreenRecordingPermission) ax=\(state.hasAccessibilityPermission)\n"
        FileHandle.standardError.write(Data(msg.utf8))

        signal(SIGTERM, SIG_IGN)
        signal(SIGINT, SIG_IGN)

        let shutdown: @Sendable () -> Void = {
            Task { @MainActor in
                await retainedAppState?.stopHostService()
                retainedAppState = nil
                NSApp.terminate(nil)
                Darwin.exit(0)
            }
        }
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler(handler: shutdown)
        term.resume()
        sigTermSource = term

        let intr = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        intr.setEventHandler(handler: shutdown)
        intr.resume()
        sigIntSource = intr

        app.run()
        return true
    }
}
SWIFT

python3 - "$SRC_DIR" <<'PY'
from pathlib import Path
import sys

src = Path(sys.argv[1])
main_swift = src / "apps/macos/Sources/OpenUUApp/App/main.swift"
text = main_swift.read_text(encoding="utf-8")
if "HeadlessHostRunner.runIfRequested()" not in text:
    old = "if !DockProxyRunner.runIfRequested() {"
    new = "if !DockProxyRunner.runIfRequested() && !HeadlessHostRunner.runIfRequested() {"
    if old in text:
        main_swift.write_text(text.replace(old, new, 1), encoding="utf-8")
    else:
        raise SystemExit(f"Could not patch {main_swift}: expected pattern not found")

dock_swift = src / "apps/macos/Sources/OpenUUApp/Host/LiveDockIconExtractor.swift"
dtext = dock_swift.read_text(encoding="utf-8")
old_expr = """            let maxCornerSpread = refSamples.map {
                abs($0.r - refR) + abs($0.g - refG) + abs($0.b - refB) + abs($0.a - refA)
            }.max() ?? 999"""
new_expr = """            let maxCornerSpread = refSamples.map { sample -> Int in
                let dr = abs(sample.r - refR)
                let dg = abs(sample.g - refG)
                let db = abs(sample.b - refB)
                let da = abs(sample.a - refA)
                return dr + dg + db + da
            }.max() ?? 999"""
if old_expr in dtext:
    dock_swift.write_text(dtext.replace(old_expr, new_expr, 1), encoding="utf-8")
PY

mkdir -p "$SRC_DIR/target/release"
cargo build --manifest-path "$SRC_DIR/Cargo.toml" -p openuu-core --release --target aarch64-apple-darwin
cp "$SRC_DIR/target/aarch64-apple-darwin/release/libopenuu_core.a" "$SRC_DIR/target/release/libopenuu_core.a"

swift build --disable-sandbox --package-path "$SRC_DIR/apps/macos" -c release --arch arm64
BIN_PATH="$(swift build --disable-sandbox --package-path "$SRC_DIR/apps/macos" -c release --arch arm64 --show-bin-path)/OpenUUApp"

rm -rf "$OUT_APP"
mkdir -p "$OUT_APP/Contents/MacOS" "$OUT_APP/Contents/Resources"
cp "$BIN_PATH" "$OUT_APP/Contents/MacOS/DailyPilotRemote"
strip -x "$OUT_APP/Contents/MacOS/DailyPilotRemote" || true
chmod 755 "$OUT_APP/Contents/MacOS/DailyPilotRemote"

cat > "$OUT_APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>DailyPilotRemote</string>
  <key>CFBundleIdentifier</key>
  <string>app.dailypilot.remote</string>
  <key>CFBundleName</key>
  <string>DailyPilotRemote</string>
  <key>CFBundleDisplayName</key>
  <string>Daily Pilot Remote</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.20.0</string>
  <key>CFBundleVersion</key>
  <string>12000</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Daily Pilot Remote connects directly to your phone over your local network or Tailscale.</string>
  <key>NSScreenCaptureUsageDescription</key>
  <string>Daily Pilot Remote captures your desktop and system audio when you open remote control from your phone.</string>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$OUT_APP"
echo "BUILT_HEADLESS_HOST=$OUT_APP"
ls -lh "$OUT_APP/Contents/MacOS/DailyPilotRemote"
