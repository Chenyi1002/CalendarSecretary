#!/bin/bash
# 说一句话记日程：录音 -> 端上识别 -> 本地模型解析 -> 预览确认 -> 写入 iCloud 日历
cd "$(dirname "$0")/.."
exec python3 secretary.py --voice "$@"