# -*- coding: utf-8 -*-
"""本地 mock 电脑服务（仅用于手机端 UI/交互自测，不属于交付的正式电脑端服务）。
监听 127.0.0.1:8765，模拟 CONTRACT.md 的 /state /apps /cmd /upload。
模式由同目录 mode.txt 控制：dash / notify / call / empty
"""
import base64
import io
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
UP_DIR = os.path.join(HERE, "uploads")
LOG = os.path.join(HERE, "mock_cmd.log")
ICON_DIR = os.path.join(HERE, "icons")
GREEN = (86, 255, 138, 255)
BG = (0, 0, 0, 0)


def _icon(kind, size=96):
    img = Image.new("RGBA", (size * 4, size * 4), BG)
    d = ImageDraw.Draw(img)
    u = size * 4 / 2.0
    c = size * 2
    w = 10
    cx, cy = c, c
    if kind == "settings":
        r = 1.9 * u / 4
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GREEN, width=w)
        r2 = 0.5 * u / 4
        d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], fill=GREEN)
        import math
        for k in range(8):
            a = k * math.pi / 4
            d.line([cx + math.cos(a) * 0.64 * u / 3.2, cy + math.sin(a) * 0.64 * u / 3.2,
                    cx + math.cos(a) * 0.9 * u / 3.2, cy + math.sin(a) * 0.9 * u / 3.2], fill=GREEN, width=w)
    elif kind == "camera":
        d.rectangle([cx - 1.8 * u / 3, cy - 0.85 * u / 3, cx + 1.8 * u / 3, cy + 1.45 * u / 3], outline=GREEN, width=w)
        d.line([cx - 0.75 * u / 3, cy - 1.25 * u / 3, cx - 0.5 * u / 3, cy - 1.7 * u / 3, cx + 0.5 * u / 3, cy - 1.7 * u / 3, cx + 0.75 * u / 3, cy - 1.25 * u / 3], fill=GREEN, width=w)
        r = 0.66 * u / 3
        d.ellipse([cx - r, cy + 0.3 * u / 3 - r, cx + r, cy + 0.3 * u / 3 + r], outline=GREEN, width=w)
    elif kind == "gallery":
        d.rectangle([cx - 1.8 * u / 3, cy - 1.45 * u / 3, cx + 1.8 * u / 3, cy + 1.45 * u / 3], outline=GREEN, width=w)
        d.ellipse([cx - 0.75 * u / 3, cy - 0.55 * u / 3, cx - 0.4 * u / 3, cy - 0.2 * u / 3], outline=GREEN, width=w)
        d.line([cx - 1.7 * u / 3, cy + 1.1 * u / 3, cx - 0.5 * u / 3, cy - 0.1 * u / 3, cx + 0.3 * u / 3, cy + 0.7 * u / 3, cx + 0.9 * u / 3, cy + 0.1 * u / 3, cx + 1.7 * u / 3, cy + 1.1 * u / 3], fill=GREEN, width=w)
    elif kind == "files":
        d.polygon([(cx - 1.8 * u / 3, cy - 1.1 * u / 3), (cx - 0.55 * u / 3, cy - 1.1 * u / 3), (cx - 0.2 * u / 3, cy - 1.55 * u / 3),
                   (cx + 1.8 * u / 3, cy - 1.55 * u / 3), (cx + 1.8 * u / 3, cy + 1.45 * u / 3), (cx - 1.8 * u / 3, cy + 1.45 * u / 3)], outline=GREEN, width=w)
    elif kind == "browser":
        r = 1.65 * u / 3
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GREEN, width=w)
        d.ellipse([cx - 0.76 * u / 3, cy - r, cx + 0.76 * u / 3, cy + r], outline=GREEN, width=w)
        d.line([cx - r, cy, cx + r, cy], fill=GREEN, width=w)
    elif kind == "calculator":
        d.rectangle([cx - 1.2 * u / 3, cy - 1.8 * u / 3, cx + 1.2 * u / 3, cy + 1.8 * u / 3], outline=GREEN, width=w)
        d.line([cx - 0.76 * u / 3, cy - 0.85 * u / 3, cx + 0.76 * u / 3, cy - 0.85 * u / 3], fill=GREEN, width=w)
        for yy in (0.05, 0.85):
            for xx in (-0.64, 0.0, 0.64):
                d.ellipse([cx + xx * u / 3 - 9, cy + yy * u / 3 - 9, cx + xx * u / 3 + 9, cy + yy * u / 3 + 9], fill=GREEN)
    elif kind == "clock":
        r = 1.65 * u / 3
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=GREEN, width=w)
        d.line([cx, cy, cx, cy - 1.1 * u / 3], fill=GREEN, width=w)
        d.line([cx, cy, cx + 0.76 * u / 3, cy + 0.35 * u / 3], fill=GREEN, width=w)
    elif kind == "reader":
        d.line([cx, cy - 1.25 * u / 3, cx, cy + 1.45 * u / 3], fill=GREEN, width=w)
        d.line([cx, cy - 1.2 * u / 3, cx - 1.65 * u / 3, cy - 1.55 * u / 3, cx - 1.65 * u / 3, cy + 1.05 * u / 3, cx, cy + 1.45 * u / 3], fill=GREEN, width=w)
        d.line([cx, cy - 1.2 * u / 3, cx + 1.65 * u / 3, cy - 1.55 * u / 3, cx + 1.65 * u / 3, cy + 1.05 * u / 3, cx, cy + 1.45 * u / 3], fill=GREEN, width=w)
    else:
        d.line([cx - 1.4 * u / 3, cy - 0.8 * u / 3, cx - 0.4 * u / 3, cy, cx - 1.4 * u / 3, cy + 0.8 * u / 3], fill=GREEN, width=w)
        d.line([cx + 0.1 * u / 3, cy + 1.0 * u / 3, cx + 1.4 * u / 3, cy + 1.0 * u / 3], fill=GREEN, width=w)
    img = img.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


