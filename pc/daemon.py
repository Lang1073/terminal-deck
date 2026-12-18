# -*- coding: utf-8 -*-
"""终端面板 · 电脑端后台 HTTP 服务（127.0.0.1:8765）。

GET  /state   -> 手机每秒轮询的状态快照（只读各模块内存缓存，不阻塞）
GET  /apps    -> 快捷页配置（rev + pages，每页 8 槽，icon 为 base64 PNG）
POST /cmd     -> 控制命令分发
POST /upload  -> 手机照片上传（raw JPEG）保存到 inbox/snap_*.jpg，并触发照片桥接
POST /event   -> DSH 插件 / 通知模块事件接入

运行：python daemon.py（无窗口可用 pythonw / run_daemon.ps1）
"""
import argparse
import json
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import actions  # noqa: E402
import adbwatch  # noqa: E402
import apps as apps_mod  # noqa: E402
import media as media_mod  # noqa: E402
import metrics as metrics_mod  # noqa: E402
import phone_shots as phone_shots_mod  # noqa: E402
import spectrum as spectrum_mod  # noqa: E402
import timers as timers_mod  # noqa: E402
import weather as weather_mod  # noqa: E402
import winutil  # noqa: E402

try:
    import notifications as notifications_mod  # type: ignore
except Exception:  # pragma: no cover - optional module
    notifications_mod = None

log = logging.getLogger("daemon")

def _default_inbox():
    """Prefer <package>/inbox (portable package); fall back to legacy ../../inbox (dev tree)."""
    cands = [
        os.path.normpath(os.path.join(ROOT, "..", "inbox")),
        os.path.normpath(os.path.join(ROOT, "..", "..", "inbox")),
    ]
    for c in cands:
        if os.path.isdir(c):
            return c
    return cands[0]


INBOX_DEFAULT = _default_inbox()
LOGS_DIR = os.path.join(ROOT, "logs")
RUNTIME_DIR = os.path.join(ROOT, "runtime")
MAX_BODY = 64 * 1024 * 1024
NOTIFY_CMDS = ("popup_click", "msg_click", "call_click", "call_answer", "call_hangup")
WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]


