# CalendarSecretary

> Say "meet Professor Zhang tomorrow at 3 pm" to your Mac — a local LLM parses it, the event lands in your iCloud calendar, and your iPhone syncs it and reminds you on time. Your schedule never leaves your Apple devices.

English | [简体中文](README.md)

## Features

- 🗣 **Schedule in one sentence** — Chinese text or voice. Speech is recognized on-device by Apple Speech; audio is never uploaded.
- 🧠 **Local LLM parsing** — qwen3.5:4b by default (Ollama, GPU-accelerated on Apple Silicon, ~4 GB). Works fully offline; the model unloads automatically after 2 minutes idle, so it doesn't sit in memory.
- ☁️ **Write on Mac, sync via iCloud** — events are created through EventKit into an iCloud calendar and show up automatically on iPhone / iPad / other Macs. No third-party cloud service.
- ⏰ **On-device reminders on your phone** — each event carries its own alarm, so it fires even when the phone is locked or offline and the Mac is asleep. Nothing needs to stay running.
- 🌅 **Morning briefing (optional)** — an iOS Shortcuts automation pushes (or speaks) today's schedule when you wake up. Runs entirely on the phone, no Mac required.
- 🧷 **Deterministic guardrails** — the 4B model only extracts meaning; date correction, past-time rejection, duration limits, duplicate detection and write-back verification are all enforced in deterministic code. Preview-and-confirm by default.
- 🖥 **Local web workspace** — month view, hold Space to talk, preview then commit. Close the page and the server exits ~5 s later, unloading the model.
- 🔒 **Privacy first** — no cloud API, no telemetry. The web server listens on `127.0.0.1` only and requires a one-time token.

## How it works

```
Voice / text
   │  Apple Speech (on-device recognition, audio never leaves the device)
   ▼
qwen3.5:4b (Ollama, ~4 GB local, GPU-accelerated)
   │  extracts title / time / location / duration only
   ▼
secretary.py deterministic validation (date correction, duration limits,
past-time rejection, duplicate detection, preview & confirm)
   │
   ▼
Calctl.app (EventKit) → iCloud calendar "日程秘书" → visible on iPhone + local alarms
```

## Requirements

