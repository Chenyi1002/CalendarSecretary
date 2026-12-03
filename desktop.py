"""Local browser workspace for CalendarSecretary."""
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import secretary as s

TOKEN = secrets.token_urlsafe(32)
WRITE_LOCK = threading.Lock()
VOICE_LOCK = threading.Lock()
VOICE = {"active": False, "stop": None, "out": None, "dir": None}

SESSION_LOCK = threading.Lock()
SESSIONS = {}          # tab id -> last heartbeat (monotonic seconds)
SESSION_TTL = 10 * 60  # 浏览器崩溃、没发出关闭信标时的兜底清理时间
STOP_GRACE = 5         # 最后一个页面关闭后，留一点时间给刷新/误关
STOP = {"timer": None, "server": None, "ever": False, "closing": False}


def cancel_stop_locked():
    if STOP["timer"]:
        STOP["timer"].cancel()
        STOP["timer"] = None


def session_open(sid):
    with SESSION_LOCK:
        if STOP["closing"]:
            return False
        SESSIONS[sid] = time.monotonic()
        STOP["ever"] = True
        cancel_stop_locked()
    return True


def session_touch(sid):
    with SESSION_LOCK:
        if STOP["closing"]:
            return False
        SESSIONS[sid] = time.monotonic()
        STOP["ever"] = True
        cancel_stop_locked()
    return True


def session_close(sid):
    with SESSION_LOCK:
        SESSIONS.pop(sid, None)
        empty = not SESSIONS
    if empty:
        schedule_stop()


def schedule_stop(delay=STOP_GRACE):
    with SESSION_LOCK:
        if SESSIONS or STOP["closing"] or STOP["timer"]:
            return
        timer = threading.Timer(delay, shutdown_workspace)
        timer.daemon = True
        STOP["timer"] = timer
        timer.start()


def shutdown_workspace():
    with SESSION_LOCK:
        STOP["timer"] = None
        if SESSIONS or STOP["closing"]:
            return
        STOP["closing"] = True
    # 先把 4GB 模型从统一内存/显存里卸掉，再退出服务。
    s.unload_model()
    server = STOP["server"]
    if server:
        server.shutdown()


def session_watchdog():
    """页面崩溃后没有 pagehide 信标时，靠心跳超时兜底退出。"""
    while True:
        time.sleep(30)
        now = time.monotonic()
        with SESSION_LOCK:
            stale = [sid for sid, seen in SESSIONS.items() if now - seen > SESSION_TTL]
            for sid in stale:
                SESSIONS.pop(sid, None)
            should_stop = bool(stale) and STOP["ever"] and not SESSIONS and not STOP["closing"]
        if should_stop:
            schedule_stop(0)


