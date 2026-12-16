# -*- coding: utf-8 -*-
"""System actions: volume / mute (Core Audio via AudioHelper.exe), brightness (WMI),
lock, screen off, restart, shutdown.

Power actions are NEVER executed unless the phone asks for them (via /cmd).
`dry_run=True` (daemon --dry-run / selftest) only logs the command that would run.
"""
import ctypes
import json
import logging
import os
import subprocess
import threading
import time

log = logging.getLogger("actions")

ROOT = os.path.dirname(os.path.abspath(__file__))
BIN_DIR = os.path.join(ROOT, "bin")
AUDIO_EXE = os.path.join(BIN_DIR, "AudioHelper.exe")
AUDIO_SRC = os.path.join(ROOT, "AudioHelper.cs")
CSC = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
CREATE_NO_WINDOW = 0x08000000

PS_GET_BRIGHTNESS = (
    "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop "
    "| Select-Object -First 1).CurrentBrightness"
)
PS_SET_BRIGHTNESS = (
    "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop "
    "| Select-Object -First 1; "
    "if ($m) { Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
    "-Arguments @{Timeout=[uint32]1; Brightness=[byte]__VAL__} -ErrorAction Stop | Out-Null; 'ok' } else { 'no-panel' }"
)


class BrightnessUnavailable(RuntimeError):
    pass


def run_ps(script, timeout=10):
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    out = (r.stdout or b"").decode("utf-8", "replace").strip()
    err = (r.stderr or b"").decode("utf-8", "replace").strip()
    return r.returncode, out, err


