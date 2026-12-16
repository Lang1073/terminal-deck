# -*- coding: utf-8 -*-
"""Phone system screenshot → PC inbox watcher.

Polls every attached Android device (USB / adb) for new screenshots taken with the
phone's own screenshot shortcut and copies them into the panel inbox as
`snap_*.png/.jpg`, which the DSH plugin turns into a draft attachment.

Optimizations for folders with thousands of screenshots (ColorOS):
- steady-state polling uses one `ls -1t <dir> | head -N` per screenshot folder
  (no per-file shell loop, no full `stat` over every file);
- first time a device is seen, existing screenshots are baselined into
  runtime/phone_shots.json (never uploaded);
- after saving into inbox the watcher immediately POSTs /photo to the DSH bridge
  so the attachment arrives without waiting for the plugin's inbox poll;
- original files on the phone are never modified or deleted.
"""
import glob
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.request

import paths

log = logging.getLogger("phone_shots")

ROOT = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(ROOT, "runtime")
STATE_PATH = os.path.join(RUNTIME, "phone_shots.json")
TMP_DIR = os.path.join(RUNTIME, "phone_shots_tmp")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
BRIDGE_PHOTO_URL = "http://127.0.0.1:8766/photo"

IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
LIST_LIMIT = 16
DEFAULT_DIRS = [
    "/sdcard/Pictures/Screenshots",
    "/sdcard/DCIM/Screenshots",
    "/sdcard/Screenshots",
    "/sdcard/Pictures/截屏",
    "/sdcard/Pictures/截图",
    "/sdcard/DCIM/截屏",
    "/sdcard/DCIM/截图",
]
DIR_HINTS = ("screenshot", "截屏", "截图", "screen_shot", "screencap")

# stat -c '%n|%s|%Y' one file per line
_STAT_LINE = re.compile(r"^(.*)\|(\d+)\|(\d+(?:\.\d+)?)$")


def parse_stat_lines(text):
    """Parse `stat -c '%n|%s|%Y'` output -> [{"name","size","mtime"}]."""
    out = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        m = _STAT_LINE.match(raw)
        if not m:
            continue
        name = m.group(1).rstrip("\r")
        try:
            size = int(m.group(2))
            mtime = float(m.group(3))
        except Exception:
            continue
        out.append({"name": name, "size": size, "mtime": mtime})
    return out


def _is_image(name):
    low = str(name or "").lower()
    if not low.endswith(IMG_EXT):
        return False
    if low.startswith("."):
        return False
    return True


