#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Library/Application Support/CalendarSecretary/Calctl.app"
BIN="$APP/Contents/MacOS/calctl"

mkdir -p "$APP/Contents/MacOS"

swiftc -O "$ROOT/native/calctl.swift" -o "$BIN" -framework EventKit -framework AppKit

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.zcy.calendarsecretary</string>
  <key>CFBundleName</key><string>Calctl</string>
  <key>CFBundleExecutable</key><string>calctl</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSCalendarsFullAccessUsageDescription</key><string>读取和创建日程，用于本地日程秘书。</string>
  <key>NSCalendarsUsageDescription</key><string>读取和创建日程，用于本地日程秘书。</string>
</dict>
</plist>
PLIST

codesign --force --sign - --identifier com.zcy.calendarsecretary "$APP" >/dev/null 2>&1 || true
echo "$BIN"