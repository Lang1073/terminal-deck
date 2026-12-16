# -*- coding: utf-8 -*-
"""System metrics collector: CPU / RAM / GPU / network throughput / FPS (PresentMon).

Runs its own background threads and serves the latest snapshot from memory.
No third-party dependencies (ctypes + subprocess + nvidia-smi + PresentMon).
"""
import csv
import ctypes
import ctypes.wintypes as wt
import io
import json
import logging
import os
import subprocess
import threading
import time

import winutil

log = logging.getLogger("metrics")

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")
CREATE_NO_WINDOW = 0x08000000

import paths as _paths

DEFAULT_PRESENTMON = _paths.find_presentmon()
DEFAULT_NVIDIA_SMI = r"C:\Windows\System32\nvidia-smi.exe"


def _load_overrides():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------- CPU
class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]


def _ft(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _cpu_times():
    idle = FILETIME()
    kernel = FILETIME()
    user = FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    return _ft(idle), _ft(kernel), _ft(user)


def _cpu_freq_ghz():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            mhz, _ = winreg.QueryValueEx(k, "~MHz")
            if mhz:
                return round(float(mhz) / 1000.0, 1)
    except Exception:
        pass
    return 0.0


# ---------------------------------------------------------------- RAM
class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _ram():
    st = MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return {"pct": 0, "used_gb": 0.0, "total_gb": 0.0}
    total = st.ullTotalPhys
    avail = st.ullAvailPhys
    used = max(0, total - avail)
    if total <= 0:
        return {"pct": 0, "used_gb": 0.0, "total_gb": 0.0}
    return {
        "pct": int(round(used * 100.0 / total)),
        "used_gb": round(used / (1024 ** 3), 1),
        "total_gb": round(total / (1024 ** 3), 1),
    }


# ---------------------------------------------------------------- network (PDH)
class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [
            ("longValue", wt.LONG),
            ("doubleValue", ctypes.c_double),
            ("largeValue", ctypes.c_longlong),
            ("wide", ctypes.c_wchar_p),
        ]
    _anonymous_ = ("u",)
    _fields_ = [("CStatus", wt.DWORD), ("u", _U)]


class _PDH_ITEM(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


PDH_FMT_DOUBLE = 0x00000200  # PDH_FMT_LONG=0x100, PDH_FMT_DOUBLE=0x200, PDH_FMT_LARGE=0x400
PDH_MORE_DATA = 0x800007D2


class NetRateCounter:
    """Persistent PDH query over 'Network Interface(*)\\Bytes Received/Sent/sec'."""

    def __init__(self):
        self.ok = False
        self.q = None
        self.h_down = None
        self.h_up = None
        try:
            self.pdh = ctypes.WinDLL("pdh")
            self.pdh.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wt.HANDLE)]
            self.pdh.PdhOpenQueryW.restype = wt.DWORD
            self.pdh.PdhAddEnglishCounterW.argtypes = [wt.HANDLE, wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wt.HANDLE)]
            self.pdh.PdhAddEnglishCounterW.restype = wt.DWORD
            self.pdh.PdhCollectQueryData.argtypes = [wt.HANDLE]
            self.pdh.PdhCollectQueryData.restype = wt.DWORD
            self.pdh.PdhGetFormattedCounterArrayW.argtypes = [
                wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), ctypes.c_void_p
            ]
            self.pdh.PdhGetFormattedCounterArrayW.restype = wt.DWORD

            q = wt.HANDLE()
            if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
                raise RuntimeError("PdhOpenQuery failed")
            self.q = q
            hd = wt.HANDLE()
            hu = wt.HANDLE()
            s1 = self.pdh.PdhAddEnglishCounterW(q, r"\Network Interface(*)\Bytes Received/sec", 0, ctypes.byref(hd))
            s2 = self.pdh.PdhAddEnglishCounterW(q, r"\Network Interface(*)\Bytes Sent/sec", 0, ctypes.byref(hu))
            if s1 != 0 or s2 != 0:
                raise RuntimeError("PdhAddEnglishCounter failed %s %s" % (s1, s2))
            self.h_down, self.h_up = hd, hu
            self.pdh.PdhCollectQueryData(self.q)
            self.ok = True
        except Exception as e:
            log.warning("network counter unavailable: %s", e)
            self.ok = False

    def _read_one(self, h):
        if not h:
            return 0.0
        size = wt.DWORD(0)
        count = wt.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if r == PDH_MORE_DATA or (r == 0 and count.value > 0):
            if size.value <= 0 or count.value <= 0:
                return 0.0
            buf = ctypes.create_string_buffer(size.value)
            r2 = self.pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf)
            if r2 != 0:
                return 0.0
            arr = (_PDH_ITEM * count.value).from_buffer(buf)
            total = 0.0
            for i in range(count.value):
                it = arr[i]
                if it.FmtValue.CStatus == 0:
                    v = it.FmtValue.doubleValue
                    if v > 0 and v == v:  # ignore NaN / negative
                        total += v
            return total
        return 0.0

    def sample(self):
        """Returns (down_bytes_per_sec, up_bytes_per_sec)."""
        if not self.ok:
            return 0, 0
        try:
            self.pdh.PdhCollectQueryData(self.q)
            down = self._read_one(self.h_down)
            up = self._read_one(self.h_up)
            return int(down), int(up)
        except Exception:
            return 0, 0


