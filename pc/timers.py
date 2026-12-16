# -*- coding: utf-8 -*-
"""PC-side alarm & countdown for 终端面板.

The phone is only a remote control + popup surface:
  alarms / countdown live here (daemon), ring on the PC speakers and pop a
  small window on the phone (state -> timer_popup).

State (GET /state):
  alarms: [{"id","hour","minute","repeat":"daily"|"once","enabled","label","next"}]
  countdown: {"total","remain","running"}
  timer_popup: {"id","kind":"alarm"|"countdown","time","text","snooze"} | null

Commands (POST /cmd): alarm_add / alarm_update / alarm_toggle / alarm_delete /
timer_dismiss / timer_snooze / countdown_set / countdown_start /
countdown_pause / countdown_reset
"""
import json
import logging
import os
import threading
import time
import uuid

log = logging.getLogger("timers")

ROOT = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(ROOT, "runtime")
STATE_PATH = os.path.join(RUNTIME, "timers.json")

SOUND_CANDIDATES = [
    r"C:\Windows\Media\Alarm01.wav",
    r"C:\Windows\Media\Alarm02.wav",
    r"C:\Windows\Media\notify.wav",
    r"C:\Windows\Media\chimes.wav",
]

SOUND_FLAG = 0x00020000  # SND_ASYNC
SOUND_LOOP = 0x0008      # SND_LOOP
SOUND_NODEFAULT = 0x0010
SOUND_FILENAME = 0x00020000


def _tod_slot(hour, minute, now=None):
    lt = time.localtime(now if now is not None else time.time())
    return "%04d-%02d-%02d %02d:%02d" % (lt.tm_year, lt.tm_mon, lt.tm_mday, hour, minute)


def _fmt_hhmm(hour, minute):
    return "%02d:%02d" % (int(hour), int(minute))


def _fmt_dur(sec):
    sec = int(max(0, sec))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return "%02d:%02d:%02d" % (h, m, s)


class _Sound:
    def __init__(self, dry_run=False):
        self.dry_run = bool(dry_run)
        self.path = None
        for p in SOUND_CANDIDATES:
            if os.path.isfile(p):
                self.path = p
                break
        self.playing = False

    def start(self):
        if self.dry_run or self.playing:
            return
        self.playing = True
        try:
            import winsound
            if self.path:
                winsound.PlaySound(self.path, SOUND_FILENAME | SOUND_FLAG | SOUND_LOOP | SOUND_NODEFAULT)
            else:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception as e:
            log.warning("alarm sound start failed: %s", e)

    def stop(self):
        if self.dry_run:
            return
        self.playing = False
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except Exception as e:
            log.debug("alarm sound stop failed: %s", e)


