#!/usr/bin/env python3
"""本地日程秘书：中文自然语言 -> 本地 Ollama 模型 -> iCloud 日历（EventKit）。

用法：
    python3 secretary.py "明天下午三点和张老师开会"
    python3 secretary.py --yes "下周一上午十点项目评审，地点 A301"
    python3 secretary.py --dry-run "周五晚上八点健身"
    python3 secretary.py --brief            # 今天剩下/全天安排，纯文本
    python3 secretary.py --list 2026-11-28 # 查某天

安全设计：
- 模型只负责把话解析成 JSON；日期必须由确定性代码校验（范围、先后、时长）。
- 默认先预览再确认；非交互式（无 TTY）必须显式 --yes 才会写入。
- 写入后执行回读校验；重复标题+同一开始时间会被拦截，避免重复建日程。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
CONFIG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
for _key in ("calctl_app", "listen_app"):
    CONFIG[_key] = str(Path(CONFIG[_key]).expanduser())
TZ = ZoneInfo(CONFIG["timezone"])
CALENDAR = CONFIG["calendar"]
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


# ---------------------------------------------------------------- calctl bridge

def calctl(*args: str, timeout: float = 60.0):
    """调用 Calctl.app。必须经 `open` 启动：TCC 日历权限属于该 app 身份，直接跑会被拒。"""
    out = Path(tempfile.mkdtemp(prefix="calctl-")) / "out.json"
    opened = subprocess.run(
        ["open", "-n", CONFIG["calctl_app"], "--args", *args, "--out", str(out)],
        capture_output=True, text=True,
    )
    if opened.returncode != 0:
        raise RuntimeError(f"无法启动 Calctl.app: {opened.stderr.strip()}")
    deadline = time.time() + timeout
    while time.time() < deadline:
        if out.exists() and out.stat().st_size > 0:
            time.sleep(0.1)  # 文件可能仍在写入
            text = out.read_text(encoding="utf-8").strip()
            if text:
                data = json.loads(text)
                if isinstance(data, dict) and "error" in data:
                    raise RuntimeError(str(data["error"]))
                return data
        time.sleep(0.2)
    raise TimeoutError(f"Calctl 超时（{timeout:.0f}s）：{' '.join(args)}")


def listen(timeout: float = 180.0) -> str:
    """录一句中文并做端上识别。首次运行会弹麦克风/语音识别授权。"""
    out = Path(tempfile.mkdtemp(prefix="listen-")) / "out.json"
    subprocess.run(
        ["open", "-n", CONFIG["listen_app"], "--args", "--out", str(out), "--locale", "zh-CN"],
        check=False,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if out.exists() and out.stat().st_size > 0:
            time.sleep(0.1)
            text = out.read_text(encoding="utf-8").strip()
            if text:
                data = json.loads(text)
                if isinstance(data, dict) and "error" in data:
                    raise RuntimeError(str(data["error"]))
                return str(data.get("text", "")).strip()
        time.sleep(0.2)
    raise TimeoutError("语音识别超时（是不是授权弹窗没点？）")


# ---------------------------------------------------------------------- LLM

def chat_json(text: str, now: datetime) -> dict:
    system = build_system_prompt(now)
    payload = {
        "model": CONFIG["model"],
        "stream": False,
        "think": False,  # 解析任务不需要思考链，关掉更快也更符合 JSON 约束
        "options": {"temperature": 0, "top_p": 0.9},
        # 工作台关闭后显式卸载；这个值只是浏览器崩溃等异常情况下的兜底。
        "keep_alive": CONFIG.get("ollama_keep_alive", "2m"),
        "messages": [
            {"role": "system", "content": system + "\n只输出一个 JSON 对象，不要 Markdown 代码块。"},
            {"role": "user", "content": text},
        ],
    }
    req = urllib.request.Request(
        CONFIG["ollama_url"].rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕过本机代理环境变量
    with opener.open(req, timeout=180) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    content = body["message"]["content"]
    # 去掉可能的 ```json 围栏，再截取第一个完整 JSON 对象
    if "```" in content:
        content = content.replace("```json", "```").split("```")[1] if content.count("```") >= 2 else content.replace("```", "")
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start >= 0 and end > start:
            return json.loads(content[start:end + 1])
        raise RuntimeError(f"模型输出不是 JSON：{content[:400]}")


def unload_model() -> None:
    """让 Ollama 立刻释放模型占用的统一内存/显存，失败也不影响主流程。"""
    payload = {"model": CONFIG["model"], "keep_alive": 0}
    req = urllib.request.Request(
        CONFIG["ollama_url"].rstrip("/") + "/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=8) as resp:
            resp.read()
    except Exception:
        pass


def build_date_anchors(now: datetime) -> str:
    """给弱模型一张明确的日期对照表，避免“下周一”被算错一周。"""
    lines = []
    for offset in range(0, 3):
        day = now + timedelta(days=offset)
        tag = {0: "今天", 1: "明天", 2: "后天"}[offset]
        lines.append(f"{day:%Y-%m-%d} {WEEKDAYS[day.weekday()]}（{tag}）")
    monday_this_week = (now - timedelta(days=now.weekday())).date()
    next_monday = monday_this_week + timedelta(days=7)
    for i in range(7):
        day = next_monday + timedelta(days=i)
        lines.append(f"{day:%Y-%m-%d} {WEEKDAYS[i]}（下{WEEKDAYS[i]}）")
    day_after = next_monday + timedelta(days=7)
    lines.append(f"{day_after:%Y-%m-%d} {WEEKDAYS[0]}（下下周一）")
    return "；".join(lines)


def build_system_prompt(now: datetime) -> str:
    calendar_ref = build_date_anchors(now)
    return f"""你是日程解析器。现在是 {now:%Y-%m-%d %H:%M}（{WEEKDAYS[now.weekday()]}，时区 {CONFIG['timezone']}）。
