# -*- coding: utf-8 -*-
"""FPS helper for the Terminal Deck.

Run by the SYSTEM scheduled task `TerminalDeckFpsHelper` (see install_fps_task.ps1).
Why: on this Windows build the user-session Task Scheduler daemon cannot start a
PresentMon ETW trace session ("access denied"). A SYSTEM process can, but the
SYSTEM task itself runs in session 0 where PresentMon cannot create its hotkey
window. So the task (session 0, SYSTEM) spawns a worker of this same script into
the active console session (session 1) using winlogon's SYSTEM token, with the
default interactive desktop. The worker runs PresentMon in a loop and writes
<pc>/runtime/fps.json; metrics.FpsCollector.snapshot() reads it when fresh.

fps.json: {"ts": <unix time>, "value": int, "low1": int, "avg": int, "app": str}
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import metrics  # noqa: E402
import winutil  # noqa: E402

RUNTIME = os.path.join(ROOT, "runtime")
PM = os.path.join(ROOT, "bin", "PresentMon.exe")
OUT = os.path.join(RUNTIME, "fps.json")
LOG = os.path.join(RUNTIME, "fps_helper.log")
PID_FILE = os.path.join(RUNTIME, "fps_worker.pid")
SESSION = "TerminalDeckFPS"
DURATION = 3.0
CREATE_NO_WINDOW = 0x08000000


def log(msg):
    try:
        os.makedirs(RUNTIME, exist_ok=True)
        if os.path.isfile(LOG) and os.path.getsize(LOG) > 512 * 1024:
            try:
                os.replace(LOG, LOG + ".old")
            except Exception:
                pass
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def write_result(res):
    data = {
        "ts": time.time(),
        "value": int(res.get("value") or 0),
        "low1": int(res.get("low1") or 0),
        "avg": int(res.get("avg") or 0),
        "app": str(res.get("app") or ""),
    }
    os.makedirs(RUNTIME, exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, OUT)


# ------------------------------------------------------------------ session 0 -> session 1 spawn
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_DUPLICATE = 0x0002
TOKEN_QUERY = 0x0008
TOKEN_ASSIGN_PRIMARY = 0x0001
MAXIMUM_ALLOWED = 0x02000000
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
LOGON_WITH_PROFILE = 1
CREATE_UNICODE_ENVIRONMENT = 0x00000400


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", wt.LONG),
        ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wt.HANDLE),
        ("hStdOutput", wt.HANDLE),
        ("hStdError", wt.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wt.HANDLE),
        ("hThread", wt.HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


_k32.WTSGetActiveConsoleSessionId.restype = wt.DWORD
_k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
_k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32FirstW.restype = wt.BOOL
_k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32NextW.restype = wt.BOOL
_k32.ProcessIdToSessionId.argtypes = [wt.DWORD, ctypes.POINTER(wt.DWORD)]
_k32.ProcessIdToSessionId.restype = wt.BOOL
_k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_k32.OpenProcess.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL
_k32.GetCurrentProcessId.restype = wt.DWORD
_k32.ProcessIdToSessionId.argtypes = [wt.DWORD, ctypes.POINTER(wt.DWORD)]
_adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_adv.OpenProcessToken.restype = wt.BOOL
_adv.DuplicateTokenEx.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_adv.DuplicateTokenEx.restype = wt.BOOL
_adv.CreateProcessWithTokenW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.c_void_p,
    wt.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
]
_adv.CreateProcessWithTokenW.restype = wt.BOOL


def current_session():
    try:
        sess = wt.DWORD(0)
        if _k32.ProcessIdToSessionId(_k32.GetCurrentProcessId(), ctypes.byref(sess)):
            return int(sess.value)
    except Exception:
        pass
    return -1


def _find_system_process_in_session(session_id, names=("winlogon.exe", "services.exe", "lsass.exe")):
    """Find a SYSTEM process token source running in the target session."""
    for want in names:
        snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap in (None, 0) or snap == ctypes.c_void_p(-1).value:
            return 0
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = _k32.Process32FirstW(snap, ctypes.byref(pe))
            while ok:
                if pe.szExeFile.lower() == want:
                    sid = wt.DWORD(0)
                    if _k32.ProcessIdToSessionId(pe.th32ProcessID, ctypes.byref(sid)) and int(sid.value) == int(session_id):
                        return int(pe.th32ProcessID)
                ok = _k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            _k32.CloseHandle(snap)
    return 0


def spawn_worker_in_user_session():
    """Called from session 0 (SYSTEM task): start fps_helper.py --worker in session 1."""
    session_id = int(_k32.WTSGetActiveConsoleSessionId())
    log("spawn: active console session=%s current=%s" % (session_id, current_session()))
    if session_id in (-1, 0xFFFFFFFF, 0):
        log("spawn: no active console session")
        return False
    source = _find_system_process_in_session(session_id)
    if not source:
        log("spawn: no SYSTEM process found in session %s" % session_id)
        return False
    hp = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, source)
    if not hp:
        log("spawn: OpenProcess(%s) failed err=%s" % (source, ctypes.get_last_error()))
        return False
    htok = wt.HANDLE()
    if not _adv.OpenProcessToken(hp, TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY, ctypes.byref(htok)):
        err = ctypes.get_last_error()
        _k32.CloseHandle(hp)
        log("spawn: OpenProcessToken failed err=%s" % err)
        return False
    hdup = wt.HANDLE()
    if not _adv.DuplicateTokenEx(htok, MAXIMUM_ALLOWED, None, SECURITY_IMPERSONATION, TOKEN_PRIMARY, ctypes.byref(hdup)):
        err = ctypes.get_last_error()
        _k32.CloseHandle(htok)
        _k32.CloseHandle(hp)
        log("spawn: DuplicateTokenEx failed err=%s" % err)
        return False
    _k32.CloseHandle(htok)
    _k32.CloseHandle(hp)

    exe = sys.executable
    cmdline = '"%s" "%s" --worker' % (exe, os.path.abspath(__file__))
    cmdbuf = ctypes.create_unicode_buffer(cmdline)
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.lpDesktop = "WinSta0\\Default"
    pi = PROCESS_INFORMATION()
    ok = _adv.CreateProcessWithTokenW(
        hdup, LOGON_WITH_PROFILE, None, cmdbuf,
        CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, None, ROOT,
        ctypes.byref(si), ctypes.byref(pi),
    )
    err = ctypes.get_last_error()
    _k32.CloseHandle(hdup)
    if not ok:
        log("spawn: CreateProcessWithTokenW failed err=%s" % err)
        return False
    log("spawn: worker started pid=%s session=%s" % (pi.dwProcessId, session_id))
    try:
        _k32.CloseHandle(pi.hThread)
        _k32.CloseHandle(pi.hProcess)
    except Exception:
        pass
    return True


# ------------------------------------------------------------------ worker loop
def capture_once():
    args = [PM, "--output_stdout", "--no_console_stats",
            "--session_name", SESSION, "--stop_existing_session",
            "--timed", str(DURATION), "--terminate_after_timed"]
    r = subprocess.run(args, capture_output=True, timeout=DURATION + 20,
                       creationflags=CREATE_NO_WINDOW)
    text = metrics.decode_presentmon_output(r.stdout or b"")
    err = (r.stderr or b"").decode("utf-8", "replace")
    if r.returncode != 0 or "Application" not in text:
        raise RuntimeError("PresentMon rc=%s %s" % (r.returncode, err.strip()[:200]))
    # Prefer the foreground window's process as of capture end.
    # Worker runs as SYSTEM in session 0, where GetForegroundWindow() sees
    # nothing, so the daemon (interactive session) publishes it to
    # runtime/foreground.json. Fall back to the direct call, then to
    # "app with most frames" (old behavior) when nothing is available.
    fg_exe = foreground_exe()
    return metrics.parse_presentmon_csv(text, fg_exe or None)


def foreground_exe():
    """Current foreground window exe stem, or '' if unknown."""
    try:
        with open(metrics.FOREGROUND_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        ts = float(d.get("ts") or 0)
        exe = str(d.get("exe") or "")
        if exe and (time.time() - ts) <= 5.0:
            return exe
    except Exception:
        pass
    try:
        return winutil.get_foreground_info()[0] or ""
    except Exception:
        return ""


def _pid_alive(pid):
    try:
        pid = int(pid)
    except Exception:
        return False
    if pid <= 0:
        return False
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False
    _k32.CloseHandle(h)
    return True


def _existing_worker():
    try:
        with open(PID_FILE, "r", encoding="utf-8") as f:
            pid = f.read().strip()
        return _pid_alive(pid)
    except Exception:
        return False


def worker_main():
    if not os.path.isfile(PM):
        log("PresentMon not found: %s" % PM)
        return 1
    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass
    last_warn = 0.0
    last_app = ""
    log("worker start pid=%s session=%s user=%s" % (os.getpid(), current_session(), os.environ.get("USERNAME", "?")))
    while True:
        try:
            res = capture_once()
            app = str(res.get("app") or "")
            if not app and last_app:
                # frontmost exe unavailable this round: keep showing last known app
                res["app"] = last_app
            elif app:
                last_app = app
            write_result(res)
        except Exception as e:
            now = time.time()
            if now - last_warn > 60:
                log("capture failed: %s" % e)
                last_warn = now
            try:
                write_result({"value": 0, "low1": 0, "avg": 0, "app": ""})
            except Exception:
                pass
            time.sleep(2.0)


def main():
    if "--worker" in sys.argv[1:]:
        return worker_main()
    if current_session() == 0:
        if _existing_worker():
            log("spawn: worker already running")
            return 0
        ok = spawn_worker_in_user_session()
        return 0 if ok else 1
    # Launched directly in an interactive session: just run the worker loop.
    return worker_main()


if __name__ == "__main__":
    sys.exit(main() or 0)