# ---------------------------------------------------------------- GPU
def _query_gpu(exe):
    try:
        r = subprocess.run(
            [exe, "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=4, creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0:
            return None
        line = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        if not line:
            return None
        parts = [p.strip() for p in line[0].split(",")]
        if len(parts) < 4:
            return None
        pct = int(float(parts[0]))
        temp = int(float(parts[1]))
        used = float(parts[2])
        total = float(parts[3])
        return {
            "pct": pct,
            "temp": temp,
            "vram_used_gb": round(used / 1024.0, 1),
            "vram_total_gb": round(total / 1024.0, 1),
        }
    except Exception:
        return None


# ---------------------------------------------------------------- FPS (PresentMon)
class PresentMonError(RuntimeError):
    pass


FPS_HELPER_FILE = os.path.join(ROOT, "runtime", "fps.json")
FOREGROUND_FILE = os.path.join(ROOT, "runtime", "foreground.json")


def write_foreground_snapshot():
    """Write the current foreground window's exe name for fps_helper.py.

    fps_helper's worker runs as SYSTEM in session 0 and cannot call
    GetForegroundWindow() for the interactive desktop, while this daemon runs
    in the user's interactive session. The helper reads this file to know which
    process to report FPS for.
    """
    try:
        exe = winutil.get_foreground_info()[0] or ""
        os.makedirs(os.path.dirname(FOREGROUND_FILE), exist_ok=True)
        tmp = FOREGROUND_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "exe": exe}, f, ensure_ascii=False)
        os.replace(tmp, FOREGROUND_FILE)
    except Exception:
        pass


def decode_presentmon_output(raw):
    """Decode PresentMon stdout bytes (2.x = UTF-16LE with BOM, 1.x = UTF-8/ASCII)."""
    raw = raw or b""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff") or (len(raw) > 3 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00"):
        return raw.decode("utf-16", "replace").lstrip("\ufeff")
    return raw.decode("utf-8", "replace").lstrip("\ufeff")


def capture_presentmon(exe, duration=3.0):
    """Run a timed PresentMon capture and return parsed CSV text."""
    args = [exe, "--output_stdout", "--no_console_stats", "--stop_existing_session",
            "--timed", str(duration), "--terminate_after_timed"]
    r = subprocess.run(args, capture_output=True, timeout=duration + 25, creationflags=CREATE_NO_WINDOW)
    out = decode_presentmon_output(r.stdout or b"")
    err = (r.stderr or b"").decode("utf-8", "replace")
    if r.returncode != 0 or ("Application" not in out and "TimeInSeconds" not in out and "CPUStartTime" not in out):
        raise PresentMonError("PresentMon failed rc=%s %s %s" % (r.returncode, err.strip()[:160], out.strip()[:120]))
    return out


def _app_stem(path_or_name):
    """'C:\\\\x\\\\Game.exe' / 'Game.exe' / 'Game' -> 'Game'."""
    s = str(path_or_name or "").strip()
    s = os.path.basename(s.replace("\\", "/"))
    return os.path.splitext(s)[0].strip()


def _fps_from_frames(frames):
    """frames: list of (t_seconds, frame_time_ms). Returns (value, low1, avg) as ints."""
    frames = sorted(frames, key=lambda x: x[0])
    n = len(frames)
    t0, t1 = frames[0][0], frames[-1][0]
    span = t1 - t0
    if span <= 0:
        span = max(0.001, n * (sum(f[1] for f in frames) / n) / 1000.0)
    fps = n / span
    fts = sorted((f[1] for f in frames), reverse=True)
    k = max(1, int(round(n * 0.01)))
    slow_avg_ms = sum(fts[:k]) / k
    low1 = 1000.0 / slow_avg_ms if slow_avg_ms > 0 else 0.0
    mean_ms = sum(fts) / n
    avg = 1000.0 / mean_ms if mean_ms > 0 else 0.0
    return int(round(fps)), int(round(low1)), int(round(avg))


# If the matched app only has frames covering a tiny part of the window
# (user just switched to it right before capture ended), report 0 until the
# next full capture instead of showing a noisy number.
MIN_PREFER_SPAN = 0.8


