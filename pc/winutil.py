# -*- coding: utf-8 -*-
"""Small Win32 helpers via ctypes (window enumeration / foreground activation / process lookup)."""
import ctypes
import ctypes.wintypes as wt
import os
import re

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wt.LPARAM]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetForegroundWindow.restype = wt.HWND
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetWindow.argtypes = [wt.HWND, ctypes.c_uint]
user32.GetWindow.restype = wt.HWND
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.c_void_p]
kernel32.Process32FirstW.restype = wt.BOOL
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.c_void_p]
kernel32.Process32NextW.restype = wt.BOOL
kernel32.GetCurrentThreadId.restype = wt.DWORD

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_QUERY_INFORMATION = 0x0400
TH32CS_SNAPPROCESS = 0x00000002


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


def _get_window_text(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _pid_of(hwnd):
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def get_process_exe(pid):
    """Full path of process image, or ''."""
    if not pid:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        h = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
        if not h:
            return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def list_windows(visible_only=True, titled_only=True):
    """Return list of dict(hwnd,pid,title,exe)."""
    out = []

    def cb(hwnd, lparam):
        try:
            if visible_only and not user32.IsWindowVisible(hwnd):
                return True
            title = _get_window_text(hwnd)
            if titled_only and not title.strip():
                return True
            pid = _pid_of(hwnd)
            exe = get_process_exe(pid)
            out.append({"hwnd": hwnd, "pid": pid, "title": title, "exe": exe})
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def exe_stem(path):
    if not path:
        return ""
    return os.path.splitext(os.path.basename(path))[0]


def list_processes():
    """Return list of (pid, exe_basename)."""
    res = []
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wt.HANDLE(-1).value:
        return res
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                res.append((pe.th32ProcessID, pe.szExeFile))
                if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        kernel32.CloseHandle(snap)
    return res


def process_running(exe_basename):
    if not exe_basename:
        return False
    # Accept either "app.exe" or "app"; compare against the stem (no extension).
    target = exe_stem(exe_basename).lower()
    for _pid, name in list_processes():
        if (name or "").lower() == target:
            return True
    return False


def _force_foreground(hwnd):
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_t = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid:
            attached_t = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            ok = user32.SetForegroundWindow(hwnd)
            if not ok:
                # Alt-key unlock trick
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                ok = user32.SetForegroundWindow(hwnd)
            return bool(ok) or user32.GetForegroundWindow() == hwnd
        finally:
            if attached_t:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        return False


def activate_windows_by_exe(exe_basename, prefer_title=None):
    """Bring visible top-level window(s) of the given exe to foreground. Returns number of candidate windows."""
    if not exe_basename:
        return 0
    target = exe_basename.lower()
    cands = []
    for w in list_windows(visible_only=True, titled_only=True):
        stem = exe_stem(w["exe"]).lower()
        if stem == target:
            cands.append(w)
    if not cands:
        # fallback: hidden/untitled windows of same process
        for w in list_windows(visible_only=False, titled_only=False):
            if exe_stem(w["exe"]).lower() == target:
                cands.append(w)
    if not cands:
        return 0
    if prefer_title:
        cands.sort(key=lambda w: (prefer_title.lower() not in (w["title"] or "").lower()))
    _force_foreground(cands[0]["hwnd"])
    return len(cands)


def activate_related_window(exe_basename):
    """Fallback for launcher/stub exes: find a visible window of the same app family.

    Example: the Start Menu shortcut for Logitech G HUB points to
    lghub_system_tray.exe, while the real visible UI window is owned by lghub.exe.
    """
    stem = exe_stem(exe_basename).lower()
    if not stem:
        return 0
    token = re.split(r"[_\-\\s.]+", stem)[0]
    if len(token) < 3:
        return 0
    cands = []
    for w in list_windows(visible_only=True, titled_only=True):
        s = exe_stem(w["exe"]).lower()
        if s and s != stem and (s.startswith(token) or token in s):
            cands.append(w)
    if not cands:
        return 0
    _force_foreground(cands[0]["hwnd"])
    return len(cands)


def activate_window_matching(substrings, exe_substrings=None):
    """Activate first visible window whose title contains any substring (or exe contains). Returns bool."""
    wins = list_windows()
    subs = [s.lower() for s in (substrings or []) if s]
    exes = [s.lower() for s in (exe_substrings or []) if s]
    for w in wins:
        t = (w["title"] or "").lower()
        e = os.path.basename(w["exe"] or "").lower()
        if any(s in t for s in subs) or any(s in e for s in exes):
            _force_foreground(w["hwnd"])
            return True
    return False


def get_foreground_info():
    """Return (exe_basename, title) of foreground window."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        title = _get_window_text(hwnd)
        exe = get_process_exe(_pid_of(hwnd))
        return exe_stem(exe), title
    except Exception:
        return "", ""


def activate_dsh_window():
    # DSH desktop is Electron: process name "DeepSeek Harness" / title "... — DeepSeek Harness"
    ok = activate_window_matching(["deepseek harness", "dsh"], ["deepseek harness", "deepseek-harness"])
    return ok