KINDS = ["settings", "camera", "gallery", "files", "browser", "calculator", "clock", "reader"]
NAMES = ["设置", "相机", "相册", "文件", "浏览器", "计算器", "时钟", "阅读"]


def load_icons():
    os.makedirs(ICON_DIR, exist_ok=True)
    out = []
    for k in KINDS:
        p = os.path.join(ICON_DIR, k + ".png")
        if os.path.exists(p):
            with open(p, "rb") as f:
                out.append(base64.b64encode(f.read()).decode("ascii"))
        else:
            b = _icon(k)
            out.append(b)
    return out


ICONS = load_icons()
APPS_REV = 3


def apps_pages():
    page1 = [{"name": NAMES[i], "icon": ICONS[i]} for i in range(8)]
    page2 = [{"name": "终端", "icon": ICONS[0]}, None, None, None, {"name": "阅读", "icon": ICONS[7]}, None, None, None]
    return [page1, page2]


def make_state(mode):
    now = time.time()
    t = time.localtime(now)
    wd = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"][t.tm_wday]
    st = {
        "ts": int(now),
        "clock": {"time": time.strftime("%H:%M", t), "date": time.strftime("%Y-%m-%d", t), "weekday": wd},
        "weather": {"temp": 8, "text": "多云", "city": "西安市 雁塔区"},
        "system": {
            "net_up": 1200000, "net_down": 3400000,
            "cpu": {"pct": 37, "temp": 52, "freq_ghz": 3.2},
            "gpu": {"pct": 61, "temp": 67, "vram_used_gb": 5.2, "vram_total_gb": 6.0},
            "ram": {"pct": 58, "used_gb": 9.2, "total_gb": 16.0}
        },
        "fps": {"value": 144, "low1": 121, "avg": 140, "app": "鸣潮", "gpu_pct": 61},
        "media": {
            "title": "夜に駆ける", "artist": "YOASOBI", "pos": 222, "dur": 261,
            "playing": True, "liked": False, "liked_known": True, "source": "cloudmusic",
            "lyric": "走り出す夜を越えて 君へ"
        },
        "msg": {
            "unread": 3,
            "items": [
                {"id": "m1", "source": "DSH", "time": "12:45", "text": "DSH 正在等待你的回应/确认", "read": False, "ts": int(now) - 60},
                {"id": "m2", "source": "STEAM", "time": "12:40", "text": "张三：今晚来不来一起打？", "read": False, "ts": int(now) - 300},
                {"id": "m3", "source": "DSH", "time": "11:58", "text": "任务完成：图片标注插件交接文档已生成", "read": False, "ts": int(now) - 3000},
                {"id": "m4", "source": "STEAM", "time": "11:30", "text": "李四：文件发你了", "read": True, "ts": int(now) - 4000},
                {"id": "m5", "source": "STEAM", "time": "10:12", "text": "王五：刚看到，马上来", "read": True, "ts": int(now) - 5000},
                {"id": "m6", "source": "DSH", "time": "09:30", "text": "对话请求已完成 · 点击查看", "read": False, "ts": int(now) - 8000},
            ]
        },
        "popup": None,
        "call": None,
        "ctrl": {"volume": 62, "muted": False, "brightness": 80},
        "apps_rev": APPS_REV,
    }
    if mode == "notify":
        st["popup"] = {"id": "p-test-dsh", "kind": "notify", "source": "DSH", "tag": "DSH",
                       "title": "", "text": "对话请求已完成 · 点击查看",
                       "created_ms": int(now * 1000), "expires_ms": int((now + 20) * 1000), "bar_pct": 100}
    elif mode == "steam":
        st["popup"] = {"id": "p-test-steam", "kind": "notify", "source": "STEAM", "tag": "STEAM",
                       "title": "", "text": "张三：今晚来不来一起打？",
                       "created_ms": int(now * 1000), "expires_ms": int((now + 20) * 1000), "bar_pct": 100}
    elif mode == "call":
        st["call"] = {"id": "c-1", "source": "WECHAT", "kind": "voice", "tag": "WECHAT · 语音通话",
                      "name": "张三", "sub": "邀请你语音通话…", "state": "ringing"}
    elif mode == "qqcall":
        st["call"] = {"id": "c-2", "source": "QQ", "kind": "video", "tag": "QQ · 视频通话",
                      "name": "李四", "sub": "邀请你视频通话…", "state": "ringing"}
    elif mode == "empty":
        st["weather"] = None
        st["system"] = None
        st["fps"] = None
        st["media"] = None
        st["msg"] = {"unread": 0, "items": []}
        st["apps_rev"] = 0
    return st