def parse_presentmon_csv(text, prefer_app=None):
    """Parse PresentMon stdout CSV. Returns dict(value, low1, avg, app) with ints (0 if no frames).

    prefer_app: foreground window's process exe name (with or without .exe).
      - If its frames are present, compute FPS for that app only.
      - If the foreground app presents no D3D frames (editor, explorer, terminal...),
        return value/low1/avg = 0 with app = prefer_app.
      - If prefer_app is empty, fall back to the app with the most frames (old behavior).
    """
    lines = text.splitlines()
    header_idx = None
    for i, l in enumerate(lines[:40]):
        if "Application" in l and ("TimeInSeconds" in l or "TimeInMs" in l or "CPUStartTime" in l or "msBetweenPresents" in l or "MsBetweenPresents" in l):
            header_idx = i
            break
    if header_idx is None:
        raise PresentMonError("PresentMon CSV header not found")
    rows = list(csv.reader(io.StringIO("\n".join(lines[header_idx:]))))
    if not rows:
        raise PresentMonError("PresentMon empty CSV")
    header = [h.strip() for h in rows[0]]
    low = [h.lower() for h in header]

    def find(*names):
        for n in names:
            if n.lower() in low:
                return low.index(n.lower())
        return None

    i_app = find("Application")
    i_time = find("TimeInSeconds", "TimeInMs", "CPUStartTime", "CPUStartTimeInMs")
    i_frame = find("msBetweenPresents", "MsBetweenPresents")
    i_disp = find("msBetweenDisplayChange", "MsBetweenDisplayChange")
    if i_app is None or i_time is None or i_frame is None:
        raise PresentMonError("PresentMon CSV columns missing: %s" % header[:12])
    # PresentMon 2.x defaults to milliseconds (TimeInMs); 1.x/v1_metrics uses seconds.
    time_scale = 0.001 if "ms" in low[i_time] else 1.0

    apps = {}
    for row in rows[1:]:
        if len(row) <= max(i_app, i_time, i_frame):
            continue
        app = row[i_app].strip()
        if not app:
            continue
        try:
            t = float(row[i_time]) * time_scale
            ft = float(row[i_frame])
        except Exception:
            continue
        if ft <= 0 or ft > 10000:  # ignore garbage frame times (>10s)
            continue
        if i_disp is not None:
            try:
                if float(row[i_disp]) <= -1:
                    continue
            except Exception:
                pass
        apps.setdefault(app, []).append((t, ft))
    # ignore PresentMon itself
    for k in list(apps.keys()):
        if "presentmon" in os.path.basename(k).lower():
            del apps[k]
    if not apps:
        return {"value": 0, "low1": 0, "avg": 0, "app": _app_stem(prefer_app) if prefer_app else ""}

    if prefer_app:
        want = _app_stem(prefer_app).lower()
        keys = [k for k in apps.keys() if _app_stem(k).lower() == want]
        if keys:
            frames = []
            for k in keys:
                frames.extend(apps[k])
            frames.sort(key=lambda x: x[0])
            span = (frames[-1][0] - frames[0][0]) if len(frames) > 1 else 0.0
            if span >= MIN_PREFER_SPAN:
                value, low1, avg = _fps_from_frames(frames)
                return {
                    "value": value,
                    "low1": low1,
                    "avg": avg,
                    "app": _app_stem(keys[0]),
                }
        # Foreground app has no (or too few) rendered frames in this window.
        return {"value": 0, "low1": 0, "avg": 0, "app": _app_stem(prefer_app)}

    app, frames = max(apps.items(), key=lambda kv: len(kv[1]))
    value, low1, avg = _fps_from_frames(frames)
    return {
        "value": value,
        "low1": low1,
        "avg": avg,
        "app": _app_stem(app),
    }