- macOS 14+ (Apple Silicon recommended)
- Python 3.10+ (zero third-party dependencies, standard library only)
- [Ollama](https://ollama.com): `ollama pull qwen3.5:4b` (~4 GB; any Ollama model works via `config.json`)
- Xcode Command Line Tools (to build the two small Swift tools)

## Quick start

```bash
git clone https://github.com/<your-username>/CalendarSecretary.git ~/CalendarSecretary
cd ~/CalendarSecretary
ollama pull qwen3.5:4b

# Build Calctl (calendar access) and Listen (speech recognition)
./scripts/build_calctl.sh
./scripts/build_listen.sh

# Text input: preview first, then commit
python3 secretary.py --dry-run "明天下午三点和张老师开会，地点 A301"
python3 secretary.py "明天下午三点和张老师开会，地点 A301"

# Voice input (stops ~1.5 s after you stop speaking)
./scripts/talk.sh

# Query
python3 secretary.py --brief            # today
python3 secretary.py --list 2026-12-05  # a specific day
```

On first run macOS asks for three permissions — click Allow:

| Permission | Owner | Purpose |
| --- | --- | --- |
| Calendars (full access) | Calctl | Read and write iCloud calendars |
| Microphone | Listen | Recording |
| Speech Recognition | Listen | On-device Chinese recognition |

If you missed a prompt: System Settings → Privacy & Security → Calendars / Microphone / Speech Recognition.

The default flow is parse → preview → press Enter to confirm → write. Non-interactive calls require `--yes`; use `--dry-run` to preview only.

Note: parsing is tuned for Chinese input (date phrases, time expressions, prompt design). Other languages may work but are untested.

## Web workspace

Double-click `scripts/日程秘书.command`, or run `python3 desktop.py`. A browser opens the month view:

- Click a date to inspect it; describe an event in Chinese, hit Preview, review, then commit;
- Hold **Space** on any screen to talk;
- When all tabs are closed, the server exits after ~5 s and makes Ollama unload the model (~4 GB freed);
- The server binds to a random local port on every start — launch it via the `.command` / desktop icon rather than bookmarking a URL.

## iPhone side: sync and reminders

**Event sync**: events live in the iCloud calendar, so iPhone shows them automatically. The default alarm is 60 minutes before start (all-day events: 09:00 the day before). Alarms travel with the event and fire locally — locked, offline, Mac off, all fine.

**Morning briefing** (optional, runs entirely on iPhone):

1. In Shortcuts, create "Morning Schedule": Find Calendar Events (calendar "日程秘书", start date is today, all-day is off, sorted by start) → Repeat: format start time as `HH:mm`, append `[HH:mm] · [title]` to a variable → Show Notification ("Today: N events").
2. Create an Automation: Wake Up / alarm stopped / fixed time, running the shortcut above.
3. Disable "Ask Before Running" and enable "Run When Locked" in the automation's privacy settings. Test the shortcut manually first.

To include all-day events (birthdays etc.), duplicate the Find/Repeat pair with "All-Day is on".

## Configuration (`config.json`)

| Key | Default | Description |
| --- | --- | --- |
| `model` | `qwen3.5:4b` | Ollama model name; any pulled model works |
| `ollama_url` | `http://127.0.0.1:11434` | Ollama endpoint |
| `ollama_keep_alive` | `2m` | How long the model stays loaded after the last request |
| `timezone` | `Asia/Shanghai` | Timezone used for relative dates ("tomorrow", "next Monday") |
| `calendar` | `日程秘书` | Target iCloud calendar (create it in Calendar.app first) |
| `default_duration_minutes` | `60` | Duration when none is mentioned |
| `default_alarm_minutes` | `60` | Default reminder lead time; `0` = no alarm |
| `calctl_app` / `listen_app` | `~/Library/...` | Install locations of the Swift tools (created by build scripts) |
| `history_file` | `history.jsonl` | Write log filename (gitignored) |

## Why the model doesn't touch the calendar directly

A 4B model is unreliable at date arithmetic: in testing it mapped "next Monday" two weeks out and "Wednesday" to Monday. So the model only extracts meaning; `secretary.py` independently parses date phrases from the raw text with regex (today/tomorrow/day-after, weekday phrases, month/day, etc.) and corrects the model's output when there is a single date. Explicit alarm phrases ("remind me half an hour early") override the model too. Sentences with multiple dates are flagged for manual review in the preview.

Other guardrails:

- Past start times, dates beyond 2 years, end ≤ start, non-all-day events longer than 7 days → rejected;
- Same title + same start time in the same calendar → skipped (no duplicates from saying something twice);
- Every write is verified by reading it back and logged to `history.jsonl`;
- Recurring events ("every Wednesday") are not supported yet — only the nearest occurrence is created, with a warning.

## Project structure

```
CalendarSecretary/
├── secretary.py            # Core: LLM call, deterministic validation, preview, write
├── desktop.py              # Local web workspace (binds 127.0.0.1 only)
├── config.json             # Model, timezone, target calendar, defaults
├── ui/                     # Workspace frontend: month view, input, voice, preview
│   ├── index.html
│   ├── app.js
│   └── style.css
├── native/
│   ├── calctl.swift        # EventKit CLI: list / query / create / delete
│   └── listen.swift        # Apple Speech on-device Chinese recognition
├── scripts/
│   ├── build_calctl.sh     # Builds Calctl.app (ad-hoc signed)
│   ├── build_listen.sh     # Builds Listen.app (ad-hoc signed)
│   ├── talk.sh             # Voice entry point
│   └── 日程秘书.command     # Double-click launcher for the web workspace
├── history.jsonl           # Write log (auto-generated, gitignored)
└── README.md / README.en.md
```

## Known limitations

- First call loads ~4 GB of model weights (5–8 s); subsequent calls take 1–2 s while loaded.
- The 4B model sometimes writes titles too generically ("review" instead of "project review") — cancel at the preview if so.
- Complex Chinese date expressions ("the third Friday next month") aren't covered by deterministic parsing; the model guesses, so always check the preview.
- iCloud sync to iPhone usually takes seconds to a minute; alarms still fire on the phone based on the local event time even while offline.

## Troubleshooting

```bash
ollama list        # should show qwen3.5:4b
ollama serve       # start the daemon manually if not running (or brew services start ollama)
```

Rebuilding the Swift tools changes their ad-hoc signature. If writes later fail with `CALENDAR_PERMISSION_DENIED`, re-run Calctl's
authorization (`open -n ~/Library/Application\ Support/CalendarSecretary/Calctl.app --args calendars`) and click Allow.
