# 日程秘书 · CalendarSecretary

> 对着 Mac 说一句「明天下午三点和张老师开会」——本地大模型解析，写入 iCloud 日历，iPhone 自动同步并准时提醒。日程数据全程留在你的 Apple 设备生态里。

简体中文 | [English](README.en.md)

## 特性

- 🗣 **一句话建日程**：中文文字或语音输入。语音用 Apple Speech 端上识别，音频不上传。
- 🧠 **本地大模型解析**：默认 qwen3.5:4b（Ollama，Apple Silicon GPU 加速，约 4 GB），断网也能用；闲置 2 分钟自动卸载模型，不常驻内存。
- ☁️ **Mac 写入，iCloud 同步**：通过 EventKit 直接写入 iCloud 日历，iPhone / iPad / 其他 Mac 上自动出现，无需第三方服务。
- ⏰ **手机端本地提醒**：提醒是事件自带的 alarm，锁屏、离线、Mac 关机都照常触发——不依赖任何 App 常驻。
- 🌅 **晨间日程播报（可选）**：配合 iPhone「快捷指令」自动化，起床时自动推送（或朗读）当天安排，全部在手机上运行，不依赖 Mac 开机。
- 🧷 **确定性校验防翻车**：4B 模型只做语义抽取；日期校正、过去时间拦截、时长上限、防重复、写入回读校验全部由确定性代码兜底，默认先预览再写入。
- 🖥 **网页工作台**：月历视图 + 按住空格说话 + 预览确认；关掉页面约 5 秒后服务自动退出并让 Ollama 卸载模型。
- 🔒 **隐私优先**：无云 API、无遥测。网页服务只监听 `127.0.0.1`，带一次性访问 token。

## 工作原理

```
语音 / 文字
   │  Apple Speech（端上识别，音频不出设备）
   ▼
qwen3.5:4b（Ollama，本地约 4 GB，GPU 加速）
   │  只负责抽取标题 / 时间 / 地点 / 时长
   ▼
secretary.py 确定性校验（日期校正、时长上限、过去时间拦截、防重复、预览确认）
   │
   ▼
Calctl.app（EventKit）→ iCloud 日历「日程秘书」→ iPhone 日历可见 + 本地提醒
```

## 环境要求