# ====================================================================== helpers
def load_config(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def load_settings():
    """Optional pc/settings.json for paths not managed by the config app (config.json is rewritten by configapp)."""
    try:
        with open(os.path.join(ROOT, "settings.json"), "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def setup_logging(level=logging.INFO):
    os.makedirs(LOGS_DIR, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        fh = logging.handlers.RotatingFileHandler(
            os.path.join(LOGS_DIR, "daemon.log"), maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:
        pass
    if sys.stderr is not None:
        try:
            sh = logging.StreamHandler(sys.stderr)
            sh.setFormatter(fmt)
            root.addHandler(sh)
        except Exception:
            pass


# ====================================================================== message store
class MessageStore:
    """24h message list; items come from popups that expired without being handled."""

    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}   # id -> public dict
        self._meta = {}    # id -> {"source":..., "sessionId":...}

    def add_from_popup(self, popup, session_id=""):
        if not isinstance(popup, dict):
            return
        pid = str(popup.get("id") or "")
        if not pid:
            return
        source = str(popup.get("source") or "DSH")
        now = int(time.time())
        with self._lock:
            if pid in self._items:
                # already listed; refresh text
                self._items[pid]["text"] = str(popup.get("text") or self._items[pid]["text"])
                return
            self._items[pid] = {
                "id": pid,
                "source": source,
                "time": datetime.fromtimestamp(now).strftime("%H:%M"),
                "text": str(popup.get("text") or ""),
                "read": False,
                "ts": now,
            }
            self._meta[pid] = {"source": source, "sessionId": str(session_id or "")}

    def remove(self, mid):
        mid = str(mid or "")
        with self._lock:
            self._items.pop(mid, None)
            self._meta.pop(mid, None)

    def remove_by_session(self, session_id):
        if not session_id:
            return 0
        n = 0
        with self._lock:
            dead = [k for k, v in self._meta.items() if v.get("sessionId") == session_id]
            for k in dead:
                self._items.pop(k, None)
                self._meta.pop(k, None)
                n += 1
        return n

    def source_of(self, mid):
        with self._lock:
            m = self._meta.get(str(mid or ""))
            return m.get("source") if m else ""

    def mark_read(self, mid):
        with self._lock:
            it = self._items.get(str(mid or ""))
            if it:
                it["read"] = True

    def mark_all_read(self):
        with self._lock:
            for it in self._items.values():
                it["read"] = True

    def snapshot(self):
        now = time.time()
        with self._lock:
            dead = [k for k, v in self._items.items() if now - v.get("ts", now) > 86400]
            for k in dead:
                self._items.pop(k, None)
                self._meta.pop(k, None)
            items = [dict(v) for v in self._items.values()]
        items.sort(key=lambda x: x.get("ts", 0), reverse=True)
        unread = sum(1 for x in items if not x.get("read"))
        return {"unread": unread, "items": items}


# ====================================================================== fallback notifier
class MiniNotifier:
    """Very small fallback if notifications.py is unavailable (DSH popups/msg only)."""

    OWNED = NOTIFY_CMDS

    def __init__(self, event_cb, ttl_ms=20000, dry_run=False):
        self._cb = event_cb
        self._ttl = int(ttl_ms)
        self._lock = threading.RLock()
        self._popups = []
        self._seq = 0
        self._sessions = {}
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        def loop():
            while not self._stop.wait(0.25):
                try:
                    self.tick()
                except Exception:
                    pass
        self._thread = threading.Thread(target=loop, daemon=True, name="mini-notifier")
        self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _emit(self, events):
        for ev in events:
            try:
                if self._cb:
                    self._cb(ev)
            except Exception:
                pass

    def _copy(self, p, now):
        d = dict(p)
        ttl = max(1, d["expires_ms"] - d["created_ms"])
        rem = max(0, min(ttl, d["expires_ms"] - now))
        d["bar_pct"] = int(round(rem * 100.0 / ttl))
        return d

    def _expire(self):
        now = int(time.time() * 1000)
        events = []
        with self._lock:
            while self._popups and self._popups[0]["expires_ms"] <= now:
                p = self._popups.pop(0)
                events.append({"type": "popup_expired", "popup": self._copy(p, now)})
        self._emit(events)

    def tick(self, now_ms=None):
        self._expire()

    def ingest_dsh(self, ev):
        if not isinstance(ev, dict):
            return None
        kind = str(ev.get("event") or "").lower()
        if kind not in ("waiting", "completed"):
            return None
        sid = str(ev.get("sessionId") or "")
        text = str(ev.get("text") or "").strip() or (
            "DSH 正在等待你的回应/确认" if kind == "waiting" else "对话请求已完成 · 点击查看")
        now = int(time.time() * 1000)
        events = []
        with self._lock:
            existing = None
            for p in self._popups:
                if p.get("_sid") == sid:
                    existing = p
                    break
            if existing is not None:
                existing["text"] = text
                existing["created_ms"] = now
                existing["expires_ms"] = now + self._ttl
                res = self._copy(existing, now)
                events.append({"type": "popup_updated", "popup": dict(res)})
            else:
                self._seq += 1
                pid = "p%d" % self._seq
                p = {"id": pid, "kind": "notify", "source": "DSH", "tag": "DSH", "title": "",
                     "text": text, "created_ms": now, "expires_ms": now + self._ttl, "_sid": sid}
                self._popups.append(p)
                res = self._copy(p, now)
                events.append({"type": "popup_new", "popup": dict(res)})
        self._emit(events)
        return dict(res)

    def resolve_dsh(self, session_id):
        session_id = str(session_id or "")
        events = []
        removed = False
        with self._lock:
            keep = []
            for p in self._popups:
                if p.get("_sid") == session_id:
                    removed = True
                    events.append({"type": "popup_resolved", "popup": self._copy(p, int(time.time() * 1000)),
                                   "reason": "dsh_resolved"})
                else:
                    keep.append(p)
            self._popups = keep
        self._emit(events)
        return removed

    def state_popup(self):
        self._expire()
        with self._lock:
            if not self._popups:
                return None
            p = self._popups[0]
            d = self._copy(p, int(time.time() * 1000))
        d.pop("_sid", None)
        return d

    popup_for_state = state_popup

    def state_call(self):
        return None

    call_for_state = state_call

    def handle_cmd(self, cmd):
        if not isinstance(cmd, dict):
            return {"ok": False, "handled": False}
        t = str(cmd.get("type") or "")
        cid = str(cmd.get("id") or "")
        events = []
        if t == "popup_click":
            with self._lock:
                hit = None
                for p in self._popups:
                    if p["id"] == cid:
                        hit = p
                        break
                if hit is None:
                    return {"ok": False, "handled": True, "msg": "弹窗不存在或已关闭"}
                self._popups.remove(hit)
                events.append({"type": "popup_clicked", "popup": self._copy(hit, int(time.time() * 1000)),
                               "reason": "clicked"})
                events.append({"type": "dsh_click", "sessionId": hit.get("_sid", ""), "id": cid})
            self._emit(events)
            return {"ok": True, "handled": True}
        if t == "msg_click":
            src = str(cmd.get("source") or "").upper()
            if src == "DSH":
                self._emit([{"type": "dsh_click", "sessionId": str(cmd.get("sessionId") or ""), "id": cid}])
                return {"ok": True, "handled": True}
            return {"ok": False, "handled": False}
        return {"ok": False, "handled": False}


# ====================================================================== daemon
class DeckDaemon:
    def __init__(self, args):
        self.args = args
        self.dry_run = bool(args.dry_run)
        self.config_path = args.config or os.path.join(ROOT, "config.json")
        self.cfg = load_config(self.config_path)
        self.settings = load_settings()
        self.host = args.host or self.cfg.get("host") or "127.0.0.1"
        self.port = int(args.port or self.cfg.get("port") or 8765)
        self.inbox_dir = args.inbox_dir or self.settings.get("inbox_dir") or self.cfg.get("inbox_dir") or INBOX_DEFAULT
        self.popup_ttl_ms = int(os.environ.get("TERMINAL_DECK_POPUP_TTL_MS") or 20000)
        self.msgs = MessageStore()
        self.popup_sessions = {}
        self._ps_lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._stop = threading.Event()
        self._photo_hook_warned = False

        os.makedirs(RUNTIME_DIR, exist_ok=True)
        os.makedirs(self.inbox_dir, exist_ok=True)

        self.actions = actions.Actions(dry_run=self.dry_run)
        self.actions.start_refresh()
        self.metrics = metrics_mod.MetricsCollector()
        self.weather = weather_mod.WeatherService()
        self.media = media_mod.MediaService()
        self.timers = timers_mod.TimersService(dry_run=self.dry_run)
        self.spectrum = spectrum_mod.SpectrumService(dry_run=self.dry_run,
                                                      playing_fn=self._media_playing)
        self.phone_shots = None
        if not self.dry_run:
            try:
                self.phone_shots = phone_shots_mod.PhoneShotWatcher(
                    adb=self.cfg.get("adb_path"),
                    inbox_dir=self.inbox_dir,
                    server_port=self.cfg.get("adb_server_port"),
                )
            except Exception as e:
                log.warning("phone shot watcher init failed: %s", e)
        self.apps = apps_mod.AppsService(self.config_path)
        self.apps.set_dry_run(self.dry_run)
        # auto-maintain adb reverse tunnel (skip in dry-run/selftest)
        self.adbwatch = None
        if not self.dry_run:
            try:
                self.adbwatch = adbwatch.AdbReverseWatcher(
                    port=self.port,
                    adb=self.cfg.get("adb_path"),
                    interval=float(self.cfg.get("adb_watch_interval") or 1.5),
                    server_port=self.cfg.get("adb_server_port"),
                    open_on_connect=bool(self.settings.get("adb_open_on_connect",
                                                           self.cfg.get("adb_open_on_connect", True))),
                )
            except Exception as e:
                log.warning("adb reverse watcher init failed: %s", e)

        # notifications (Notifier contract) or fallback
        self.notifier = None
        self.notifier_kind = "none"
        if notifications_mod is not None and hasattr(notifications_mod, "Notifier"):
            try:
                kwargs = {"event_cb": self._on_notify_event, "dry_run": self.dry_run,
                          "popup_ttl_ms": self.popup_ttl_ms, "debug": True}
                rp = self.cfg.get("notify_rules")
                if rp and os.path.isfile(rp):
                    kwargs["rules_path"] = rp
                self.notifier = notifications_mod.Notifier(**kwargs)
                self.notifier_kind = "notifications.Notifier"
            except Exception as e:
                log.exception("Notifier init failed, falling back to MiniNotifier: %s", e)
                self.notifier = None
        if self.notifier is None:
            self.notifier = MiniNotifier(self._on_notify_event, ttl_ms=self.popup_ttl_ms,
                                         dry_run=self.dry_run)
            self.notifier_kind = "MiniNotifier(fallback)"
        log.info("notifier backend: %s", self.notifier_kind)

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self.metrics.start()
        self.weather.start()
        self.media.start()
        self.timers.start()
        self.spectrum.start()
        if self.phone_shots is not None:
            try:
                self.phone_shots.start()
            except Exception as e:
                log.warning("phone shot watcher start failed: %s", e)
        try:
            self.notifier.start()
        except Exception as e:
            log.exception("notifier start failed: %s", e)
        log.info("workers started (weather/metrics/media/notifier)")
        if self.adbwatch is not None:
            try:
                self.adbwatch.start()
            except Exception as e:
                log.warning("adb reverse watcher start failed: %s", e)

    def _media_playing(self):
        try:
            _kind, st = self.media._pick()
            return bool(st and st.get("playing"))
        except Exception:
            return False

    def stop(self):
        if self._stop.is_set():
            return
        self._stop.set()
        for name, fn in (("notifier", lambda: self.notifier.close()),
                         ("adbwatch", lambda: self.adbwatch.stop() if self.adbwatch else None),
                         ("metrics", self.metrics.stop),
                         ("weather", self.weather.stop),
                         ("media", self.media.stop),
                         ("timers", self.timers.stop),
                         ("spectrum", self.spectrum.stop),
                         ("phone_shots", self.phone_shots.stop if self.phone_shots else None),
                         ("actions", self.actions.stop)):
            try:
                fn()
            except Exception:
                log.debug("stop %s failed", name, exc_info=True)

    # ------------------------------------------------------------ notifications bridge
    def _on_notify_event(self, ev):
        if not isinstance(ev, dict):
            return
        t = ev.get("type")
        if t == "popup_expired":
            p = ev.get("popup") or {}
            pid = str(p.get("id") or "")
            with self._ps_lock:
                sid = self.popup_sessions.pop(pid, "")
                if not sid and p.get("source") == "DSH":
                    sid = str(p.get("sessionId") or "")
            self.msgs.add_from_popup(p, sid)
        elif t in ("popup_clicked", "popup_resolved"):
            p = ev.get("popup") or {}
            pid = str(p.get("id") or "")
            with self._ps_lock:
                self.popup_sessions.pop(pid, None)
            if pid:
                self.msgs.remove(pid)
        elif t == "dsh_click":
            sid = str(ev.get("sessionId") or "")
            threading.Thread(target=self._activate_dsh, args=(sid,), daemon=True,
                             name="dsh-click").start()
        # popup_new / popup_updated / call_changed: nothing to store here

    def _activate_dsh(self, session_id=""):
        session_id = str(session_id or "")
        if self.dry_run:
            log.info("[dry-run] dsh_click session=%s (skip window activation)", session_id)
            return
        try:
            ok = winutil.activate_dsh_window()
            log.info("dsh_click session=%s window_activate=%s", session_id, ok)
        except Exception as e:
            log.warning("activate dsh failed: %s", e)
        # optional local DSH bridge: switch to the target session (ignore when unavailable)
        if session_id:
            try:
                body = json.dumps({"sessionId": session_id}).encode("utf-8")
                rq = urllib.request.Request(
                    "http://127.0.0.1:8766/open", data=body, method="POST",
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(rq, timeout=1.5) as resp:
                    txt = resp.read(300).decode("utf-8", "replace")
                log.info("dsh bridge /open session=%s -> %s %s", session_id, resp.status, txt[:160])
            except Exception as e:
                log.debug("dsh bridge /open unavailable (%s): %s", session_id, e)

    # ------------------------------------------------------------ event handling
    def handle_event(self, ev):
        if not isinstance(ev, dict):
            return {"ok": False, "msg": "invalid event"}
        t = str(ev.get("type") or "")
        if t == "dsh":
            sid = str(ev.get("sessionId") or "")
            pop = None
            try:
                pop = self.notifier.ingest_dsh(ev)
            except Exception as e:
                log.exception("ingest_dsh failed: %s", e)
                return {"ok": False, "msg": "ingest failed"}
            if isinstance(pop, dict) and pop.get("id"):
                with self._ps_lock:
                    self.popup_sessions[str(pop["id"])] = sid
            log.info("dsh event: %s session=%s title=%s", ev.get("event"), sid, ev.get("sessionTitle"))
            return {"ok": True}
        if t == "dsh_resolve":
            sid = str(ev.get("sessionId") or "")
            try:
                self.notifier.resolve_dsh(sid)
            except Exception as e:
                log.exception("resolve_dsh failed: %s", e)
            removed = self.msgs.remove_by_session(sid)
            with self._ps_lock:
                for k in [k for k, v in self.popup_sessions.items() if v == sid]:
                    self.popup_sessions.pop(k, None)
            log.info("dsh_resolve session=%s removed_msgs=%s", sid, removed)
            return {"ok": True}
        if t == "dsh_photo":
            log.info("dsh_photo receipt: %s", ev.get("path"))
            return {"ok": True}
        return {"ok": False, "msg": "unknown event type"}

    # ------------------------------------------------------------ state assembly
    def _state_popup(self):
        try:
            fn = getattr(self.notifier, "state_popup", None) or getattr(self.notifier, "popup_for_state", None)
            p = fn() if callable(fn) else None
        except Exception:
            p = None
        if isinstance(p, dict) and "bar_pct" not in p:
            created = int(p.get("created_ms", 0) or 0)
            expires = int(p.get("expires_ms", 0) or 0)
            ttl = max(1, expires - created)
            rem = max(0, min(ttl, expires - int(time.time() * 1000)))
            p = dict(p)
            p["bar_pct"] = int(round(rem * 100.0 / ttl))
        return p

    def _state_call(self):
        try:
            fn = getattr(self.notifier, "state_call", None) or getattr(self.notifier, "call_for_state", None)
            c = fn() if callable(fn) else None
            return c if isinstance(c, dict) else None
        except Exception:
            return None

    def build_state(self):
        now = time.time()
        lt = time.localtime(now)
        clock = {
            "time": time.strftime("%H:%M", lt),
            "date": time.strftime("%Y-%m-%d", lt),
            "weekday": WEEKDAYS[lt.tm_wday],
        }
        try:
            m = self.metrics.snapshot()
        except Exception:
            log.exception("metrics snapshot failed")
            m = {"system": {"net_up": 0, "net_down": 0,
                            "cpu": {"pct": 0, "temp": 0, "freq_ghz": 0},
                            "gpu": {"pct": 0, "temp": 0, "vram_used_gb": 0, "vram_total_gb": 0},
                            "ram": {"pct": 0, "used_gb": 0, "total_gb": 0}},
                 "fps": {"value": 0, "low1": 0, "avg": 0, "app": "", "gpu_pct": 0}}
        try:
            media = self.media.get_media()
        except Exception:
            log.exception("media snapshot failed")
            media = None
        try:
            apps_rev = self.apps.get_rev()
        except Exception:
            apps_rev = 0
        try:
            ctrl = self.actions.get_ctrl()
        except Exception:
            ctrl = {"volume": 0, "muted": False, "brightness": 0}
        try:
            tstate = self.timers.get_state()
        except Exception:
            log.exception("timers state failed")
            tstate = {"alarms": [], "countdown": {"total": 0, "remain": 0, "running": False},
                      "timer_popup": None}
        return {
            "ts": int(now),
            "clock": clock,
            "weather": self.weather.get(),
            "system": m["system"],
            "fps": m["fps"],
            "media": media,
            "msg": self.msgs.snapshot(),
            "popup": self._state_popup(),
            "call": self._state_call(),
            "ctrl": ctrl,
            "apps_rev": apps_rev,
            "alarms": tstate.get("alarms", []),
            "countdown": tstate.get("countdown", {"total": 0, "remain": 0, "running": False}),
            "timer_popup": tstate.get("timer_popup"),
        }

    # ------------------------------------------------------------ command dispatch
    def handle_cmd(self, cmd):
        if not isinstance(cmd, dict):
            return {"ok": False, "msg": "invalid cmd"}
        t = str(cmd.get("type") or "")
        if not t:
            return {"ok": False, "msg": "missing cmd type"}

        if t == "msg_click":
            mid = str(cmd.get("id") or "")
            if not cmd.get("source"):
                src = self.msgs.source_of(mid)
                if src:
                    cmd = dict(cmd)
                    cmd["source"] = src

        if t in NOTIFY_CMDS:
            try:
                r = self.notifier.handle_cmd(cmd) or {}
            except Exception as e:
                log.exception("notifier handle_cmd error: %s", e)
                r = {}
            if r.get("handled"):
                if r.get("ok"):
                    if t == "msg_click":
                        self.msgs.mark_read(str(cmd.get("id") or ""))
                    return {"ok": True}
                return {"ok": False, "msg": str(r.get("msg") or "notification command failed")}
            if t == "msg_click":
                # fallback: activate DSH window
                mid = str(cmd.get("id") or "")
                self.msgs.mark_read(mid)
                threading.Thread(target=self._activate_dsh, args=(str(cmd.get("sessionId") or ""),),
                                 daemon=True).start()
                return {"ok": True}
            if t == "popup_click":
                # unknown/expired popup: if it's still in msg list remove it
                self.msgs.remove(str(cmd.get("id") or ""))
                return {"ok": False, "msg": "弹窗不存在或已关闭"}
            return {"ok": False, "msg": "not handled"}

        if t in ("alarm_add", "alarm_update", "alarm_toggle", "alarm_delete",
                 "timer_dismiss", "timer_snooze", "countdown_set", "countdown_start",
                 "countdown_pause", "countdown_reset"):
            try:
                r = self.timers.handle_cmd(cmd) or {"ok": False, "msg": "timer cmd failed"}
            except Exception as e:
                log.exception("timer cmd %s failed: %s", t, e)
                r = {"ok": False, "msg": "internal error: %s" % e}
            out = {"ok": bool(r.get("ok"))}
            for k in ("msg", "id", "enabled"):
                if k in r and r[k] is not None:
                    out[k] = r[k]
            return out

        if t == "weather_set_location":
            try:
                if cmd.get("auto"):
                    r = self.weather.clear_location_override()
                else:
                    r = self.weather.set_location_override(
                        cmd.get("name"), cmd.get("lat"), cmd.get("lon"))
            except Exception as e:
                log.exception("weather_set_location failed: %s", e)
                r = {"ok": False, "msg": "internal error: %s" % e}
            out = {"ok": bool(r.get("ok"))}
            if r.get("msg"):
                out["msg"] = str(r["msg"])
            return out

        try:
            if t == "media_prev":
                r = self.media.cmd_prev()
            elif t == "media_toggle":
                r = self.media.cmd_toggle()
            elif t == "media_next":
                r = self.media.cmd_next()
            elif t == "media_like":
                r = self.media.cmd_like()
            elif t == "msg_read_all":
                self.msgs.mark_all_read()
                r = {"ok": True}
            elif t == "set_volume":
                r = self.actions.set_volume(cmd.get("value"))
            elif t == "set_brightness":
                r = self.actions.set_brightness(cmd.get("value"))
            elif t == "mute_toggle":
                r = self.actions.mute_toggle()
            elif t == "lock":
                r = self.actions.lock()
            elif t == "screen_off":
                r = self.actions.screen_off()
            elif t == "restart":
                r = self.actions.restart()
            elif t == "shutdown":
                r = self.actions.shutdown()
            elif t == "launch_app":
                r = self.apps.launch(cmd.get("page"), cmd.get("slot"))
            else:
                r = {"ok": False, "msg": "unknown cmd type: %s" % t}
        except Exception as e:
            log.exception("cmd %s failed: %s", t, e)
            r = {"ok": False, "msg": "internal error: %s" % e}
        if not isinstance(r, dict):
            r = {"ok": bool(r)}
        out = {"ok": bool(r.get("ok"))}
        if r.get("msg"):
            out["msg"] = str(r["msg"])
        return out

    # ------------------------------------------------------------ upload
    def _trigger_photo_bridge(self, path):
        """Best-effort: hand the uploaded photo to notifications / DSH bridge hooks."""
        called = False
        for name in ("on_photo", "photo_uploaded", "on_upload", "notify_photo",
                     "ingest_photo", "handle_photo"):
            fn = getattr(self.notifier, name, None)
            if callable(fn):
                try:
                    res = fn(path)
                    called = True
                    log.info("photo bridge hook %s -> %r", name, res)
                    break
                except TypeError:
                    try:
                        res = fn({"type": "dsh_photo", "path": path})
                        called = True
                        log.info("photo bridge hook %s(dict) -> %r", name, res)
                        break
                    except Exception as e:
                        log.warning("photo hook %s failed: %s", name, e)
                except Exception as e:
                    log.warning("photo hook %s failed: %s", name, e)
        if not called and notifications_mod is not None:
            for name in ("on_photo", "photo_uploaded", "notify_photo", "ingest_photo"):
                fn = getattr(notifications_mod, name, None)
                if callable(fn):
                    try:
                        fn(path)
                        called = True
                        break
                    except Exception as e:
                        log.warning("module photo hook %s failed: %s", name, e)
        if called:
            return
        # No in-process bridge: DSH plugin is expected to watch the inbox directory
        # (it also POSTs /event {"type":"dsh_photo","path":...} back as a receipt).
        if not self._photo_hook_warned:
            self._photo_hook_warned = True
            log.info("photo saved to inbox (no in-process bridge hook); external watcher/DSH plugin handles injection")

    def save_upload(self, data, filename_hint=""):
        now = datetime.now()
        base = "snap_" + now.strftime("%Y%m%d_%H%M%S")
        os.makedirs(self.inbox_dir, exist_ok=True)
        with self._upload_lock:
            path = os.path.join(self.inbox_dir, base + ".jpg")
            n = 1
            while os.path.exists(path):
                path = os.path.join(self.inbox_dir, "%s_%d.jpg" % (base, n))
                n += 1
            tmp = path + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        threading.Thread(target=self._trigger_photo_bridge, args=(path,), daemon=True,
                         name="photo-bridge").start()
        return path


# ====================================================================== HTTP
class DeckHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, deck):
        self.deck = deck
        super().__init__(addr, DeckHandler)


class DeckHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "TerminalDeck/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def log_error(self, fmt, *args):
        log.warning("%s %s", self.address_string(), fmt % args)

    @property
    def deck(self):
        return self.server.deck

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_bytes(self, data, ctype="application/octet-stream", status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self, limit=MAX_BODY):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length < 0:
            length = 0
        if length > limit:
            raise ValueError("body too large")
        data = b""
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            data += chunk
            remaining -= len(chunk)
        return data

    def do_GET(self):
        sp = urlsplit(self.path)
        path = sp.path.rstrip("/") or "/"
        try:
            if path == "/state":
                self._send_json(self.deck.build_state())
            elif path == "/apps":
                self._send_json(self.deck.apps.get_apps())
            elif path == "/lyrics":
                try:
                    self._send_json(self.deck.media.get_lyrics())
                except Exception as e:
                    log.exception("GET /lyrics failed: %s", e)
                    self._send_json({"ok": False, "lines": []}, 500)
            elif path == "/cover":
                cid = ""
                try:
                    cid = (parse_qs(sp.query).get("id") or [""])[0]
                except Exception:
                    cid = ""
                data = None
                try:
                    data = self.deck.media.get_cover(cid)
                except Exception as e:
                    log.warning("GET /cover %s failed: %s", cid, e)
                if data:
                    self._send_bytes(data, "image/jpeg")
                else:
                    self._send_json({"ok": False, "msg": "cover not available"}, 404)
            elif path == "/spectrum":
                try:
                    self._send_json(self.deck.spectrum.get())
                except Exception as e:
                    log.exception("GET /spectrum failed: %s", e)
                    self._send_json({"ok": False, "bands": [0.0] * 16}, 500)
            elif path == "/weather/search":
                try:
                    q = (parse_qs(sp.query).get("q") or [""])[0]
                    results = self.deck.weather.search(q)
                except Exception as e:
                    log.warning("GET /weather/search failed: %s", e)
                    results = []
                self._send_json({"ok": True, "results": results})
            elif path in ("/", "/health", "/ping"):
                self._send_json({"ok": True, "service": "terminal-deck-daemon",
                                 "version": 1, "time": int(time.time())})
            else:
                self._send_json({"ok": False, "msg": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log.exception("GET %s failed: %s", path, e)
            try:
                self._send_json({"ok": False, "msg": "internal error"}, 500)
            except Exception:
                pass

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Filename")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = urlsplit(self.path).path.rstrip("/")
        try:
            if path == "/upload":
                try:
                    data = self._read_body()
                except ValueError as e:
                    self._send_json({"ok": False, "msg": str(e)}, 413)
                    return
                if not data:
                    self._send_json({"ok": False, "msg": "empty body"}, 400)
                    return
                saved = self.deck.save_upload(data, self.headers.get("X-Filename") or "")
                log.info("upload saved: %s (%d bytes)", saved, len(data))
                self._send_json({"ok": True, "path": saved})
                return

            if path not in ("/cmd", "/event"):
                self._send_json({"ok": False, "msg": "not found"}, 404)
                return
            raw = self._read_body(limit=1024 * 1024)
            try:
                obj = json.loads(raw.decode("utf-8-sig")) if raw else None
            except Exception:
                self._send_json({"ok": False, "msg": "invalid JSON"}, 400)
                return
            if not isinstance(obj, dict):
                self._send_json({"ok": False, "msg": "JSON body must be an object"}, 400)
                return
            if path == "/cmd":
                res = self.deck.handle_cmd(obj)
                if not res.get("ok"):
                    log.info("cmd %s -> %s", obj.get("type"), res.get("msg"))
                self._send_json(res)
            else:
                res = self.deck.handle_event(obj)
                self._send_json(res)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log.exception("POST %s failed: %s", path, e)
            try:
                self._send_json({"ok": False, "msg": "internal error"}, 500)
            except Exception:
                pass


# ====================================================================== main
def main(argv=None):
    ap = argparse.ArgumentParser(description="终端面板电脑端后台服务")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--config", default=None)
    ap.add_argument("--inbox-dir", default=None)
    ap.add_argument("--dry-run", action="store_true", help="不执行真实系统操作（自测用）")
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args(argv)

    setup_logging(getattr(logging, str(args.log_level).upper(), logging.INFO))
    deck = DeckDaemon(args)
    server = DeckHTTPServer((deck.host, deck.port), deck)
    deck.start()
    try:
        import ctypes
        log.info("daemon elevated=%s", bool(ctypes.windll.shell32.IsUserAnAdmin()))
    except Exception:
        pass
    log.info("terminal deck daemon listening on http://%s:%d (inbox=%s, dry_run=%s)",
             deck.host, deck.port, deck.inbox_dir, deck.dry_run)
    try:
        def _on_break(signum, frame):
            raise KeyboardInterrupt()
        signal.signal(signal.SIGBREAK, _on_break)
    except Exception:
        pass
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        log.info("interrupted, shutting down")
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        deck.stop()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