def read_mode():
    try:
        with open(os.path.join(HERE, "mode.txt"), "r", encoding="utf-8") as f:
            return f.read().strip() or "dash"
    except Exception:
        return "dash"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj, ctype="application/json; charset=utf-8"):
        if isinstance(obj, (dict, list)):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        else:
            body = obj
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/state":
            self._send(200, make_state(read_mode()))
        elif path == "/apps":
            if read_mode() == "empty":
                self._send(200, {"rev": 0, "pages": [[]]})
            else:
                self._send(200, {"rev": APPS_REV, "pages": apps_pages()})
        else:
            self._send(404, {"ok": False, "msg": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(n) if n else b""
        path = self.path.split("?")[0]
        if path == "/cmd":
            try:
                obj = json.loads(body.decode("utf-8"))
            except Exception:
                self._send(400, {"ok": False, "msg": "bad json"})
                return
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + json.dumps(obj, ensure_ascii=False) + "\n")
            self._send(200, {"ok": True})
        elif path == "/upload":
            os.makedirs(UP_DIR, exist_ok=True)
            fn = self.headers.get("X-Filename") or ("snap_%d.jpg" % int(time.time()))
            fn = os.path.basename(fn)
            out = os.path.join(UP_DIR, fn)
            with open(out, "wb") as f:
                f.write(body)
            self._send(200, {"ok": True, "path": out})
        else:
            self._send(404, {"ok": False, "msg": "not found"})


if __name__ == "__main__":
    # 默认用 18765，避免和正式电脑端 daemon 的 8765 抢端口；
    # 自测时给手机做 adb reverse tcp:8765 tcp:18765 即可（App 固定连手机侧 127.0.0.1:8765）。
    PORT = int(os.environ.get("MOCK_PORT", "18765"))
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print("mock server on 127.0.0.1:%d, mode = %s" % (PORT, read_mode()))
    srv.serve_forever()