- macOS 14+（Apple Silicon 推荐）
- Python 3.10+（零第三方依赖，仅标准库）
- [Ollama](https://ollama.com)：`ollama pull qwen3.5:4b`（约 4 GB，也可在 `config.json` 里换成其他模型）
- Xcode Command Line Tools（编译两个 Swift 小工具）

## 快速开始

```bash
git clone https://github.com/<your-username>/CalendarSecretary.git ~/CalendarSecretary
cd ~/CalendarSecretary
ollama pull qwen3.5:4b

# 编译 Calctl（日历读写）和 Listen（语音识别）两个 Swift 工具
./scripts/build_calctl.sh
./scripts/build_listen.sh

# 文字输入：先预览，确认后写入
python3 secretary.py --dry-run "明天下午三点和张老师开会，地点 A301"
python3 secretary.py "明天下午三点和张老师开会，地点 A301"

# 语音输入（说完停顿约 1.5 秒自动结束）
./scripts/talk.sh

# 查询
python3 secretary.py --brief            # 今天
python3 secretary.py --list 2026-12-05  # 指定日期
```

首次运行会弹窗请求三项系统权限，请点允许：

| 权限 | 归属 | 用途 |
| --- | --- | --- |
| 日历（完整访问） | Calctl | 读写 iCloud 日历 |
| 麦克风 | Listen | 录音 |
| 语音识别 | Listen | 端上中文识别 |

如果当时没点允许：系统设置 → 隐私与安全性 → 日历 / 麦克风 / 语音识别，勾选对应 App。

默认流程是「解析 → 打印预览 → 回车确认 → 写入」；非交互式调用必须加 `--yes`，只想预览用 `--dry-run`。

## 网页工作台

双击 `scripts/日程秘书.command`，或运行 `python3 desktop.py`，浏览器会打开月历视图：

- 点选日期查看安排，输入框里用中文描述日程，点「预览」核对后写入；
- 任意页面按住 **空格** 即可说话输入；
- 页面全部关闭约 5 秒后，后台服务自动退出并让 Ollama 立刻卸载模型（减少约 4 GB 内存占用）；
- 服务只监听本机随机端口，每次启动换端口，用 `.command` 或桌面图标打开即可，不要收藏旧地址。

## iPhone 端：同步与提醒

**事件同步**：日程写在 iCloud 日历里，iPhone 自动出现。默认提前 60 分钟提醒（全天事件为前一天 09:00），提醒随事件同步、由手机本地触发，锁屏/离线也有效，不需要 Mac 或 App 常驻。

**每天早上醒来收到当天日程**（可选，全部在 iPhone 上完成，不依赖 Mac 开机）：

1. 「快捷指令」新建「晨间日程」：添加「查找日历日程」（日历勾选「日程秘书」，筛选「开始日期 是 今天」「全天 是 否」，按开始日期排序）→「重复」拼接 `[HH:mm] · [标题]` 到变量 →「显示通知」（标题「今日日程 · N 项」）。
2. 「自动化」任选一种触发：睡眠定时起床 / 闹钟停止时 / 每天固定时间，动作选「运行快捷指令 → 晨间日程」。
3. 关闭「运行前询问」，并在自动化隐私设置里打开「允许锁定时运行」。先手动运行核对，再等自动触发。

如果还需要全天事件（生日等），再复制一份「查找 / 重复」，筛选改为「全天 是 是」即可。

## 配置（config.json）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `model` | `qwen3.5:4b` | Ollama 模型名，可换任意已 pull 的模型 |
| `ollama_url` | `http://127.0.0.1:11434` | Ollama 地址 |
| `ollama_keep_alive` | `2m` | 最后一次解析后模型驻留时长，超时自动卸载 |
| `timezone` | `Asia/Shanghai` | 解析「明天/下周一」时使用的时区 |
| `calendar` | `日程秘书` | 目标 iCloud 日历名（需先在日历 App 里建好） |
| `default_duration_minutes` | `60` | 未说时长时的默认时长 |
| `default_alarm_minutes` | `60` | 默认提前提醒分钟数，设为 `0` 则不提醒 |
| `calctl_app` / `listen_app` | `~/Library/...` | 两个 Swift 工具的安装位置（编译脚本自动生成） |
| `history_file` | `history.jsonl` | 写入流水文件名（已 gitignore） |

## 为什么不让模型直接写日历

4B 模型的日期算术不可靠：实测会把「下周一」算成再下一周、「周三」算成周一。所以模型只做语义抽取，
`secretary.py` 用正则独立解析原文日期（今天/明天/后天、周X/下周X、X月X日等），单日期场景直接校正模型输出；
「提前半小时 / 提前 20 分钟」也按原文覆盖。多日期句子会提示以模型拆分为准，请在预览里核对。

其它保护：

- 开始时间已过去、超过两年、结束不晚于开始、非全天超过 7 天 → 拒绝写入；
- 同一日历内「同标题 + 同一开始时间」→ 跳过，避免重复建日程；
- 每条写入结果回读校验，并记录到 `history.jsonl`；
- 暂不支持「每周三」这类重复日程，检测到会提示，只建最近一次。

## 项目结构

```
CalendarSecretary/
├── secretary.py            # 核心：LLM 调用、确定性校验、预览、写入
├── desktop.py              # 本地网页工作台（仅监听 127.0.0.1）
├── config.json             # 模型、时区、目标日历、默认时长/提醒
├── ui/                     # 工作台前端：月历、输入、语音、预览
│   ├── index.html
│   ├── app.js
│   └── style.css
├── native/
│   ├── calctl.swift        # EventKit CLI：日历列表 / 查询 / 新建 / 删除
│   └── listen.swift        # Apple Speech 端上中文语音识别
├── scripts/
│   ├── build_calctl.sh     # 编译 Calctl.app（ad-hoc 签名）
│   ├── build_listen.sh     # 编译 Listen.app（ad-hoc 签名）
│   ├── talk.sh             # 语音入口
│   └── 日程秘书.command     # 双击启动网页工作台
├── history.jsonl           # 写入流水（自动生成，已 gitignore）
└── README.md / README.en.md
```

## 已知限制

- 首次调用要加载约 4 GB 模型，约 5–8 秒；之后命中内存，1–2 秒出结果。
- 4B 模型偶尔把标题写得太泛（「评审」而不是「项目评审」），预览时可直接取消重说。
- 中文数字的复杂表达（「下个月第三个周五」）不在确定性解析范围内，依赖模型，务必看预览。
- 事件写入后 iCloud 同步到 iPhone 通常几秒到一分钟；离线时提醒仍按本地事件时间触发。

## 排错

```bash
ollama list        # 应能看到 qwen3.5:4b
ollama serve       # 服务未启动时手动运行（或 brew services start ollama）
```

重新编译 Swift 工具会改变 ad-hoc 签名；如果之后写入报 `CALENDAR_PERMISSION_DENIED`，重新跑一次
Calctl 的授权（`open -n ~/Library/Application\ Support/CalendarSecretary/Calctl.app --args calendars`）并在弹窗里允许。