把用户的话解析成 JSON，只输出 JSON，不解释。

日期对照（必须严格使用）：{calendar_ref}

用户意图分三类：新建日程 intent="create"；查询日程 intent="query"；与日程无关 intent="none"。

JSON 结构：
{{
  "intent": "create" | "query" | "none",
  "events": [
    {{
      "title": "简短标题",
      "start": "YYYY-MM-DD HH:MM",
      "end": "YYYY-MM-DD HH:MM" 或 null,
      "duration_minutes": 整数 或 null,
      "location": "地点" 或 null,
      "notes": "备注" 或 null,
      "all_day": true 或 false,
      "alarm_minutes": 整数 或 null
    }}
  ],
  "query_start": "YYYY-MM-DD HH:MM" 或 null,
  "query_end": "YYYY-MM-DD HH:MM" 或 null,
  "reply": "一句话中文摘要"
}}

规则：
- 所有日期必须换算成带年份的绝对日期，不能输出“明天”“下周三”这类相对词。
- “下周三”按上面的对照表取值；“周三”（没有“下”）指今天之后最近的一个周三（不含今天）。
- 没说具体时间：用户明说“全天/整天/一整天”时 all_day=true；否则默认 09:00。
- 没说时长：默认 {CONFIG['default_duration_minutes']} 分钟；会议等可按常识给 60-120 分钟。
- 中文时间：凌晨1点=01:00，早上/上午8点=08:00，中午12点=12:00，下午3点=15:00，晚上8点=20:00。
- 一句话里有多个安排时输出多个 event。
- alarm_minutes 只填用户明确说出的提前提醒分钟数，没提就是 null。
- 不要编造地点、备注。“跟张老师开会”标题可写“与张老师开会”。
- 查询类：给出 query_start 与 query_end（默认覆盖被问的那一天 00:00 到次日 00:00）。
"""


# --------------------------------------------------------------- validation

CN_WEEKDAY_INDEX = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
CN_NUMBERS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def cn_number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    if text in CN_NUMBERS:
        return CN_NUMBERS[text]
    if len(text) == 2 and text[0] == "十":
        return 10 + CN_NUMBERS.get(text[1], 0)
    if len(text) == 2 and text[1] == "十":
        return CN_NUMBERS.get(text[0], 0) * 10
    if len(text) == 3 and text[1] == "十":
        return CN_NUMBERS.get(text[0], 0) * 10 + CN_NUMBERS.get(text[2], 0)
    return None


def resolve_date_phrases(text: str, now: datetime) -> list[date]:
    """把中文相对日期独立解析成绝对日期，用于纠正小模型的算错。"""
    today = now.date()
    dates: set[date] = set()

    for match in re.finditer(r"(\d{4})年(\d{1,2})月(\d{1,2})[日号]?", text):
        try:
            dates.add(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            pass

    for match in re.finditer(r"(\d{1,2})月(\d{1,2})[日号]", text):
        try:
            candidate = date(today.year, int(match.group(1)), int(match.group(2)))
        except ValueError:
            continue
        if candidate < today:
            try:
                candidate = candidate.replace(year=today.year + 1)
            except ValueError:
                continue
        dates.add(candidate)

    if "大后天" in text:
        dates.add(today + timedelta(days=3))
    if "后天" in text:
        dates.add(today + timedelta(days=2))
    if re.search(r"明天|明日|明早|明晚", text):
        dates.add(today + timedelta(days=1))
    if re.search(r"今天|今日|今早|今晚", text):
        dates.add(today)

    for match in re.finditer(r"(下下|下|这|本)?(?:周|星期|礼拜)([一二三四五六日天])", text):
        prefix, weekday_text = match.group(1), match.group(2)
        target_index = CN_WEEKDAY_INDEX[weekday_text]
        monday = today - timedelta(days=today.weekday())
        if prefix == "下":
            monday += timedelta(days=7)
        elif prefix == "下下":
            monday += timedelta(days=14)
        elif prefix in ("这", "本"):
            pass
        else:
            delta = (target_index - today.weekday()) % 7
            dates.add(today + timedelta(days=delta))
            continue
        dates.add(monday + timedelta(days=target_index))

    return sorted(dates)


def resolve_alarm_hint(text: str) -> int | None:
    """从原文提取“提前半小时/提前 20 分钟/提前一小时”，返回分钟数。"""
    match = re.search(r"提前\s*(半|一|二|两|三|四|五|六|七|八|九|十|\d{1,3})\s*(个)?\s*(小时|钟头|分钟)", text)
    if not match:
        return None
    amount, unit = match.group(1), match.group(3)
    if amount == "半":
        return 30
    number = cn_number(amount)
    if number is None:
        return None
    return number * 60 if unit in ("小时", "钟头") else number


def apply_hints(events: list[dict], text: str, now: datetime) -> list[str]:
    """用确定性解析结果纠正模型：单一日期的场景整体平移日期；提醒时间也以原文为准。"""
    notes: list[str] = []
    hint_dates = resolve_date_phrases(text, now)
    if len(hint_dates) == 1:
        target = hint_dates[0]
        for event in events:
            current = event["start"].date()
            if current == target:
                continue
            shift_days = (target - current).days
            if abs(shift_days) <= 62:
                event["start"] += timedelta(days=shift_days)
                event["end"] += timedelta(days=shift_days)
                notes.append(f"日期按原文校正：{current} -> {target}（{event['title']}）")
    elif len(hint_dates) > 1:
        notes.append("原文包含多个日期，日期以模型拆分为准，请核对预览")

    alarm_hint = resolve_alarm_hint(text)
    if alarm_hint is not None:
        for event in events:
            event["alarm_minutes"] = max(0, min(alarm_hint, 7 * 24 * 60))
        notes.append(f"提醒时间按原文设为提前 {alarm_hint} 分钟")
    return notes


def parse_dt(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


def normalize(raw: dict, now: datetime) -> tuple[list[dict], list[str]]:
    """确定性校验模型输出，返回（可写入的事件，警告）。"""
    warnings: list[str] = []
    events: list[dict] = []
    for index, item in enumerate(raw.get("events") or [], start=1):
        label = f"第{index}条"
        title = str(item.get("title") or "").strip()
        if not title:
            warnings.append(f"{label}没有标题，已跳过")
            continue
        if len(title) > 120:
            title = title[:120]
        try:
            all_day = bool(item.get("all_day"))
            start = parse_dt(str(item["start"]))
        except (KeyError, TypeError, ValueError):
            warnings.append(f"{label}「{title}」开始时间格式不对，已跳过")
            continue

        if all_day:
            start = start.replace(hour=0, minute=0)
            end = start + timedelta(days=1)
        else:
            end = None
            if item.get("end"):
                try:
                    end = parse_dt(str(item["end"]))
                except (TypeError, ValueError):
                    warnings.append(f"{label}结束时间格式不对，按默认时长处理")
            if end is None:
                try:
                    minutes = int(item.get("duration_minutes") or CONFIG["default_duration_minutes"])
                except (TypeError, ValueError):
                    minutes = CONFIG["default_duration_minutes"]
                minutes = min(max(minutes, 5), 24 * 60)
                end = start + timedelta(minutes=minutes)

        if start < now - timedelta(minutes=5):
            warnings.append(f"{label}「{title}」开始时间已经过去（{start:%Y-%m-%d %H:%M}），已跳过；补记请直接在日历 App 里加")
            continue
        if start > now + timedelta(days=730):
            warnings.append(f"{label}「{title}」超过两年，已跳过")
            continue
        if end <= start:
            warnings.append(f"{label}「{title}」结束不晚于开始，已跳过")
            continue
        if end - start > timedelta(days=7) and not all_day:
            warnings.append(f"{label}「{title}」时长超过7天，已跳过")
            continue

        explicit_alarm = item.get("alarm_minutes") is not None
        try:
            alarm = int(item.get("alarm_minutes")) if explicit_alarm else CONFIG["default_alarm_minutes"]
        except (TypeError, ValueError):
            alarm = CONFIG["default_alarm_minutes"]
        if all_day and not explicit_alarm:
            # 全天事件用默认 1 小时会变成前一天 23:00 的提醒，没有意义；改为前一天 09:00。
            alarm = 15 * 60
        alarm = max(0, min(alarm, 7 * 24 * 60))

        events.append({
            "title": title,
            "start": start,
            "end": end,
            "all_day": all_day,
            "location": (str(item.get("location")).strip() if item.get("location") else ""),
            "notes": (str(item.get("notes")).strip() if item.get("notes") else ""),
            "alarm_minutes": alarm,
        })
    return events, warnings


# -------------------------------------------------------------------- actions

def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def describe(event: dict) -> str:
    if event["all_day"]:
        span = f"{event['start']:%Y-%m-%d} 全天"
    else:
        same_day = event["start"].date() == event["end"].date()
        span = (f"{event['start']:%Y-%m-%d %H:%M} - {event['end']:%H:%M}"
                if same_day else f"{fmt(event['start'])} - {fmt(event['end'])}")
    extra = []
    if event["location"]:
        extra.append(f"地点 {event['location']}")
    if event["alarm_minutes"] == 0:
        extra.append("不提醒")
    elif event["all_day"] and event["alarm_minutes"] == 15 * 60:
        extra.append("前一天 09:00 提醒")
    else:
        extra.append(f"提前 {event['alarm_minutes']} 分钟提醒")
    return f"{event['title']}\n       {span}；" + "；".join(extra)


def existing_events(start: datetime, end: datetime) -> list[dict]:
    try:
        items = calctl("list", "--start", fmt(start), "--end", fmt(end), "--calendar", CALENDAR)
    except RuntimeError:
        return []
    return items if isinstance(items, list) else []


def create_event(event: dict) -> dict:
    args = [
        "create",
        "--title", event["title"],
        "--start", fmt(event["start"]),
        "--end", fmt(event["end"]),
        "--calendar", CALENDAR,
        "--alarm", str(event["alarm_minutes"]),
    ]
    if event["all_day"]:
        args.append("--all-day")
    if event["location"]:
        args += ["--location", event["location"]]
    if event["notes"]:
        args += ["--notes", event["notes"]]
    created = calctl(*args, timeout=60)
    if not isinstance(created, dict) or not created.get("id"):
        raise RuntimeError(f"写入结果异常：{created}")
    return created


def log_history(entry: dict) -> None:
    path = BASE / CONFIG.get("history_file", "history.jsonl")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def handle_create(text: str, raw: dict, yes: bool, dry_run: bool, *, history_text: str | None = None) -> int:
    now = datetime.now(TZ)
    events, warnings = normalize(raw, now)
    for warning in warnings:
        print(f"注意：{warning}", file=sys.stderr)
    if not events:
        print("没有可写入的日程（模型的理解不可靠，以日期校验结果为准）。")
        return 2
    for note in apply_hints(events, text, now):
        print(f"校正：{note}", file=sys.stderr)
    if re.search(r"每(天|日|周|星期|礼拜|个?月)", text):
        print("注意：暂不支持重复日程，这次只会创建最近的一次。", file=sys.stderr)

    # 防重复：同一日历内，同标题且开始时间相同
    for event in events:
        window = existing_events(event["start"] - timedelta(hours=2), event["start"] + timedelta(hours=2))
        for other in window:
            try:
                other_start = datetime.strptime(other.get("start", ""), "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
            except ValueError:
                continue
            if other.get("title") == event["title"] and abs(other_start - event["start"]) < timedelta(minutes=1):
                print(f"已存在同名同时间的日程，跳过：{event['title']} {fmt(event['start'])}")
                event["_skip"] = True

    pending = [e for e in events if not e.get("_skip")]
    if not pending:
        return 0

    print(f"将写入 iCloud 日历「{CALENDAR}」（{CONFIG['timezone']}）：")
    for i, event in enumerate(pending, 1):
        print(f"  {i}. {describe(event)}")

    if dry_run:
        print("（dry-run，未写入）")
        return 0

    if not yes:
        if not sys.stdin.isatty():
            print("非交互模式必须加 --yes 才会写入。", file=sys.stderr)
            return 2
        answer = input("确认写入？[Y/n] ").strip().lower()
        if answer not in ("", "y", "yes", "是", "确认"):
            print("已取消。")
            return 0

    failures = 0
    for event in pending:
        try:
            created = create_event(event)
        except Exception as error:  # noqa: BLE001 - 逐条报错，不中断其余事件
            failures += 1
            print(f"写入失败：{event['title']} —— {error}", file=sys.stderr)
            continue
        log_history({
            "created_at": fmt(datetime.now(TZ)),
            "input": text if history_text is None else history_text,
            "event": {**{k: v for k, v in event.items() if k != "_skip"},
                      "start": fmt(event["start"]), "end": fmt(event["end"])},
            "calendar_id": created.get("id"),
        })
        print(f"已写入：{event['title']}（{created.get('id', '')}）")
    return 0 if failures == 0 else 1


def handle_query(raw: dict) -> int:
    now = datetime.now(TZ)
    try:
        start = parse_dt(raw["query_start"]) if raw.get("query_start") else now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = parse_dt(raw["query_end"]) if raw.get("query_end") else start + timedelta(days=1)
    except (TypeError, ValueError):
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    if end <= start or end - start > timedelta(days=62):
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    items = calctl("list", "--start", fmt(start), "--end", fmt(end))
    if not items:
        print(f"{start:%Y-%m-%d} 没有日程。")
        return 0
    print(f"{start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}：")
    for event in items:
        prefix = "全天" if event.get("allDay") else event.get("start", "")[11:16]
        span = "" if event.get("allDay") else f"-{event.get('end', '')[11:16]}"
        where = f" @{event['location']}" if event.get("location") else ""
        cal = event.get("calendar", "")
        print(f"  {prefix}{span}  {event.get('title', '')}{where}  [{cal}]")
    return 0


def handle_brief(day: datetime | None = None) -> int:
    now = datetime.now(TZ)
    day = day or now
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    items = calctl("list", "--start", fmt(start), "--end", fmt(end))
    header = f"{start:%m月%d日} {WEEKDAYS[start.weekday()]}"
    if not items:
        print(f"{header}：今天没有日程。")
        return 0
    print(f"{header}，共 {len(items)} 项：")
    for event in items:
        if event.get("allDay"):
            print(f"  全天  {event.get('title', '')}")
        else:
            print(f"  {event.get('start', '')[11:16]}-{event.get('end', '')[11:16]}  {event.get('title', '')}")
    return 0


# ----------------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description="本地日程秘书（Ollama + iCloud 日历）")
    parser.add_argument("text", nargs="*", help="中文日程描述，例如：明天下午三点和张老师开会")
    parser.add_argument("--yes", "-y", action="store_true", help="跳过确认直接写入")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写入")
    parser.add_argument("--brief", action="store_true", help="打印今天的日程摘要")
    parser.add_argument("--list", metavar="YYYY-MM-DD", help="列出某一天的日程")
    parser.add_argument("--voice", "-v", action="store_true", help="用麦克风说一句话（端上中文识别）")
    args = parser.parse_args()

    try:
        if args.list:
            return handle_brief(datetime.strptime(args.list, "%Y-%m-%d").replace(tzinfo=TZ))
        if args.brief:
            return handle_brief()

        text = " ".join(args.text).strip()
        if args.voice:
            print("请说话，停顿约 1.5 秒自动结束……")
            try:
                text = listen()
            except Exception as error:  # noqa: BLE001
                print(f"语音输入失败：{error}", file=sys.stderr)
                return 4
            print(f"听到：{text}")
        if not text:
            if sys.stdin.isatty():
                try:
                    text = input("日程> ").strip()
                except EOFError:
                    return 2
            else:
                text = sys.stdin.read().strip()
        if not text:
            parser.print_help()
            return 2

        raw = chat_json(text, datetime.now(TZ))
        intent = raw.get("intent", "none")
        if intent == "query":
            # 模型看不到真实日历，它的 reply 只是猜测；以 EventKit 查询结果为准。
            return handle_query(raw)
        if intent == "create":
            # 模型常提前宣称“已创建”，不要展示它的自我总结，只信预览。
            return handle_create(text, raw, args.yes, args.dry_run)
        print(f"模型理解：{raw.get('reply') or '这句话里没有需要写入日历的安排。'}")
        return 0
    except urllib.error.URLError as error:
        print(f"连不上 Ollama（{CONFIG['ollama_url']}）：{error}", file=sys.stderr)
        return 3
    except Exception as error:  # noqa: BLE001
        print(f"出错：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())