class PhoneShotWatcher:
    def __init__(self, adb=None, inbox_dir=None, interval=0.5, server_port=None, tmp_dir=None):
        self.adb = adb or os.environ.get("TERMINAL_DECK_ADB") or paths.find_adb()
        self.inbox = inbox_dir
        self.interval = max(0.25, float(interval))
        self.server_port = server_port
        self.tmp_dir = tmp_dir
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._state = {"serials": {}}
        self._last_dir_scan = {}
        self._warned_missing = False
        self._load_state()

    # ------------------------------------------------------------ state
    def _load_state(self):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("serials"), dict):
                self._state = d
        except Exception:
            pass

    def _save_state(self):
        try:
            os.makedirs(RUNTIME, exist_ok=True)
            with self._lock:
                data = json.dumps(self._state, ensure_ascii=False)
            tmp = STATE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, STATE_PATH)
        except Exception as e:
            log.debug("save phone_shots state failed: %s", e)

    def _serial_state(self, serial):
        serials = self._state.setdefault("serials", {})
        st = serials.get(serial)
        if not isinstance(st, dict):
            return None
        if not isinstance(st.get("seen"), list):
            st["seen"] = []
        if not isinstance(st.get("dirs"), list):
            st["dirs"] = []
        return st

    # ------------------------------------------------------------ adb helpers
    def _env(self):
        env = os.environ.copy()
        try:
            tmp = self.tmp_dir or os.path.join(RUNTIME, "adb_tmp")
            os.makedirs(tmp, exist_ok=True)
            env["TEMP"] = tmp
            env["TMP"] = tmp
        except Exception:
            pass
        if self.server_port:
            env["ANDROID_ADB_SERVER_PORT"] = str(self.server_port)
        return env

    def _run(self, *args, timeout=8):
        try:
            r = subprocess.run([self.adb, *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout,
                               env=self._env(), creationflags=CREATE_NO_WINDOW,
                               stdin=subprocess.DEVNULL)
            return r.returncode, (r.stdout or ""), (r.stderr or "")
        except FileNotFoundError:
            if not self._warned_missing:
                log.warning("adb not found at %s; phone screenshot sync disabled", self.adb)
                self._warned_missing = True
            return -1, "", "adb not found"
        except subprocess.TimeoutExpired:
            return -2, "", "timeout"
        except Exception as e:
            return -3, "", str(e)

    def _devices(self):
        rc, out, _ = self._run("devices", timeout=6)
        if rc != 0:
            return []
        res = []
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1].strip() == "device":
                res.append(parts[0].strip())
        return res

    def _discover_dirs(self, serial, old_dirs):
        dirs = list(old_dirs) if old_dirs else []
        seen_low = set(d.lower() for d in dirs)
        for d in DEFAULT_DIRS:
            if d.lower() in seen_low:
                continue
            rc, out, _ = self._run("-s", serial, "shell", "test", "-d", d, timeout=5)
            if rc == 0:
                dirs.append(d)
                seen_low.add(d.lower())
        rc, out, _ = self._run(
            "-s", serial, "shell",
            "ls -d /sdcard/Pictures/* /sdcard/DCIM/* 2>/dev/null", timeout=6)
        if rc == 0:
            for line in out.splitlines():
                p = line.strip()
                if not p.startswith("/sdcard/"):
                    continue
                base = p.rstrip("/").rsplit("/", 1)[-1]
                low = base.lower()
                if any(h in low for h in DIR_HINTS) and p.lower() not in seen_low:
                    rc2, _, _ = self._run("-s", serial, "shell", "test", "-d", p, timeout=5)
                    if rc2 == 0:
                        dirs.append(p)
                        seen_low.add(p.lower())
        return dirs

    def _list_dir(self, serial, d):
        """Full listing via one stat call over the glob (baseline / migration only)."""
        cmd = ("stat -c '%%n|%%s|%%Y' '%s'/* 2>/dev/null" % d.replace("'", "'\\''"))
        rc, out, _ = self._run("-s", serial, "shell", cmd, timeout=12)
        if rc != 0:
            return []
        res = []
        for it in parse_stat_lines(out):
            nm = str(it["name"]).rsplit("/", 1)[-1]
            if _is_image(nm):
                res.append({"name": nm, "size": it["size"], "mtime": it["mtime"]})
        return res

    def _list_newest(self, serial, dirs, limit=LIST_LIMIT):
        """One adb shell call: newest `limit` entries per dir (steady state)."""
        if not dirs:
            return []
        parts = []
        for d in dirs:
            dq = d.replace("'", "'\\''")
            parts.append("ls -1t '%s' 2>/dev/null | head -%d" % (dq, limit))
        cmd = "; echo '@@'; ".join(parts)
        rc, out, _ = self._run("-s", serial, "shell", cmd, timeout=8)
        if rc != 0:
            return []
        segments = out.split("\n@@\n") if "\n@@\n" in out else out.split("@@")
        res = []
        seen_names = set()
        for idx, seg in enumerate(segments):
            if idx >= len(dirs):
                break
            d = dirs[idx]
            for raw in seg.splitlines():
                name = raw.strip()
                if not name or not _is_image(name) or name in seen_names:
                    continue
                seen_names.add(name)
                res.append((d, name))
        return res

    def _pull_to(self, serial, remote, dest_tmp):
        try:
            r = subprocess.run([self.adb, "-s", serial, "pull", remote, dest_tmp],
                               capture_output=True, timeout=20, env=self._env(), stdin=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW)
            return r.returncode == 0 and os.path.isfile(dest_tmp) and os.path.getsize(dest_tmp) > 0
        except Exception as e:
            log.debug("adb pull %s failed: %s", remote, e)
            return False

    def _dest_name(self, name):
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg"):
            ext = ".png"
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = "snap_%s" % stamp
        path = os.path.join(self.inbox, base + ext)
        n = 1
        while os.path.exists(path):
            path = os.path.join(self.inbox, "%s_%d%s" % (base, n, ext))
            n += 1
        return path

    def _validate_file(self, path):
        try:
            size = os.path.getsize(path)
            if not os.path.isfile(path) or size < 100:
                return False
            with open(path, "rb") as f:
                head = f.read(16)
                if head.startswith(b"\x89PNG\r\n\x1a\n"):
                    f.seek(max(0, size - 64))
                    tail = f.read(64)
                    return b"IEND" in tail
                if head.startswith(b"\xff\xd8\xff"):
                    f.seek(max(0, size - 65536))
                    tail = f.read(65536)
                    return b"\xff\xd9" in tail
                if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                    return True
            return False
        except Exception:
            return False

    def _notify_plugin(self, path):
        """Best effort: ask the DSH bridge to queue the photo immediately."""
        try:
            body = json.dumps({"path": path}).encode("utf-8")
            rq = urllib.request.Request(BRIDGE_PHOTO_URL, data=body, method="POST",
                                        headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(rq, timeout=0.7) as resp:
                resp.read(200)
        except Exception:
            pass

    # ------------------------------------------------------------ main loop
    def start(self):
        os.makedirs(RUNTIME, exist_ok=True)
        self._thread = threading.Thread(target=self._loop, daemon=True, name="phone-shots")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self.tick()
            except Exception as e:
                log.exception("phone shots tick error: %s", e)
            dt = self.interval - (time.time() - t0)
            if dt > 0:
                self._stop.wait(dt)

    def _pull_and_move(self, serial, d, name, seen_set, st):
        remote = d.rstrip("/") + "/" + name
        os.makedirs(TMP_DIR, exist_ok=True)
        ext = os.path.splitext(name)[1].lower() or ".png"
        tmp_path = os.path.join(TMP_DIR, "pull_%d_%d%s" % (int(time.time() * 1000), threading.get_ident() % 100000, ext))
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        if not self._pull_to(serial, remote, tmp_path):
            log.debug("phone screenshot pull failed: %s %s", serial, remote)
            return False
        if not self._validate_file(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            log.debug("phone screenshot incomplete/invalid: %s %s", serial, name)
            return False
        dest = self._dest_name(name)
        try:
            os.replace(tmp_path, dest)
        except Exception as e:
            log.warning("phone screenshot move failed: %s", e)
            return False
        seen_set.add(name)
        st["seen"].append(name)
        log.info("phone screenshot synced: serial=%s file=%s -> %s (%d bytes)",
                 serial, name, dest, os.path.getsize(dest))
        self._notify_plugin(dest)
        return True

    def tick(self):
        if not self.inbox:
            return
        devices = self._devices()
        if not devices:
            return
        os.makedirs(self.inbox, exist_ok=True)
        now = time.time()
        for serial in devices:
            changed = False
            st = self._serial_state(serial)
            if st is None:
                dirs = self._discover_dirs(serial, [])
                # 只关心新截图：把当前目录里最新的若干项记为已见即可，
                # 不遍历/不补传历史截图。
                seen = [nm for _d, nm in self._list_newest(serial, dirs, limit=48)]
                st = {"seen": seen, "dirs": dirs, "baselined_at": now}
                self._state.setdefault("serials", {})[serial] = st
                self._last_dir_scan[serial] = now
                self._save_state()
                log.info("phone shots baseline serial=%s dirs=%s files=%d", serial, dirs, len(seen))
                continue
            # 目录一旦发现就不再重复扫描；还没找到截图目录时才定期探测
            cur_dirs = st.get("dirs") or []
            scan_gap = 2 if not cur_dirs else 10 ** 9
            if now - self._last_dir_scan.get(serial, 0) > scan_gap:
                self._last_dir_scan[serial] = now
                dirs = self._discover_dirs(serial, cur_dirs)
                if dirs != cur_dirs:
                    st["dirs"] = dirs
                    changed = True
            dirs = st.get("dirs") or []
            seen_set = set(st.get("seen") or [])
            found = []
            for d, nm in self._list_newest(serial, dirs):
                if nm in seen_set:
                    continue
                if any(x[1] == nm for x in found):
                    continue
                found.append((d, nm))
            for d, nm in found:
                if self._pull_and_move(serial, d, nm, seen_set, st):
                    changed = True
            if changed:
                self._save_state()

    # ------------------------------------------------------------ debug/info
    def status(self):
        with self._lock:
            serials = self._state.get("serials") or {}
            return {
                "serials": {k: {"seen": len((v or {}).get("seen") or []),
                                "dirs": (v or {}).get("dirs") or []}
                            for k, v in serials.items()},
                "inbox": self.inbox,
            }