class Workspace(BaseHTTPRequestHandler):
    def reply(self, status, data, kind="application/json"):
        if kind == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        if "/session/ping" in self.requestline:
            return
        super().log_message(fmt, *args)

    def do_GET(self):
        if self.headers.get("Host") != self.server.address:
            return self.reply(403, {})
        if self.path == "/":
            page = (s.BASE / "ui/index.html").read_text().replace("__TOKEN__", TOKEN)
            return self.reply(200, page.encode(), "text/html")
        if self.path in ("/app.js", "/style.css"):
            kind = "text/javascript" if self.path.endswith(".js") else "text/css"
            return self.reply(200, (s.BASE / "ui" / self.path[1:]).read_bytes(), kind)
        self.reply(404, {})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        is_close = path == "/session/close"
        if self.headers.get("Host") != self.server.address:
            return self.reply(403, {})
        # pagehide 的 sendBeacon 不能带自定义头，所以关闭请求用 body 里的 token。
        if not is_close and self.headers.get("X-Workspace") != TOKEN:
            return self.reply(403, {})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 65536:
                raise ValueError("请求大小无效")
            body = json.loads(self.rfile.read(size))
            if is_close:
                if not secrets.compare_digest(str(body.get("token", "")), TOKEN):
                    return self.reply(403, {})
                sid = str(body.get("id", "")).strip()[:80]
                if sid:
                    session_close(sid)
                return self.reply(200, {})
            now = datetime.now(s.TZ)
            if path == "/session/open":
                sid = str(body.get("id", "")).strip()[:80]
                if not sid:
                    raise ValueError("缺少会话 ID")
                if not session_open(sid):
                    raise RuntimeError("服务正在退出，请重新双击桌面图标")
                result = {"ok": True}
            elif path == "/session/ping":
                sid = str(body.get("id", "")).strip()[:80]
                if not sid:
                    raise ValueError("缺少会话 ID")
                if not session_touch(sid):
                    raise RuntimeError("服务正在退出")
                result = {"ok": True}
            elif path == "/day":
                start = s.parse_dt(body["day"] + " 00:00")
                result = s.calctl("list", "--start", s.fmt(start), "--end", s.fmt(start + timedelta(days=1)))
            elif path == "/range":
                start = s.parse_dt(body["start"] + " 00:00")
                end = s.parse_dt(body["end"] + " 00:00")
                if end < start or end - start > timedelta(days=63):
                    raise ValueError("日期范围无效")
                result = s.calctl("list", "--start", s.fmt(start), "--end", s.fmt(end + timedelta(days=1)))
            elif path == "/delete":
                event_id = str(body.get("id", "")).strip()
                if not event_id:
                    raise ValueError("缺少事件 ID")
                with WRITE_LOCK:
                    result = s.calctl("delete", "--id", event_id)
            elif path == "/voice/start":
                with VOICE_LOCK:
                    if VOICE["active"]:
                        raise ValueError("上一段录音还没有结束")
                    folder = tempfile.mkdtemp(prefix="secretary-voice-")
                    stop_path = os.path.join(folder, "stop")
                    out_path = os.path.join(folder, "out.json")
                    opened = subprocess.run(
                        ["open", "-n", s.CONFIG["listen_app"], "--args",
                         "--out", out_path, "--stop-file", stop_path, "--max", "30"],
                        capture_output=True, text=True,
                    )
                    if opened.returncode != 0:
                        shutil.rmtree(folder, ignore_errors=True)
                        raise RuntimeError("无法启动语音识别（Listen.app）")
                    VOICE.update(active=True, stop=stop_path, out=out_path, dir=folder)
                result = {"started": True}
            elif path == "/voice/stop":
                with VOICE_LOCK:
                    if not VOICE["active"]:
                        raise ValueError("还没有开始录音")
                    stop_path, out_path, folder = VOICE["stop"], VOICE["out"], VOICE["dir"]
                    data = None
                    try:
                        Path(stop_path).touch()
                        deadline = time.time() + 25
                        while time.time() < deadline:
                            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                                time.sleep(0.1)
                                data = json.loads(Path(out_path).read_text(encoding="utf-8"))
                                break
                            time.sleep(0.1)
                    finally:
                        VOICE.update(active=False, stop=None, out=None, dir=None)
                        shutil.rmtree(folder, ignore_errors=True)
                    if data is None:
                        raise TimeoutError("语音识别超时，请再说一次")
                    if "error" in data:
                        message = str(data["error"])
                        if message.startswith("NO_SPEECH"):
                            message = "没有听清，按住空格再说一次"
                        raise ValueError(message)
                result = {"text": str(data.get("text", "")).strip()}
            elif path == "/preview":
                phrase = body["text"].strip()
                if not phrase:
                    raise ValueError("请先输入日程")
                raw = s.chat_json(phrase, now)
                events, notes = s.normalize(raw, now)
                notes += s.apply_hints(events, phrase, now)
                if s.re.search(r"每(天|日|周|星期|礼拜|个?月)", phrase):
                    notes.append("重复日程仅创建最近一次")
                result = {"events": [dict(e, start=s.fmt(e["start"]), end=s.fmt(e["end"])) for e in events],
                          "notes": notes, "preview": [s.describe(e) for e in events]}
            elif path == "/save":
                with WRITE_LOCK:
                    proc = subprocess.run([sys.executable, __file__, "--commit"], input=json.dumps(body),
                                          capture_output=True, text=True)
                if proc.returncode:
                    raise ValueError(proc.stdout + proc.stderr)
                lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
                result = lines[-1] if lines else "已提交"
            else:
                return self.reply(404, {})
            self.reply(200, result)
        except Exception as error:
            self.reply(400, {"error": str(error)})


if __name__ == "__main__":
    if "--commit" in sys.argv:
        payload = json.load(sys.stdin)
        # The reviewed events already contain the date and alarm corrections.
        sys.exit(s.handle_create("", payload, True, False, history_text=payload.get("source", "")))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Workspace)
    STOP["server"] = server
    server.address = f"127.0.0.1:{server.server_port}"
    print(f"http://{server.address}", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://{server.address}")
    threading.Thread(target=session_watchdog, daemon=True).start()
    try:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    except (ValueError, OSError):
        pass
    try:
        server.serve_forever()
    finally:
        s.unload_model()
        server.server_close()