class Actions:
    def __init__(self, dry_run=False):
        self.dry_run = bool(dry_run)
        self._lock = threading.Lock()
        self._ctrl = {"volume": 0, "muted": False, "brightness": 0}
        self._stop = threading.Event()
        self._thread = None
        self._screen_off = False
        self._screen_off_tick = 0
        self._ensure_audio_exe()
        self.refresh_ctrl()

    # ------------------------------------------------------------ audio helper
    def _ensure_audio_exe(self):
        try:
            if os.path.isfile(AUDIO_EXE) and os.path.isfile(AUDIO_SRC):
                if os.path.getmtime(AUDIO_EXE) >= os.path.getmtime(AUDIO_SRC):
                    return True
            os.makedirs(BIN_DIR, exist_ok=True)
            r = subprocess.run([CSC, "/nologo", "/target:exe", "/platform:anycpu",
                                "/out:" + AUDIO_EXE, AUDIO_SRC],
                               capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
            if r.returncode != 0:
                log.warning("compile AudioHelper failed: %s",
                            (r.stdout or b"").decode("utf-8", "replace")[:300])
                return False
            return True
        except Exception as e:
            log.warning("AudioHelper build error: %s", e)
            return False

    def _audio(self, *args):
        if not os.path.isfile(AUDIO_EXE) and not self._ensure_audio_exe():
            return None
        try:
            r = subprocess.run([AUDIO_EXE] + [str(a) for a in args], capture_output=True,
                               timeout=5, creationflags=CREATE_NO_WINDOW)
            line = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            if not line:
                return None
            return json.loads(line[-1])
        except Exception as e:
            log.warning("audio helper error: %s", e)
            return None

    # ------------------------------------------------------------ ctrl state
    def _get_brightness(self):
        try:
            rc, out, err = run_ps(PS_GET_BRIGHTNESS, timeout=10)
            if rc == 0 and out.strip().isdigit():
                return int(out.strip())
        except Exception as e:
            log.debug("brightness read error: %s", e)
        return None

    def refresh_ctrl(self):
        a = self._audio("get")
        b = self._get_brightness()
        with self._lock:
            if a and a.get("ok"):
                self._ctrl["volume"] = int(a.get("volume", self._ctrl["volume"]))
                self._ctrl["muted"] = bool(a.get("muted", self._ctrl["muted"]))
            if b is not None:
                self._ctrl["brightness"] = b
        return self.get_ctrl()

    def get_ctrl(self):
        with self._lock:
            return dict(self._ctrl)

    def start_refresh(self):
        def loop():
            while not self._stop.wait(45):
                try:
                    self.refresh_ctrl()
                except Exception:
                    pass
        self._thread = threading.Thread(target=loop, daemon=True, name="ctrl-refresh")
        self._thread.start()

    def stop(self):
        self._stop.set()

    # ------------------------------------------------------------ commands
    def set_volume(self, value):
        try:
            v = int(round(float(value)))
        except Exception:
            return {"ok": False, "msg": "bad volume value"}
        v = max(0, min(100, v))
        if self.dry_run:
            log.info("[dry-run] set_volume %s", v)
            return {"ok": True, "dry_run": True}
        res = self._audio("set", v)
        if not res or not res.get("ok"):
            return {"ok": False, "msg": "set_volume failed: %s" % (res or "helper error")}
        with self._lock:
            self._ctrl["volume"] = int(res.get("volume", v))
            self._ctrl["muted"] = bool(res.get("muted", self._ctrl["muted"]))
        return {"ok": True}

    def mute_toggle(self):
        if self.dry_run:
            log.info("[dry-run] mute_toggle")
            return {"ok": True, "dry_run": True}
        res = self._audio("toggle")
        if not res or not res.get("ok"):
            return {"ok": False, "msg": "mute_toggle failed: %s" % (res or "helper error")}
        with self._lock:
            self._ctrl["volume"] = int(res.get("volume", self._ctrl["volume"]))
            self._ctrl["muted"] = bool(res.get("muted", self._ctrl["muted"]))
        return {"ok": True}

    def set_brightness(self, value):
        try:
            v = int(round(float(value)))
        except Exception:
            return {"ok": False, "msg": "bad brightness value"}
        v = max(0, min(100, v))
        if self.dry_run:
            log.info("[dry-run] set_brightness %s", v)
            return {"ok": True, "dry_run": True}
        script = PS_SET_BRIGHTNESS.replace("__VAL__", str(v))
        try:
            rc, out, err = run_ps(script, timeout=10)
        except Exception as e:
            return {"ok": False, "msg": "set_brightness error: %s" % e}
        if rc != 0 or out.strip() != "ok":
            return {"ok": False, "msg": "brightness unavailable: %s" % (err[:160] or out[:160] or "no panel")}
        with self._lock:
            self._ctrl["brightness"] = v
        return {"ok": True}

    def lock(self):
        if self.dry_run:
            log.info("[dry-run] lock")
            return {"ok": True, "dry_run": True}
        try:
            ok = bool(ctypes.windll.user32.LockWorkStation())
            return {"ok": bool(ok)}
        except Exception as e:
            return {"ok": False, "msg": "lock failed: %s" % e}

    def screen_off(self):
        if self.dry_run:
            log.info("[dry-run] screen_off")
            return {"ok": True, "dry_run": True}
        try:
            class _LII(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            def last_input_tick():
                try:
                    lii = _LII()
                    lii.cbSize = ctypes.sizeof(_LII)
                    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
                    return int(lii.dwTime)
                except Exception:
                    return -1

            tick = last_input_tick()
            # toggle semantics: first press turns display off; pressing again (when no
            # local input woke it) turns the display back on.
            want_on = False
            if self._screen_off:
                if tick == self._screen_off_tick:
                    want_on = True
                else:
                    # local input happened since we turned it off -> display is already on
                    self._screen_off = False
            if want_on:
                # Simulate real user input so Windows wakes the display AND resets the
                # idle timer (SC_MONITORPOWER -1 alone can flash then go dark again if
                # the power-plan display-off timeout is still considered elapsed).
                try:
                    u = ctypes.windll.user32
                    u.keybd_event(0x10, 0, 0, 0)          # VK_SHIFT down
                    u.keybd_event(0x10, 0, 0x0002, 0)     # VK_SHIFT up
                    u.mouse_event(0x0001, 1, 0, 0, 0)     # tiny relative move
                    u.mouse_event(0x0001, -1, 0, 0, 0)
                except Exception:
                    pass
                # also explicitly request monitor power on as a fallback
                ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, -1)
                self._screen_off = False
                return {"ok": True, "display": "on"}
            ok = bool(ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2))
            if ok:
                self._screen_off = True
                self._screen_off_tick = tick
            return {"ok": bool(ok), "display": "off"}
        except Exception as e:
            return {"ok": False, "msg": "screen_off failed: %s" % e}

    @staticmethod
    def power_args(action):
        if action == "restart":
            return ["shutdown", "/r", "/t", "0"]
        if action == "shutdown":
            return ["shutdown", "/s", "/t", "0"]
        raise ValueError(action)

    def _power(self, action):
        args = self.power_args(action)
        if self.dry_run:
            log.info("[dry-run] %s -> %s", action, " ".join(args))
            return {"ok": True, "dry_run": True}
        log.warning("executing system %s: %s", action, " ".join(args))
        try:
            r = subprocess.run(args, capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                return {"ok": True}
            err = (r.stderr or b"").decode("utf-8", "replace").strip()[:160]
            return {"ok": False, "msg": "%s returned %s %s" % (action, r.returncode, err)}
        except Exception as e:
            return {"ok": False, "msg": "%s failed: %s" % (action, e)}

    def restart(self):
        return self._power("restart")

    def shutdown(self):
        return self._power("shutdown")
