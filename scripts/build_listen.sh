#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$HOME/Library/Application Support/CalendarSecretary/Listen.app"
BIN="$APP/Contents/MacOS/listen"

mkdir -p "$APP/Contents/MacOS"

swiftc -O "$ROOT/native/listen.swift" -o "$BIN" -framework AVFoundation -framework Speech

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.zcy.calendarsecretary.listen</string>
  <key>CFBundleName</key><string>Listen</string>
  <key>CFBundleExecutable</key><string>listen</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSBackgroundOnly</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>按住说话，把语音转成文字后交给本地日程秘书。</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>在端上识别中文语音，音频不上传。</string>
</dict>
</plist>
PLIST

codesign --force --sign - --identifier com.zcy.calendarsecretary.listen "$APP" >/dev/null 2>&1 || true
echo "$BIN"