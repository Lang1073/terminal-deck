# -*- coding: utf-8 -*-
"""Auto-maintain `adb reverse tcp:<port> tcp:<port>` for attached Android devices.

Watches `adb devices`; whenever a device is present and the reverse rule for the
daemon port is missing, (re)creates it. Runs in a background daemon thread.

When a device newly appears (or the daemon starts with one already attached),
also wake its screen, dismiss an insecure keyguard if one is showing, and start
the panel activity through `adb shell`. This is how "plug in -> panel pops up"
works on Android 10+, where the system blocks background activity launches from
the phone-side POWER_CONNECTED receiver; shell commands via adb are exempt.
"""
import logging
import os
import subprocess
import threading
import time

import paths

log = logging.getLogger("adbwatch")

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
DEFAULT_ADB = paths.find_adb()
PANEL_ACTIVITY = "com.terminaldeck/.MainActivity"


class AdbReverseWatcher:
    def __init__(self, port=8765, adb=None, interval=1.5, server_port=None, tmp_dir=None,
                 open_on_connect=True):
        self.port = int(port)
        self.adb = adb or os.environ.get("TERMINAL_DECK_ADB") or DEFAULT_ADB
        self.interval = max(0.5, float(interval))
        self.server_port = server_port
        self.tmp_dir = tmp_dir
        self.open_on_connect = bool(open_on_connect)
        self._stop = threading.Event()
        self._thread = None
        self._known = {}  # serial -> bool reverse present (for log de-dup)
        self._welcomed = set()  # serials already woken/launched in this connection
        self._warned_missing = False
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- helpers
    def _env(self):
        env = os.environ.copy()
        try:
            tmp = self.tmp_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "runtime", "adb_tmp")
            os.makedirs(tmp, exist_ok=True)
            env["TEMP"] = tmp
            env["TMP"] = tmp
        except Exception:
            pass
        if self.server_port:
            env["ANDROID_ADB_SERVER_PORT"] = str(self.server_port)
        return env

    def _run(self, *args, timeout=6):
        try:
            r = subprocess.run([self.adb, *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout,
                               env=self._env(), creationflags=CREATE_NO_WINDOW)
            return r.returncode, (r.stdout or ""), (r.stderr or "")
        except FileNotFoundError:
            if not self._warned_missing:
                log.warning("adb not found at %s; auto-reverse disabled", self.adb)
                self._warned_missing = True
            return -1, "", "adb not found"
        except subprocess.TimeoutExpired:
            return -2, "", "timeout"
        except Exception as e:
            return -3, "", str(e)

    def _has_rule(self, serial):
        rc, out, _ = self._run("-s", serial, "reverse", "--list")
        if rc != 0:
            return False
        want = "tcp:%d tcp:%d" % (self.port, self.port)
        for line in out.splitlines():
            if line.strip() == want:
                return True
        return False

    def _ensure(self, serial):
        if self._has_rule(serial):
            if not self._known.get(serial):
                self._known[serial] = True
                log.info("adb reverse present for %s: tcp:%d", serial, self.port)
            return True
        rc, out, err = self._run("-s", serial, "reverse", "tcp:%d" % self.port,
                                 "tcp:%d" % self.port)
        ok = (rc == 0)
        if ok:
            if not self._known.get(serial):
                log.info("adb reverse established for %s: tcp:%d -> %d", serial, self.port, self.port)
            self._known[serial] = True
        else:
            if self._known.get(serial) is not False:
                log.warning("adb reverse failed for %s rc=%s %s", serial, rc, (err or out).strip()[:160])
            self._known[serial] = False
        return ok

    def tick(self):
        rc, out, err = self._run("devices")
        if rc != 0:
            return
        active = set()
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1].strip() == "device":
                active.add(parts[0].strip())
        # drop vanished devices
        for s in list(self._known):
            if s not in active:
                self._known.pop(s, None)
                self._welcomed.discard(s)
                log.info("adb device disconnected: %s", s)
        for s in sorted(active):
            if self._stop.is_set():
                break
            ok = self._ensure(s)
            if ok and self.open_on_connect and s not in self._welcomed:
                self._welcomed.add(s)
                t = threading.Thread(target=self._welcome, args=(s,), name="adb-welcome", daemon=True)
                t.start()

    # ---------------------------------------------------------------- welcome (wake + launch)
    @staticmethod
    def keyguard_showing(dumpsys_window):
        """True when a `dumpsys window` dump says the keyguard is on screen.

        Flag names differ across Android versions/vendors:
        mShowingLockscreen=true (<= Android 11), isKeyguardShowing=true (Android 12+),
        or a bare `showing=true` line on some ROMs (e.g. MIUI). A whole trimmed line
        match keeps `showingAndNotOccluded=true` from matching.
        """
        out = dumpsys_window or ""
        if "mShowingLockscreen=true" in out or "isKeyguardShowing=true" in out:
            return True
        for line in out.splitlines():
            if line.strip() == "showing=true":
                return True
        return False

    def _welcome(self, serial):
        """Wake the screen, dismiss a swipe-only keyguard, and bring the panel to the front."""
        try:
            rc, _, err = self._run("-s", serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP", timeout=5)
            log.info("wake %s rc=%s %s", serial, rc, (err or "").strip()[:120])
        except Exception:
            log.debug("wake failed for %s", serial, exc_info=True)
        try:
            rc, out, _ = self._run("-s", serial, "shell", "dumpsys", "window", timeout=8)
            if rc == 0 and self.keyguard_showing(out):
                rc2, _, err2 = self._run("-s", serial, "shell", "wm", "dismiss-keyguard", timeout=5)
                log.info("keyguard on %s; dismiss rc=%s %s", serial, rc2, (err2 or "").strip()[:120])
        except Exception:
            log.debug("keyguard check failed for %s", serial, exc_info=True)
        try:
            rc, out, err = self._run("-s", serial, "shell", "am", "start", "-n", PANEL_ACTIVITY,
                                     "--ez", "from_usb", "true", timeout=10)
            if rc != 0:
                log.warning("am start %s failed rc=%s %s", serial, rc, (err or out).strip()[:160])
            else:
                log.info("panel launched on %s", serial)
        except Exception as e:
            log.warning("panel launch error on %s: %s", serial, e)

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.debug("adbwatch tick failed", exc_info=True)
            self._stop.wait(self.interval)

    # ---------------------------------------------------------------- public
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="adb-reverse", daemon=True)
        self._thread.start()
        log.info("adb reverse watcher started (port=%d adb=%s)", self.port, self.adb)

    def stop(self):
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._thread = None