class FpsCollector(threading.Thread):
    def __init__(self, pm_exe, duration=3.0):
        super().__init__(daemon=True, name="fps-collector")
        self.pm_exe = pm_exe
        self.duration = duration
        self._lock = threading.Lock()
        self._fps = {"value": 0, "low1": 0, "avg": 0, "app": ""}
        self._last_ok = 0.0
        self._stop = threading.Event()
        self.available = bool(pm_exe and os.path.isfile(pm_exe))

    def _read_helper(self):
        """Read runtime\\fps.json written by fps_helper.py (SYSTEM scheduled task)."""
        try:
            with open(FPS_HELPER_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            ts = float(d.get("ts") or 0)
            if time.time() - ts > 15:
                return None
            return {
                "value": int(d.get("value") or 0),
                "low1": int(d.get("low1") or 0),
                "avg": int(d.get("avg") or 0),
                "app": str(d.get("app") or ""),
            }
        except Exception:
            return None

    def snapshot(self):
        helper = self._read_helper()
        if helper is not None:
            d = helper
        else:
            with self._lock:
                d = dict(self._fps)
        # fallback: show the foreground app name when PresentMon has no data
        if not d.get("app"):
            exe, _title = winutil.get_foreground_info()
            d["app"] = exe or ""
        return d

    def _set(self, d):
        with self._lock:
            self._fps = d

    def run(self):
        if not self.available:
            log.warning("PresentMon not found: %s; FPS will stay 0", self.pm_exe)
            return
        backoff = 5.0
        warned = 0
        while not self._stop.is_set():
            # Prefer the external SYSTEM helper file; skip pointless ETW attempts.
            if self._read_helper() is not None:
                self._last_ok = time.time()
                backoff = 5.0
                warned = 0
                self._stop.wait(1.5)
                continue
            try:
                fg_exe = ""
                try:
                    fg_exe = winutil.get_foreground_info()[0] or ""
                except Exception:
                    fg_exe = ""
                text = capture_presentmon(self.pm_exe, self.duration)
                parsed = parse_presentmon_csv(text, fg_exe or None)
                self._set(parsed)
                self._last_ok = time.time()
                backoff = 1.0
                warned = 0
            except Exception as e:
                # Usually ETW access denied when daemon runs as a normal user:
                # PresentMon needs administrator privileges.
                warned += 1
                if warned <= 2 or warned % 20 == 0:
                    log.warning("FPS capture unavailable: %s", e)
                # keep stale values briefly, then zero
                with self._lock:
                    if time.time() - self._last_ok > 15:
                        self._fps = {"value": 0, "low1": 0, "avg": 0, "app": ""}
                backoff = min(120.0, max(backoff * 2, 30.0))
            self._stop.wait(backoff)

    def stop(self):
        self._stop.set()


# ---------------------------------------------------------------- main collector
class MetricsCollector(threading.Thread):
    def __init__(self, gpu_interval=2.0, net_interval=1.0):
        super().__init__(daemon=True, name="metrics-collector")
        self.cfg = _load_overrides()
        self.pm_exe = self.cfg.get("presentmon") or DEFAULT_PRESENTMON
        self.smi_exe = self.cfg.get("nvidia_smi") or DEFAULT_NVIDIA_SMI
        self.gpu_interval = gpu_interval
        self.net_interval = net_interval
        self._lock = threading.Lock()
        self._system = {
            "net_up": 0, "net_down": 0,
            "cpu": {"pct": 0, "temp": 0, "freq_ghz": _cpu_freq_ghz()},
            "gpu": {"pct": 0, "temp": 0, "vram_used_gb": 0.0, "vram_total_gb": 0.0},
            "ram": _ram(),
        }
        self._fps_collector = FpsCollector(self.pm_exe) if os.path.isfile(self.pm_exe) else None
        self._stop = threading.Event()
        self._cpu_prev = _cpu_times()
        self._net = NetRateCounter()

    def snapshot(self):
        with self._lock:
            system = dict(self._system)
            for k in ("cpu", "gpu", "ram"):
                system[k] = dict(system[k])
        fps = self._fps_collector.snapshot() if self._fps_collector else {
            "value": 0, "low1": 0, "avg": 0,
            "app": (winutil.get_foreground_info()[0] or ""),
        }
        fps["gpu_pct"] = system["gpu"]["pct"]
        return {"system": system, "fps": fps}

    def run(self):
        if self._fps_collector:
            self._fps_collector.start()
        last_gpu = 0.0
        last_net = 0.0
        gpu_fail_logged = 0
        while not self._stop.is_set():
            now = time.time()
            try:
                write_foreground_snapshot()
                # CPU
                t = _cpu_times()
                if t and self._cpu_prev:
                    idle_d = t[0] - self._cpu_prev[0]
                    kern_d = t[1] - self._cpu_prev[1]
                    user_d = t[2] - self._cpu_prev[2]
                    total = kern_d + user_d
                    if total > 0:
                        pct = int(round(100.0 * (1.0 - idle_d / total)))
                        pct = max(0, min(100, pct))
                        with self._lock:
                            self._system["cpu"]["pct"] = pct
                if t:
                    self._cpu_prev = t

                ram = _ram()
                with self._lock:
                    self._system["ram"] = ram

                if now - last_net >= self.net_interval:
                    last_net = now
                    down, up = self._net.sample()
                    with self._lock:
                        self._system["net_down"] = down
                        self._system["net_up"] = up

                if now - last_gpu >= self.gpu_interval:
                    last_gpu = now
                    gpu = _query_gpu(self.smi_exe)
                    if gpu:
                        with self._lock:
                            self._system["gpu"] = gpu
                    else:
                        gpu_fail_logged += 1
                        if gpu_fail_logged <= 2:
                            log.warning("nvidia-smi query failed (%s)", self.smi_exe)
            except Exception as e:
                log.exception("metrics loop error: %s", e)
            self._stop.wait(1.0)

    def stop(self):
        self._stop.set()
        if self._fps_collector:
            self._fps_collector.stop()