class TimersService:
    def __init__(self, dry_run=False):
        self.dry_run = bool(dry_run)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._sound = _Sound(self.dry_run)
        self._alarms = []
        self._snoozes = []          # [{"ts": float, "alarm_id","hour","minute","label"}]
        self._countdown = {"total": 0, "remain": 0, "running": False, "end_ts": 0.0}
        self._active = None         # public popup dict
        self._queue = []            # pending popup dicts
        self._seq = 0
        os.makedirs(RUNTIME, exist_ok=True)
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                return
            alarms = d.get("alarms")
            if isinstance(alarms, list):
                for a in alarms:
                    if not isinstance(a, dict):
                        continue
                    try:
                        self._alarms.append({
                            "id": str(a.get("id") or self._new_id()),
                            "hour": int(a.get("hour", 0)) % 24,
                            "minute": int(a.get("minute", 0)) % 60,
                            "repeat": "once" if a.get("repeat") == "once" else "daily",
                            "enabled": bool(a.get("enabled", True)),
                            "label": str(a.get("label") or ""),
                            "last_fired": str(a.get("last_fired") or ""),
                        })
                    except Exception:
                        continue
            sn = d.get("snoozes")
            if isinstance(sn, list):
                for s in sn:
                    if isinstance(s, dict) and float(s.get("ts") or 0) > time.time() - 3600:
                        self._snoozes.append(s)
            cd = d.get("countdown")
            if isinstance(cd, dict):
                self._countdown = {
                    "total": int(cd.get("total") or 0),
                    "remain": int(cd.get("remain") or 0),
                    "running": bool(cd.get("running")),
                    "end_ts": float(cd.get("end_ts") or 0),
                }
        except Exception:
            pass

    def _save(self):
        try:
            with self._lock:
                data = {"alarms": [dict(a) for a in self._alarms],
                        "snoozes": [dict(s) for s in self._snoozes],
                        "countdown": dict(self._countdown)}
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, STATE_PATH)
        except Exception as e:
            log.debug("save timers failed: %s", e)

    def _new_id(self):
        self._seq += 1
        return "t%d_%s" % (int(time.time() * 1000), uuid.uuid4().hex[:4])

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True, name="timers")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._sound.stop()

    def _loop(self):
        while not self._stop.wait(0.25):
            try:
                self._tick()
            except Exception as e:
                log.exception("timers tick error: %s", e)

    # ------------------------------------------------------------ helpers
    def _mark_enabled_slot(self, a, now=None):
        """When an alarm is added/enabled after today's HH:MM, don't fire immediately."""
        slot = _tod_slot(a["hour"], a["minute"], now)
        lt = time.localtime(now if now is not None else time.time())
        today_ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, a["hour"], a["minute"], 0, 0, 0, -1))
        if (now if now is not None else time.time()) >= today_ts:
            a["last_fired"] = slot

    def _next_str(self, a, now=None):
        if not a.get("enabled"):
            return ""
        if a.get("last_fired") == _tod_slot(a["hour"], a["minute"], now):
            return "明天"
        return "今天"

    def _make_alarm_popup(self, alarm_id, hour, minute, label, repeat, snooze):
        self._seq += 1
        return {
            "id": "tp%d_%d" % (int(time.time() * 1000), self._seq),
            "kind": "alarm",
            "alarm_id": alarm_id,
            "time": _fmt_hhmm(hour, minute),
            "text": label or "",
            "snooze": bool(snooze),
            "repeat": repeat,
        }

    def _make_countdown_popup(self, total):
        self._seq += 1
        return {
            "id": "tp%d_%d" % (int(time.time() * 1000), self._seq),
            "kind": "countdown",
            "alarm_id": "",
            "time": "",
            "text": _fmt_dur(total) + " 已到",
            "snooze": False,
            "repeat": "",
        }

    def _raise(self, popup):
        """Queue/activate a popup event; sound starts when it becomes active."""
        if self._active is None and not self._queue:
            self._active = popup
            self._sound.start()
            log.info("timer popup: %s %s", popup.get("kind"), popup.get("time"))
        else:
            self._queue.append(popup)

    # ------------------------------------------------------------ tick
    def _tick(self):
        now = time.time()
        changed = False
        with self._lock:
            for a in self._alarms:
                if not a.get("enabled"):
                    continue
                slot = _tod_slot(a["hour"], a["minute"], now)
                if slot == a.get("last_fired"):
                    continue
                lt = time.localtime(now)
                slot_ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, a["hour"], a["minute"], 0, 0, 0, -1))
                if now >= slot_ts:
                    a["last_fired"] = slot
                    if a.get("repeat") == "once":
                        a["enabled"] = False
                    changed = True
                    snooze_ok = a.get("repeat") != "once"
                    self._raise(self._make_alarm_popup(
                        a["id"], a["hour"], a["minute"], a.get("label", ""), a.get("repeat", "daily"), snooze_ok))
            # snoozed alarms
            keep = []
            for s in self._snoozes:
                if now >= float(s.get("ts") or 0):
                    changed = True
                    self._raise(self._make_alarm_popup(
                        str(s.get("alarm_id") or ""), int(s.get("hour") or 0), int(s.get("minute") or 0),
                        str(s.get("label") or ""), "daily", True))
                else:
                    keep.append(s)
            self._snoozes = keep
            # countdown
            cd = self._countdown
            if cd.get("running"):
                remain = cd["end_ts"] - now
                if remain <= 0:
                    cd["running"] = False
                    cd["remain"] = 0
                    changed = True
                    self._raise(self._make_countdown_popup(cd.get("total", 0)))
        if changed:
            self._save()

    # ------------------------------------------------------------ public state
    def get_state(self):
        with self._lock:
            alarms = []
            for a in self._alarms:
                alarms.append({
                    "id": a["id"],
                    "hour": a["hour"],
                    "minute": a["minute"],
                    "repeat": a["repeat"],
                    "enabled": a["enabled"],
                    "label": a.get("label", ""),
                    "next": self._next_str(a),
                })
            cd = self._countdown
            remain = cd["remain"]
            running = bool(cd.get("running"))
            if running:
                remain = max(0, int(round(cd["end_ts"] - time.time())))
            popup = dict(self._active) if isinstance(self._active, dict) else None
            return {
                "alarms": alarms,
                "countdown": {"total": int(cd.get("total", 0)), "remain": int(remain), "running": running},
                "timer_popup": popup,
            }

    # ------------------------------------------------------------ commands
    def handle_cmd(self, cmd):
        t = str(cmd.get("type") or "")
        if t in ("alarm_add", "alarm_update", "alarm_toggle", "alarm_delete",
                 "timer_dismiss", "timer_snooze", "countdown_set", "countdown_start",
                 "countdown_pause", "countdown_reset"):
            pass
        else:
            return None
        try:
            with self._lock:
                if t == "alarm_add":
                    if len(self._alarms) >= 3:
                        return {"ok": False, "msg": "最多 3 个闹钟"}
                    hour = int(cmd.get("hour", 0)) % 24
                    minute = int(cmd.get("minute", 0)) % 60
                    repeat = "once" if cmd.get("repeat") == "once" else "daily"
                    label = str(cmd.get("label") or "")
                    a = {"id": self._new_id(), "hour": hour, "minute": minute, "repeat": repeat,
                         "enabled": True, "label": label, "last_fired": ""}
                    self._mark_enabled_slot(a)
                    self._alarms.append(a)
                    self._save()
                    return {"ok": True, "id": a["id"]}
                if t == "alarm_update":
                    aid = str(cmd.get("id") or "")
                    for a in self._alarms:
                        if a["id"] == aid:
                            if "hour" in cmd:
                                a["hour"] = int(cmd.get("hour")) % 24
                            if "minute" in cmd:
                                a["minute"] = int(cmd.get("minute")) % 60
                            if "repeat" in cmd:
                                a["repeat"] = "once" if cmd.get("repeat") == "once" else "daily"
                            if "label" in cmd:
                                a["label"] = str(cmd.get("label") or "")
                            a["last_fired"] = ""
                            self._mark_enabled_slot(a)
                            self._save()
                            return {"ok": True}
                    return {"ok": False, "msg": "闹钟不存在"}
                if t == "alarm_toggle":
                    aid = str(cmd.get("id") or "")
                    for a in self._alarms:
                        if a["id"] == aid:
                            if "enabled" in cmd:
                                a["enabled"] = bool(cmd.get("enabled"))
                            else:
                                a["enabled"] = not a["enabled"]
                            if a["enabled"]:
                                self._mark_enabled_slot(a)
                            self._save()
                            return {"ok": True, "enabled": a["enabled"]}
                    return {"ok": False, "msg": "闹钟不存在"}
                if t == "alarm_delete":
                    aid = str(cmd.get("id") or "")
                    n = len(self._alarms)
                    self._alarms = [a for a in self._alarms if a["id"] != aid]
                    if len(self._alarms) != n:
                        self._snoozes = [s for s in self._snoozes if s.get("alarm_id") != aid]
                        if self._active and self._active.get("kind") == "alarm" and \
                                self._active.get("alarm_id") == aid:
                            self._finish_active_locked()
                        self._save()
                        return {"ok": True}
                    return {"ok": False, "msg": "闹钟不存在"}
                if t == "timer_dismiss":
                    pid = str(cmd.get("id") or "")
                    if self._active is not None and (not pid or self._active.get("id") == pid):
                        kind = self._active.get("kind")
                        if kind == "countdown":
                            self._reset_countdown_locked()
                        self._finish_active_locked()
                        self._save()
                        return {"ok": True}
                    if self._active is None:
                        return {"ok": True}
                    return {"ok": False, "msg": "弹窗不存在或已关闭"}
                if t == "timer_snooze":
                    pid = str(cmd.get("id") or "")
                    if self._active is None or (pid and self._active.get("id") != pid):
                        return {"ok": False, "msg": "弹窗不存在或已关闭"}
                    if self._active.get("kind") != "alarm" or not self._active.get("snooze"):
                        return {"ok": False, "msg": "该提醒不支持稍后"}
                    hm = str(self._active.get("time") or "00:00").split(":")
                    try:
                        hh, mm = int(hm[0]), int(hm[1])
                    except Exception:
                        hh, mm = 0, 0
                    self._snoozes.append({
                        "ts": time.time() + 300.0,
                        "alarm_id": str(self._active.get("alarm_id") or ""),
                        "hour": hh, "minute": mm,
                        "label": str(self._active.get("text") or ""),
                    })
                    self._finish_active_locked()
                    self._save()
                    return {"ok": True}
                if t == "countdown_set":
                    try:
                        sec = int(cmd.get("seconds", 0))
                    except Exception:
                        sec = 0
                    sec = max(1, min(86400, sec))
                    self._countdown = {"total": sec, "remain": sec, "running": False, "end_ts": 0.0}
                    if self._active and self._active.get("kind") == "countdown":
                        self._finish_active_locked()
                    if cmd.get("start"):
                        self._countdown["end_ts"] = time.time() + float(sec)
                        self._countdown["running"] = True
                    self._save()
                    return {"ok": True}
                if t == "countdown_start":
                    cd = self._countdown
                    if cd.get("running"):
                        return {"ok": True}
                    if cd.get("remain", 0) <= 0:
                        cd["remain"] = cd.get("total", 0)
                    if cd.get("total", 0) <= 0:
                        return {"ok": False, "msg": "请先设置倒计时"}
                    cd["end_ts"] = time.time() + float(cd["remain"])
                    cd["running"] = True
                    self._save()
                    return {"ok": True}
                if t == "countdown_pause":
                    cd = self._countdown
                    if cd.get("running"):
                        cd["remain"] = max(0, int(round(cd["end_ts"] - time.time())))
                        cd["running"] = False
                        self._save()
                    return {"ok": True}
                if t == "countdown_reset":
                    self._reset_countdown_locked()
                    if self._active and self._active.get("kind") == "countdown":
                        self._finish_active_locked()
                    self._save()
                    return {"ok": True}
        except Exception as e:
            log.exception("timer cmd %s failed: %s", t, e)
            return {"ok": False, "msg": "internal error: %s" % e}
        return None

    def _reset_countdown_locked(self):
        cd = self._countdown
        cd["remain"] = int(cd.get("total", 0))
        cd["running"] = False
        cd["end_ts"] = 0.0

    def _finish_active_locked(self):
        self._sound.stop()
        self._active = None
        if self._queue:
            nxt = self._queue.pop(0)
            self._active = nxt
            self._sound.start()
            log.info("timer popup next: %s %s", nxt.get("kind"), nxt.get("time"))


if __name__ == "__main__":
    import sys
    svc = TimersService(dry_run=True)
    svc._alarms = []
    r = svc.handle_cmd({"type": "alarm_add", "hour": 7, "minute": 30, "repeat": "daily"})
    print("add", r, svc.get_state()["alarms"])
    st = svc.get_state()["alarms"][0]
    print("toggle", svc.handle_cmd({"type": "alarm_toggle", "id": st["id"]}))
    print("delete", svc.handle_cmd({"type": "alarm_delete", "id": st["id"]}))
    print("cd set", svc.handle_cmd({"type": "countdown_set", "seconds": 5}))
    print("cd start", svc.handle_cmd({"type": "countdown_start"}))
    print("state", svc.get_state())
    sys.exit(0)
