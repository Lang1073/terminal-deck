#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""终端面板 · 电脑端通知/窗口适配模块（E 实现，pc/notifications.py）

只做三件事：
  1. Steam 消息弹窗 -> 20 秒 popup（"谁谁谁：什么什么什么"）
  2. 微信 / QQ 的语音/视频通话窗口 -> call 卡片（无超时，跟窗口存在而存在）
  3. 可选：把 DSH 事件（waiting/completed/resolve）转成同样格式的 20 秒 popup
不做 Windows toast，不做微信/QQ 普通文字消息。

===============================================================================
对主线程（daemon.py）暴露的接口
===============================================================================
    from notifications import Notifier

    events = []
    notifier = Notifier(event_cb=events.append, dry_run=False)
    notifier.start()                 # 后台线程每 0.5s 轮询；也可不 start()，由 daemon 每秒调用 tick()

    # GET /state 组装时：
    "popup": notifier.state_popup(),  # dict | None（契约字段，bar_pct 每次取时按当前时间计算）
    "call":  notifier.state_call(),   # dict | None
    # 别名：notifier.popup_for_state() / notifier.call_for_state()

    # POST /cmd 分发时（对通知相关 type 调用；返回 dict {"ok": bool, ...}）：
    notifier.handle_cmd(cmd)
      - popup_click    {"type":"popup_click","id":"p1"}    激活对应窗口并撤掉弹窗，不进消息列表
      - msg_click      {"type":"msg_click","id":"..."}     消息列表条目点击（见下“消息 id 约定”）
      - call_click     {"type":"call_click","id":"c1"}     激活电脑通话窗口
      - call_answer    {"type":"call_answer","id":"c1"}    UI Automation 点击“接听”
      - call_hangup    {"type":"call_hangup","id":"c1"}    UI Automation 点击“挂断/拒绝”
      - 其他 type：返回 {"ok":False,"handled":False,"msg":"notifications 不处理该命令"}，
        daemon 据此继续路由给别的模块（通知负责的 type 一定带 "handled": True）。
    返回示例：{"ok":True,"handled":True} / {"ok":False,"handled":True,"msg":"..."}

    # DSH（可选辅助；daemon 自己处理 DSH 通知也完全可以，规则见 CONTRACT.md）：
    notifier.ingest_dsh({"type":"dsh","event":"waiting","sessionId":"s1","sessionTitle":"...","text":""})
    notifier.ingest_dsh({"type":"dsh_resolve","sessionId":"s1"})     # 或 notifier.resolve_dsh("s1")
      事件 waiting   -> text 默认 "DSH 正在等待你的回应/确认"
      事件 completed -> text 默认 "对话请求已完成 · 点击查看"
      同 session 已有 popup 时原地更新（completed 会替换 waiting 的文字），不重复排队。

    notifier.close()                 # 退出时停止线程并关闭 UIA 辅助进程

初始化参数（全部可选）：
    Notifier(event_cb=None, *,
             poll_interval=None,      # 默认 0.5s（rules.poll_interval）
             popup_ttl_ms=None,       # 默认 20000
             rules=None, rules_path=None,   # 覆盖/替换 notify_helpers/notify_rules.json
             dry_run=False,           # True 时 call_answer/call_hangup 只探测按钮、不真正 Invoke
             enable_steam=True, enable_calls=True,
             window_provider=None,    # 测试注入：() -> list[WinInfo]；默认 scan_windows
             uia=None,                # 测试注入：UiaBridge/FakeUia（.tree/.invoke/.close）
             activator=None,          # 测试注入：(hwnd)->bool；默认 activate_window
             clock_ms=None,           # 测试注入：()->epoch_ms
             debug=False)

生命周期（daemon 需要把事件落进自己的 msg 列表）：
    event_cb(event: dict)  ← 在轮询线程/调用线程里触发，不要在回调里阻塞太久
      {"type":"popup_new",     "popup":{...}}          新 popup 入队（可选通知）
      {"type":"popup_updated", "popup":{...}}          DSH 同会话更新（可选通知）
      {"type":"popup_expired", "popup":{...}}          ★ 20 秒内没点 → daemon 把该条加入 msg.items（未读+1，
                                                        保留 24h；建议直接用 popup["id"] 或记下 source/text）
      {"type":"popup_clicked", "popup":{...}}          手机点了弹窗 → 不进消息列表
      {"type":"popup_resolved","popup":{...},"reason": "handled"|"replaced"|"dsh_resolved"}
                                                      电脑上处理了/替换/DSH 会话被选中 → 不进列表；
                                                      若该条已在 msg.items 里，daemon 应把它移除
      {"type":"call_changed",  "call":{...}|None,"old":...}  通话弹窗出现/内容变化/消失
      {"type":"dsh_click",     "sessionId":"...","id":"p1"}  手机点 DSH popup（或列表项）时的事件，
                                                       daemon 可用来激活对应 DSH 窗口；不处理也不影响 ok=True
    注意：事件在锁外分发；`popup_new` 等事件里的 popup 是快照副本。

消息 id 约定（重要）：
    - popup["id"]（"p1"…）与 call["id"]（"c1"…）由本模块生成、递增、进程内唯一。
    - 20 秒过期后，本模块会记住 popup id → 来源窗口 24 小时（_origins）。daemon 的 msg.items
      若直接沿用 popup["id"]，则 msg_click 调 handle_cmd 时本模块能识别并激活 Steam 窗口（DSH 走事件）。
    - 如果 daemon 给消息另起了 id，请把 msg_click 命令扩展成
          {"type":"msg_click","id":"m1","source":"STEAM","hwnd":123} 或 {"source":"STEAM"}
      本模块会激活传入 hwnd，否则回退激活 Steam 主窗口；DSH 条目传 source:"DSH" 会转发 dsh_click 事件。
      没有 source 且 id 未知 → {"ok":False,"handled":False}，daemon 自行处理。

数据格式（与 CONTRACT.md /state 一致）：
    popup: {"id","kind":"notify","source":"STEAM"|"DSH","tag":"STEAM"|"DSH","title":"",
            "text":"谁谁谁：什么什么什么","created_ms","expires_ms","bar_pct"}
    call : {"id","source":"WECHAT"|"QQ","kind":"voice"|"video","tag":"WECHAT · 语音通话",
            "name":"张三","sub":"邀请你语音通话…","state":"ringing"|"active"}
    - bar_pct = 剩余时间百分比（100→0，四舍五入），每次 state_popup() 时现算。
    - 多个 popup 同时存在时按 FIFO 排队，/state 只暴露队首（同一时刻只显示一张卡片）。
    - call 不进入消息列表；电脑通话窗口消失即 call=None。

“在电脑上处理了”的近似判定（Steam popup）：
    - 窗口变成前台（出现后曾被观察到非前台，之后变成前台）→ 判定用户操作了它 → 撤掉，不进列表；
    - 通知窗口消失：若消失时前景是 Steam 窗口（例如点击 toast 打开了 Steam 聊天/主窗口）→ 撤掉；
      否则（多半是 Steam toast 自己超时隐藏）→ 手机弹窗继续保留到 20 秒，过期后进消息列表。
      想改成“窗口一消失就算已处理”→ 把 notify_rules.json 的 steam.disappear_resolves 设为 true。
    - 误差：WS_EX_NOACTIVATE 的通知窗被鼠标点击未必变成前台；我们仅靠窗口/前景近似判断。
    - 重复消息抑制：同一窗口同一指纹只弹一次；窗口一直存在时不反复弹；过期后若窗口还在也不再弹。
    - 点击 popup：优先把该通知窗口调前台，随后尽量把 Steam 主窗口（聊天所在）也调到前台。
      通知窗口已消失时直接激活 Steam 主窗口。

微信 / QQ 通话检测：
    - 只按“窗口 exe + 标题关键词 / UI Automation 文本”判定（rules.call），不会发消息、不读聊天记录。
    - 普通文字聊天窗口不会通过（需要标题/文本里出现语音/视频/来电/邀请/接听/挂断等强特征）。
    - 对方名字：先从 UI Automation 文本/标题里用 name_patterns 提取；提不到用标题去掉“语音通话”等
      后的剩余；再不行从短文本里猜一个；都不行则 "未知联系人"。
    - 按钮点击：UIA 找“接听/挂断/拒绝…”且支持 InvokePattern 的按钮并 Invoke；本机版本若不暴露 UIA，
      call_answer/call_hangup 会返回 ok:false 并带 msg（此时只能 call_click 调前台让用户手动点）。

依赖与降级：
    - 只用 Python 标准库 + ctypes；UIA 通过 notify_helpers/UiaHelper.exe（C#，csc 编译）持久 stdin/stdout 服务。
    - UiaHelper.exe 缺失时会尝试调用 .NET csc 自动编译；失败/被杀则 UIA 功能降级为标题启发式，
      不抛异常。Windows 10/11 自带 .NET Framework 4.x + UIAutomationClient 即可。
    - 不修改 Steam/微信/QQ 配置，不杀进程，不发送消息；激活窗口使用 Win32 前台 API（含 Alt 键解除前台锁）。

命令行自检/探测（只读，dry_run）：
    python notifications.py probe [--uia] [--all]      列出可见窗口（含候选分类；--uia 打印 UIA 文本摘要）
    python notifications.py dump <hwnd> [depth] [nodes] 打印某窗口 UIA 树
    python notifications.py invoke <hwnd> <名字1,名字2,...> [--do]  默认干跑；--do 才真正点按钮
    python notifications.py watch [seconds]              dry_run 模式运行 Notifier 并打印状态变化
    python notifications.py build-helper                重新编译 UiaHelper.exe
    python notifications.py selftest                     运行 notifications_selftest.py
"""

from __future__ import annotations

import copy
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
_log = logging.getLogger("notify")
HELPERS_DIR = os.path.join(HERE, "notify_helpers")
DEFAULT_RULES_PATH = os.path.join(HELPERS_DIR, "notify_rules.json")
HELPER_EXE = os.path.join(HELPERS_DIR, "UiaHelper.exe")
HELPER_SRC = os.path.join(HELPERS_DIR, "UiaHelper.cs")

CREATE_NO_WINDOW = 0x08000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Make this process DPI-aware so EnumWindows/GetWindowRect coordinates match
# physical pixels (ImageGrab / OCR screenshots). Without this, on a 150% scaled
# display window rects are in logical px while screen captures are physical px.
# Use per-monitor awareness so a secondary monitor with a different scaling
# factor also reports true physical pixel coordinates (mixed-DPI desktops).
try:
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

# ---------------------------------------------------------------------------
# 默认匹配规则（可被 notify_rules.json 深度覆盖）
# ---------------------------------------------------------------------------
DEFAULT_RULES: Dict[str, Any] = {
    "poll_interval": 0.5,
    "popup_ttl_ms": 20000,
    "steam": {
        "exe": ["steam.exe", "steamwebhelper.exe"],
        "include_classes": ["SteamNotifyWindow", "Steam_NotifyWindow"],
        "exclude_classes": ["GameOverlayUI", "SDL_app", "Steam"],
        "exclude_titles": ["Steam", "好友列表", "设置", "Steam 设置", "Steam Settings"],
        "min_width": 140,
        "min_height": 40,
        "max_width": 640,
        "max_height": 320,
        "title_patterns": [r"^(?P<sender>[^:：]{1,40})[:：]\s*(?P<text>.+)$"],
        "noise_names": [
            "Steam", "好友", "通知", "Steam 通知", "最小化", "最大化", "关闭", "设置",
            "更多", "好友列表", "聊天", "×", "X", "关闭窗口", "Steam 聊天", "Minimize", "Close",
        ],
        "uia_ttl_ms": 600,
        "disappear_resolves": False,
    },
    "call": {
        "small_min_width": 120,
        "small_min_height": 90,
        "main_min_width": 800,
        "main_min_height": 500,
        "miss_ticks": 1,
        "title_keywords": ["语音通话", "视频通话", "来电", "邀请你", "正在呼叫", "等待接听", "通话中"],
        "noise_names": [
            "微信", "WeChat", "Weixin", "QQ", "语音通话", "视频通话", "来电", "接听", "挂断", "拒绝",
            "取消", "接听通话", "挂断电话", "结束通话", "静音", "取消静音", "扬声器", "麦克风",
            "摄像头", "开启摄像头", "关闭摄像头", "屏幕共享", "共享屏幕", "最小化", "最大化", "关闭",
            "通话", "正在呼叫", "等待接听", "通话中", "正在通话", "邀请你语音通话", "邀请你视频通话",
            "免提", "更多", "设置",
        ],
        "generic_titles": ["微信", "Weixin", "WeChat", "QQ", "QQ主面板", "设置", "图片", "朋友圈", "聊天"],
        "sources": {
            "WECHAT": {
                "exe": ["weixin.exe", "wechat.exe"],
                "exclude_classes": [
                    "Base_PowerMessageWindow", "Qt51514WxTrayIconMessageWindowClass", "IME", "MSCTFIME UI",
                    "SoPY_Status", "SoPY_Hint", "SoPY_UI", "Sogou_TSF_UI", "Chrome_SystemMessageWindow",
                    "DisplayICC_SystemMessageWindow", "Tooltips_class32", "SysShadow",
                ],
                "exclude_titles": ["设置", "图片", "朋友圈", "收藏", "聊天文件"],
                "main_titles": ["微信", "Weixin", "WeChat"],
                "title_keywords": ["语音通话", "视频通话", "来电", "邀请你", "正在呼叫", "等待接听", "通话中"],
            },
            "QQ": {
                "exe": ["qq.exe"],
                "exclude_classes": ["IME", "MSCTFIME UI", "Tooltips_class32", "SysShadow"],
                "exclude_titles": ["设置", "QQ设置"],
                "main_titles": ["QQ", "QQ主面板"],
                "title_keywords": ["语音通话", "视频通话", "来电", "邀请你", "正在呼叫", "等待接听", "通话中"],
            },
        },
        "uia_ttl_ms": 700,
        "button_answer": ["接听", "接听通话", "接受", "Answer", "Accept"],
        "button_hangup": ["挂断", "拒绝", "挂断电话", "结束通话", "Decline", "Hang up", "Hangup"],
        "name_patterns": [
            r"^(?P<name>.{1,24}?)\s*邀请你\s*(?P<kind>语音|视频)通话",
            r"^与\s*(?P<name>.{1,24}?)\s*(?P<kind>语音|视频)通话",
            r"^(?P<name>.{1,24}?)\s*的\s*(?P<kind>语音|视频)通话",
            r"^(?P<name>.{1,24}?)\s*[-–—·]\s*(?P<kind>语音|视频)通话",
            r"^(?P<kind>语音|视频)通话\s*[-–—·:：]\s*(?P<name>.{1,24})$",
        ],
    },
}

ORIGIN_RETENTION_MS = 24 * 3600 * 1000
MAX_QUEUE = 32


# ---------------------------------------------------------------------------
# Win32 窗口层（ctypes）
# ---------------------------------------------------------------------------
@dataclass
class WinInfo:
    hwnd: int
    pid: int = 0
    exe: str = ""
    cls: str = ""
    title: str = ""
    rect: Tuple[int, int, int, int] = (0, 0, 0, 0)
    visible: bool = True
    enabled: bool = True
    minimized: bool = False
    foreground: bool = False
    cloaked: bool = False

    @property
    def width(self) -> int:
        return max(0, int(self.rect[2]) - int(self.rect[0]))

    @property
    def height(self) -> int:
        return max(0, int(self.rect[3]) - int(self.rect[1]))

    @property
    def area(self) -> int:
        return self.width * self.height


_WIN_DLLS_READY = False
_user32 = None
_kernel32 = None
_dwmapi = None
_WNDENUMPROC = None


def _init_win32() -> None:
    global _WIN_DLLS_READY, _user32, _kernel32, _dwmapi, _WNDENUMPROC
    if _WIN_DLLS_READY or os.name != "nt":
        return
    try:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            _dwmapi = ctypes.WinDLL("dwmapi")
        except OSError:
            _dwmapi = None

        u = _user32
        k = _kernel32
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        u.IsWindow.argtypes = [wt.HWND]
        u.IsWindow.restype = wt.BOOL
        u.IsWindowVisible.argtypes = [wt.HWND]
        u.IsWindowVisible.restype = wt.BOOL
        u.IsWindowEnabled.argtypes = [wt.HWND]
        u.IsWindowEnabled.restype = wt.BOOL
        u.IsIconic.argtypes = [wt.HWND]
        u.IsIconic.restype = wt.BOOL
        u.GetWindowTextLengthW.argtypes = [wt.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.GetWindowRect.restype = wt.BOOL
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.ShowWindow.restype = wt.BOOL
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.SetForegroundWindow.restype = wt.BOOL
        u.BringWindowToTop.argtypes = [wt.HWND]
        u.BringWindowToTop.restype = wt.BOOL
        u.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
        u.AttachThreadInput.restype = wt.BOOL
        u.SwitchToThisWindow.argtypes = [wt.HWND, wt.BOOL]
        u.SetFocus.argtypes = [wt.HWND]
        u.SetFocus.restype = wt.HWND
        u.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_void_p]
        u.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
        u.EnumWindows.restype = wt.BOOL

        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.QueryFullProcessImageNameW.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.CloseHandle.restype = wt.BOOL
        k.GetCurrentThreadId.restype = wt.DWORD

        if _dwmapi is not None:
            _dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
            _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

        _WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        _WIN_DLLS_READY = True
    except Exception:
        _WIN_DLLS_READY = False


if os.name == "nt":
    _init_win32()

_exe_cache: Dict[int, Tuple[float, str]] = {}


def _get_exe_name(pid: int) -> str:
    if not pid or os.name != "nt":
        return ""
    now = time.monotonic()
    hit = _exe_cache.get(pid)
    if hit is not None and (now - hit[0]) < 5.0:
        return hit[1]
    exe = ""
    try:
        h = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if h:
            try:
                buf = ctypes.create_unicode_buffer(600)
                size = wt.DWORD(600)
                if _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    exe = os.path.basename(buf.value)
            finally:
                _kernel32.CloseHandle(h)
    except Exception:
        exe = ""
    if len(_exe_cache) > 1024:
        _exe_cache.clear()
    _exe_cache[int(pid)] = (now, exe)
    return exe


def scan_windows(include_hidden: bool = False) -> List[WinInfo]:
    """枚举顶层窗口（只读）。默认只返回可见且未 cloaked 的窗口。"""
    _init_win32()
    if not _WIN_DLLS_READY or os.name != "nt":
        return []
    out: List[WinInfo] = []
    fg = int(_user32.GetForegroundWindow() or 0)

    def _cb(hwnd, _lparam):
        try:
            h = int(hwnd)
            visible = bool(_user32.IsWindowVisible(h))
            if not visible and not include_hidden:
                return True
            cloaked = False
            if _dwmapi is not None:
                val = ctypes.c_int(0)
                hr = _dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(val), ctypes.sizeof(val))
                if hr == 0 and val.value:
                    cloaked = True
            if cloaked and not include_hidden:
                return True
            tl = int(_user32.GetWindowTextLengthW(h) or 0)
            tbuf = ctypes.create_unicode_buffer(max(tl + 2, 8))
            _user32.GetWindowTextW(h, tbuf, len(tbuf))
            cbuf = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(h, cbuf, 256)
            pid = wt.DWORD(0)
            _user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            rect = wt.RECT()
            _user32.GetWindowRect(h, ctypes.byref(rect))
            pid_v = int(pid.value)
            out.append(WinInfo(
                hwnd=h, pid=pid_v, exe=_get_exe_name(pid_v), cls=cbuf.value, title=tbuf.value,
                rect=(rect.left, rect.top, rect.right, rect.bottom),
                visible=visible,
                enabled=bool(_user32.IsWindowEnabled(h)),
                minimized=bool(_user32.IsIconic(h)),
                foreground=(h == fg),
                cloaked=cloaked,
            ))
        except Exception:
            pass
        return True

    try:
        proc = _WNDENUMPROC(_cb)
        _user32.EnumWindows(ctypes.cast(proc, ctypes.c_void_p), 0)
    except Exception:
        pass
    return out


def is_window(hwnd: int) -> bool:
    _init_win32()
    if not hwnd or not _WIN_DLLS_READY:
        return False
    try:
        return bool(_user32.IsWindow(int(hwnd)))
    except Exception:
        return False


def activate_window(hwnd: int) -> bool:
    """把窗口调到前台（恢复最小化、解除前台锁）。返回是否成功成为前台窗口。"""
    _init_win32()
    if not hwnd or not _WIN_DLLS_READY or os.name != "nt":
        return False
    try:
        h = int(hwnd)
        if not _user32.IsWindow(h):
            return False
        if _user32.IsIconic(h):
            _user32.ShowWindow(h, 9)   # SW_RESTORE
        else:
            _user32.ShowWindow(h, 5)   # SW_SHOW
        fg = int(_user32.GetForegroundWindow() or 0)
        cur_tid = int(_kernel32.GetCurrentThreadId())
        fg_tid = int(_user32.GetWindowThreadProcessId(fg, None)) if fg else 0
        tgt_tid = int(_user32.GetWindowThreadProcessId(h, None))
        attached: List[int] = []
        for tid in (fg_tid, tgt_tid):
            if tid and tid != cur_tid and tid not in attached:
                try:
                    if _user32.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
                except Exception:
                    pass
        try:
            # 模拟按住/松开 Alt：解除 Windows 对 SetForegroundWindow 的调用限制
            _user32.keybd_event(0x12, 0, 0, None)
            _user32.keybd_event(0x12, 0, 2, None)
        except Exception:
            pass
        try:
            _user32.BringWindowToTop(h)
            _user32.SetForegroundWindow(h)
            _user32.SetFocus(h)
        except Exception:
            pass
        for tid in attached:
            try:
                _user32.AttachThreadInput(cur_tid, tid, False)
            except Exception:
                pass
        time.sleep(0.05)
        ok = int(_user32.GetForegroundWindow() or 0) == h
        if not ok:
            try:
                _user32.SwitchToThisWindow(h, True)
                time.sleep(0.05)
                ok = int(_user32.GetForegroundWindow() or 0) == h
            except Exception:
                pass
        return bool(ok)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# UIAutomation 辅助进程桥
# ---------------------------------------------------------------------------
def compile_uia_helper() -> bool:
    """用系统自带 csc 编译 UiaHelper.exe。成功返回 True。"""
    if os.name != "nt":
        return False
    csc = None
    for cand in (
        r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
    ):
        if os.path.exists(cand):
            csc = cand
            break
    if not csc or not os.path.exists(HELPER_SRC):
        return False
    wpf = os.path.join(os.path.dirname(csc), "WPF")
    refs = [os.path.join(wpf, n) for n in ("UIAutomationClient.dll", "UIAutomationTypes.dll", "WindowsBase.dll")]
    if not all(os.path.exists(r) for r in refs):
        return False
    cmd = [csc, "/nologo", "/optimize+", "/target:exe", "/codepage:65001", "/out:" + HELPER_EXE]
    cmd += ["/r:" + r for r in refs]
    cmd += [HELPER_SRC]
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              creationflags=CREATE_NO_WINDOW, startupinfo=si, timeout=90)
        return proc.returncode == 0 and os.path.exists(HELPER_EXE)
    except Exception:
        return False


class UiaBridge:
    """持久 UiaHelper.exe 子进程；线程安全；失败自动降级（tree 返回 []，invoke 返回 ok:false）。"""

    def __init__(self, exe_path: Optional[str] = None, auto_compile: bool = True,
                 request_timeout: float = 3.0):
        self.exe_path = exe_path or HELPER_EXE
        self.auto_compile = auto_compile
        self.request_timeout = float(request_timeout)
        self._proc: Optional[subprocess.Popen] = None
        self._q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._lock = threading.RLock()
        self._compiled_tried = False
        self._last_err = ""

    # -- 进程管理 ---------------------------------------------------------
    def _kill_locked(self) -> None:
        p = self._proc
        self._proc = None
        if p is not None:
            try:
                p.kill()
            except Exception:
                pass
            try:
                p.wait(timeout=1.0)
            except Exception:
                pass
        # 清空残留响应
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def _ensure_locked(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_locked()
        if not os.path.exists(self.exe_path):
            if self.auto_compile and not self._compiled_tried:
                self._compiled_tried = True
                compile_uia_helper()
            if not os.path.exists(self.exe_path):
                self._last_err = "UiaHelper.exe 不存在（可用 build-helper 编译）"
                return False
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            proc = subprocess.Popen(
                [self.exe_path, "serve"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=CREATE_NO_WINDOW, startupinfo=si,
            )
        except Exception as e:
            self._last_err = "启动 UiaHelper 失败: %s" % e
            return False
        self._proc = proc
        q = self._q

        def _reader(p=proc, out=q):
            try:
                for line in p.stdout:  # type: ignore[union-attr]
                    out.put(line.rstrip("\r\n"))
            except Exception:
                pass
            finally:
                out.put(None)

        threading.Thread(target=_reader, name="uia-reader", daemon=True).start()
        return True

    def _request(self, line: str) -> Dict[str, Any]:
        with self._lock:
            for _attempt in range(2):
                if not self._ensure_locked():
                    return {"ok": False, "err": self._last_err or "UiaHelper 不可用"}
                proc = self._proc
                if proc is None or proc.stdin is None:
                    continue
                try:
                    proc.stdin.write(line + "\n")
                    proc.stdin.flush()
                except Exception as e:
                    self._last_err = "写入 UiaHelper 失败: %s" % e
                    self._kill_locked()
                    continue
                try:
                    raw = self._q.get(timeout=self.request_timeout)
                except queue.Empty:
                    self._last_err = "UiaHelper 响应超时"
                    self._kill_locked()
                    return {"ok": False, "err": self._last_err}
                if raw is None:
                    self._last_err = "UiaHelper 进程退出"
                    self._kill_locked()
                    continue
                try:
                    resp = json.loads(raw)
                    if isinstance(resp, dict):
                        return resp
                    return {"ok": False, "err": "UiaHelper 返回格式错误"}
                except Exception:
                    return {"ok": False, "err": "UiaHelper 返回非 JSON"}
            return {"ok": False, "err": self._last_err or "UiaHelper 调用失败"}

    # -- 公共操作 ---------------------------------------------------------
    def ping(self) -> bool:
        return bool(self._request("PING").get("ok"))

    def tree(self, hwnd: int, max_depth: int = 8, max_nodes: int = 300) -> List[Dict[str, Any]]:
        if not hwnd:
            return []
        resp = self._request("TREE\t%d\t%d\t%d" % (int(hwnd), int(max_depth), int(max_nodes)))
        nodes = resp.get("nodes")
        if resp.get("ok") and isinstance(nodes, list):
            return nodes
        return []

    def invoke(self, hwnd: int, names: List[str], dry_run: bool = False) -> Dict[str, Any]:
        if not hwnd:
            return {"ok": False, "err": "无效窗口"}
        clean = []
        for n in names or []:
            s = str(n).replace("\t", " ").replace("\n", " ").replace("\r", " ").replace("|", " ").strip()
            if s:
                clean.append(s)
        if not clean:
            return {"ok": False, "err": "没有可用的按钮名"}
        resp = self._request("INVOKE\t%d\t%d\t%s" % (int(hwnd), 1 if dry_run else 0, "|".join(clean)))
        return resp if isinstance(resp, dict) else {"ok": False, "err": "bad response"}

    def close(self) -> None:
        with self._lock:
            self._kill_locked()


# ---------------------------------------------------------------------------
# 规则加载与文本解析
# ---------------------------------------------------------------------------
def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_rules(rules_path: Optional[str] = None, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    rules = copy.deepcopy(DEFAULT_RULES)
    path = rules_path if rules_path is not None else DEFAULT_RULES_PATH
    if path and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                file_rules = json.load(f)
            if isinstance(file_rules, dict):
                rules = _deep_merge(rules, file_rules)
        except Exception as e:
            sys.stderr.write("[notifications] 读取规则文件失败，使用默认值: %s\n" % e)
    if overrides:
        rules = _deep_merge(rules, overrides)
    return rules


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip())


def _uia_texts(nodes: Optional[List[Dict[str, Any]]], max_items: int = 100) -> List[str]:
    """把 UIA 树节点压成有序去重文本列表（过滤窗口框、滚动条等）。"""
    out: List[str] = []
    seen = set()
    skip_types = {"Window", "TitleBar", "ScrollBar", "Thumb", "Separator", "MenuBar",
                  "StatusBar", "ProgressBar", "Image", "ToolBar", "Pane"}
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        if n.get("offscreen"):
            continue
        ct = str(n.get("ct") or "")
        if ct in skip_types:
            continue
        name = _norm(n.get("name") or "")
        if ct in ("Edit", "Document", "ComboBox"):
            val = _norm(n.get("value") or "")
            if val and len(val) <= 2000 and val not in seen:
                seen.add(val)
                out.append(val)
        if not name or len(name) > 2000:
            continue
        if name in seen:
            continue
        seen.add(name)
        out.append(name)
        if len(out) >= max_items:
            break
    return out


def _looks_like_url_text(t: str) -> bool:
    """Steam 内嵌浏览器/调试窗口里的 URL 文本不是聊天消息，直接过滤掉。"""
    s = (t or "").strip()
    if not s:
        return False
    low = s.lower()
    if any(x in low for x in ("http://", "https://", "http：//", "https：//", "ftp://", "ftp：//")):
        return True
    if "steamloopback.host" in low or "localhost:" in low or "localhost：" in low:
        return True
    if re.match(r"^(?:https?|ftp|file)[:：]\s*//", low):
        return True
    # 很长的带查询参数行基本是 URL / 内部页面文本
    if len(s) > 80 and s.count("=") >= 2 and ("&" in s or "?" in s):
        return True
    return False


def _is_steam_internal_name(t: str) -> bool:
    """Steam 内部窗口标题（如 notificationtoasts_60_desktop）不是发送者昵称。"""
    s = (t or "").strip().lower()
    if not s:
        return False
    return s.startswith("notificationtoasts") or s.startswith("steam_") or s in (
        "steam", "notificationtoasts", "menu", "default ime", "msctfime ui",
    )


def _looks_like_steam_activity(t: str) -> bool:
    """Steam 的“XXX 正在玩 YYY”好友游戏动态不是聊天消息。"""
    s = (t or "").strip()
    if not s:
        return False
    if "正在玩" in s or "开始玩" in s or "已经玩了" in s:
        return True
    if re.search(r"\b(is now playing|has started playing|started playing)\b", s, re.I):
        return True
    return False


_STEAM_PLAY_RE = re.compile(
    r"^(?P<who>.*?)\s*(?:正在玩|开始玩|已经玩了|is now playing|has started playing|started playing)\s*(?P<game>.*)$",
    re.I,
)


def _extract_steam_activity(lines: List[str]) -> Optional[Tuple[str, str]]:
    """把 Steam 好友动态 toast 解析成 (好友昵称, '正在玩 游戏名')。

    OCR 常见三行：[好友, 正在玩, 游戏名]；UIA 也常见一行里带“正在玩”。
    """
    ls = [(x or "").strip() for x in (lines or [])]
    ls = [x for x in ls if x]
    for i, t in enumerate(ls):
        m = _STEAM_PLAY_RE.match(t)
        if not m:
            continue
        who = (m.group("who") or "").strip(" ：:")
        game = (m.group("game") or "").strip()
        if not who:
            for j in range(i - 1, -1, -1):
                c = ls[j].strip(" ：:")
                if c and c not in _OCR_NOISE and not _is_steam_internal_name(c) \
                        and not _looks_like_steam_activity(c):
                    who = c
                    break
        if not game:
            for j in range(i + 1, len(ls)):
                c = ls[j].strip()
                if c and c not in _OCR_NOISE and not _is_steam_internal_name(c):
                    game = c
                    break
        if who and game and len(who) <= 40:
            return who, "正在玩 " + game
    return None


def parse_steam_info(title: str, nodes: Optional[List[Dict[str, Any]]],
                     rules: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """从 Steam 弹窗窗口标题 + UIA 文本提取 (发送者, 内容)；失败返回 None。"""
    st = rules.get("steam", {})
    noise = set(st.get("noise_names", []))
    title_n = _norm(title)
    title_is_internal = _is_steam_internal_name(title_n)
    patterns = list(st.get("title_patterns", []))

    raw_lines: List[str] = []
    if title_n:
        raw_lines.append(title_n)
    raw_lines.extend(_uia_texts(nodes))
    activity_lines = [t for t in raw_lines if t and t not in noise
                      and not _looks_like_url_text(t) and not _is_steam_internal_name(t)]
    act = _extract_steam_activity(activity_lines)
    if act:
        return act
    if any(_looks_like_steam_activity(t) for t in raw_lines):
        return None

    def _match(pat_list: List[str], s: str) -> Optional[Tuple[str, str]]:
        for pat in pat_list:
            try:
                m = re.search(pat, s)
            except re.error:
                continue
            if not m:
                continue
            gd = m.groupdict()
            sender = _norm(gd.get("sender") or "")
            text = _norm(gd.get("text") or "")
            if sender and text:
                return sender, text
        return None

    # 1) 窗口标题本身就是 “谁：内容”
    got = _match(patterns, title_n)
    if got and not title_is_internal and not _looks_like_url_text(got[0] + "：" + got[1]) \
            and not _looks_like_steam_activity(got[1]):
        return got

    texts = _uia_texts(nodes)
    cleaned: List[str] = []
    for t in texts:
        if t in noise:
            continue
        if t == title_n and title_n in noise:
            continue
        if _looks_like_url_text(t):
            continue
        if _looks_like_steam_activity(t):
            continue
        cleaned.append(t[:500])

    # 2) 某个文本节点是 “谁：内容”
    for t in cleaned:
        got = _match(patterns, t)
        if got and got[0] not in noise and not _looks_like_url_text(got[0] + "：" + got[1]) \
                and not _is_steam_internal_name(got[0]) and not _looks_like_steam_activity(got[1]):
            return got

    # 3) 两行结构：发送者 + 内容
    body = [t for t in cleaned if t not in noise and not re.fullmatch(r"[\d\s:/.\-]+", t)]
    if len(body) >= 2:
        sender, text = body[0], body[1]
        if 0 < len(sender) <= 40 and text and not _looks_like_url_text(sender + "：" + text) \
                and not _is_steam_internal_name(sender) and not _looks_like_steam_activity(text):
            return sender, text
    if len(body) == 1 and title_n and title_n not in noise and len(title_n) <= 40 and not title_is_internal:
        if not _looks_like_url_text(title_n + "：" + body[0]) and not _looks_like_steam_activity(body[0]):
            return title_n, body[0]
    return None


OCR_PS1 = os.path.join(HELPERS_DIR, "steam_ocr.ps1")
OCR_TMP = os.path.join(HERE, "runtime", "steam_toast_ocr.png")
_OCR_NOISE = {
    "Steam", "好友", "好友消息", "通知", "Steam 通知", "刚刚", "现在", "1 分钟前",
    "×", "X", "关闭", "关闭窗口", "最小化", "最大化", "更多",
}


_PYLIB_DIR = os.path.join(HERE, "pylibs")
_RAPID_OCR = None
_RAPID_TRIED = False


def _get_rapid_ocr():
    """Lazily load RapidOCR (local PP-OCR ONNX models) from pc/pylibs."""
    global _RAPID_OCR, _RAPID_TRIED
    if _RAPID_TRIED:
        return _RAPID_OCR
    _RAPID_TRIED = True
    try:
        if os.path.isdir(_PYLIB_DIR) and _PYLIB_DIR not in sys.path:
            sys.path.insert(0, _PYLIB_DIR)
        from rapidocr_onnxruntime import RapidOCR
        _RAPID_OCR = RapidOCR()
    except Exception:
        _RAPID_OCR = None
    return _RAPID_OCR


def warmup_ocr() -> None:
    try:
        if _get_rapid_ocr() is not None:
            _log.info("RapidOCR ready (%s)", _PYLIB_DIR)
    except Exception:
        pass


def _rapid_ocr(img) -> Optional[List[Dict[str, Any]]]:
    """Run RapidOCR on a PIL image; returns top-to-bottom line dicts (text/score/box)."""
    try:
        eng = _get_rapid_ocr()
        if eng is None:
            return None
        import numpy as np
        arr = np.asarray(img.convert("RGB"))[:, :, ::-1].copy()
        res, _ = eng(arr)
        out: List[Dict[str, Any]] = []
        for item in (res or []):
            box, text, score = item
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            out.append({"text": str(text), "score": float(score),
                        "x": min(xs), "y": min(ys),
                        "w": max(xs) - min(xs), "h": max(ys) - min(ys)})
        out.sort(key=lambda d: (d["y"], d["x"]))
        return out
    except Exception:
        return None


def _sender_norm(s: str) -> str:
    """Normalize a sender/title for fuzzy matching (keep CJK + ascii alnum only)."""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def _ocr_norm(s: str) -> str:
    s = (s or "").strip()
    s = re.sub(r"\s+", " ", s)
    # collapse OCR spaces between CJK characters / CJK-ASCII boundaries
    s = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[A-Za-z0-9])", "", s)
    s = re.sub(r"(?<=[A-Za-z0-9]) (?=[\u4e00-\u9fff])", "", s)
    return s.strip()


def _fix_ocr_text(t: str) -> str:
    """Fix a few recurring Windows-OCR quirks seen on Steam/QQ fonts."""
    t = (t or "").strip()
    t = t.replace("亻尔", "你").replace("亻 尔", "你").replace("伻", "你")
    # Windows OCR occasionally splits left-right characters whose radical is
    # itself a standalone CJK char (氵+肖 -> 消). Merge common water-radical pairs.
    for a, b in (("氵肖", "消"), ("氵青", "清"), ("氵每", "海"), ("氵去", "法"),
                 ("氵台", "治"), ("氵主", "注"), ("氵包", "泡"), ("氵先", "洗"),
                 ("氵同", "洞"), ("氵工", "江"), ("氵可", "河"), ("氵由", "油"),
                 ("氵共", "洪"), ("氵州", "洲"), ("氵虫", "浊"), ("氵农", "浓"),
                 ("氵谷", "浴"), ("氵步", "涉"), ("氵甬", "涌"), ("氵寿", "涛"),
                 ("氵羊", "洋"), ("氵余", "涂"), ("氵昆", "混"), ("氵目", "泪"),
                 ("氵长", "涨"), ("氵择", "泽"), ("氵永", "泳"), ("氵舌", "活"),
                 ("氵则", "测"), ("氵元", "源"), ("氵弯", "湾"), ("氵巷", "港")):
        t = t.replace(a, b)
    return t


def parse_steam_ocr_lines(lines: Optional[List[str]]) -> Optional[Tuple[str, str]]:
    """Steam CEF toast 的 OCR 行 -> (sender, text)；两行结构（谁 / 内容）为主。"""
    if not lines:
        return None
    clean = []
    for ln in lines:
        t = _fix_ocr_text(_ocr_norm(ln))
        if not t:
            continue
        if _looks_like_url_text(t):
            continue
        if _is_steam_internal_name(t):
            return None
        if t in _OCR_NOISE or t.lower() in {x.lower() for x in _OCR_NOISE}:
            continue
        # drop time-stamp-like lines only (keep short numeric messages such as "8")
        if (re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", t)
                or re.fullmatch(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}.*", t)
                or re.fullmatch(r"\d+\s*(秒|分钟|小时|天)前", t)):
            continue
        clean.append(t[:500])
    if not clean:
        return None
    act = _extract_steam_activity(clean)
    if act:
        return act
    if any(_looks_like_steam_activity(t) for t in clean):
        return None
    if len(clean) >= 2:
        sender = re.sub(r"^[^0-9A-Za-z\u4e00-\u9fff]+", "", clean[0])[:40]
        text = " ".join(clean[1:])
        if text and not _looks_like_url_text(sender + "：" + text) \
                and not _is_steam_internal_name(sender) and not _looks_like_steam_activity(text):
            return sender, text
    t = clean[0]
    for sep in ("：", ":"):
        if sep in t:
            a, b = t.split(sep, 1)
            if a.strip() and b.strip() and a.strip().lower() not in ("http", "https", "ftp", "file"):
                if _looks_like_url_text(t) or _is_steam_internal_name(a) or _looks_like_steam_activity(b):
                    continue
                return a.strip()[:40], b.strip()
    return None


def ocr_steam_toast(win: WinInfo, debug: Optional[Callable[[str], None]] = None,
                    timeout: float = 7.0) -> Optional[List[str]]:
    """Capture the toast window rect and OCR it via Windows.Media.Ocr (PowerShell helper)."""
    try:
        from PIL import ImageGrab
        l, t, r, b = win.rect
        if r <= l or b <= t:
            return None
        # Steam slides the toast up from below the bottom edge; don't waste the OCR
        # run (≈1-2s) on a frame that is still off-screen / clipped.
        try:
            u = ctypes.windll.user32
            sw, sh = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
            if l < 0 or t < 0 or r > sw + 2 or b > sh + 2:
                if debug:
                    debug("steam toast off-screen (%s,%s,%s,%s) screen=%sx%s, skip OCR"
                          % (l, t, r, b, sw, sh))
                return None
        except Exception:
            pass
        os.makedirs(os.path.dirname(OCR_TMP), exist_ok=True)
        img = ImageGrab.grab(bbox=(int(l), int(t), int(r), int(b)), all_screens=True)
        if img is None or img.width < 10 or img.height < 10:
            return None
        res = _rapid_ocr(img)
        if res:
            lines = [_fix_ocr_text(_ocr_norm(d["text"])) for d in res]
            lines = [x for x in lines if x]
            if lines:
                if debug:
                    debug("steam toast rapidocr lines=%r" % (lines,))
                return lines
        if not os.path.isfile(OCR_PS1):
            return None
        # Steam's dark toast is small/low-contrast: Windows OCR works best on a
        # binarized crop that drops the avatar column (threshold ≈168 reads both
        # the display name and the message line). Also keep a full-width variant.
        gray = img.convert("L")
        base = OCR_TMP[:-4]
        try:
            img.save(base + "_raw.png")
        except Exception:
            pass
        paths = [
            base + "_fullraw.png",
            base + "_full120.png",
            base + "_full125.png",
            base + "_full168.png",
            base + "_crop150.png",
            base + "_crop160.png",
            base + "_crop168.png",
            base + "_crop175.png",
        ]
        gray.save(paths[0])
        gray.point(lambda v: 255 if v > 120 else 0).save(paths[1])
        gray.point(lambda v: 255 if v > 125 else 0).save(paths[2])
        gray.point(lambda v: 255 if v > 168 else 0).save(paths[3])
        crop_x = int(round(img.width * 70.0 / 425.0)) if img.width >= 300 else int(img.width * 0.16)
        crop = gray.crop((crop_x, 0, gray.width, gray.height))
        crop.point(lambda v: 255 if v > 150 else 0).save(paths[4])
        crop.point(lambda v: 255 if v > 160 else 0).save(paths[5])
        crop.point(lambda v: 255 if v > 168 else 0).save(paths[6])
        crop.point(lambda v: 255 if v > 175 else 0).save(paths[7])
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", OCR_PS1] + paths,
            capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        out = (p.stdout or b"").decode("utf-8", "replace")
        groups: Dict[int, List[str]] = {}
        cur = 0
        for ln in out.splitlines():
            ln = ln.strip()
            if ln.startswith("@@"):
                try:
                    cur = int(ln[2:])
                except Exception:
                    cur = 0
                groups.setdefault(cur, [])
                continue
            if ln:
                groups.setdefault(cur, []).append(ln)
        def _score(ls: List[str]) -> int:
            t = "".join(ls)
            cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
            alnum = sum(1 for ch in t if ch.isalnum())
            bad = t.count("\ufffd")
            return cjk * 2 + alnum - 3 * bad

        def _name_score(t: str) -> int:
            if not t or t in _OCR_NOISE:
                return -10**9
            if re.fullmatch(r"[\d:：\s\-./]+", t):
                return -10**9
            if len(t) > 24:
                return -10**6
            cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
            letters = sum(1 for ch in t if ch.isascii() and ch.isalpha())
            digits = sum(1 for ch in t if ch.isdigit())
            punct = sum(1 for ch in t if not ch.isalnum() and not ("\u4e00" <= ch <= "\u9fff"))
            if cjk + letters < 2:
                return -10**6
            return cjk * 2 + letters - digits * 3 - punct * 2

        def _msg_score(t: str) -> int:
            cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
            alnum = sum(1 for ch in t if ch.isalnum())
            bad = t.count("\ufffd")
            return cjk * 2 + alnum - 3 * bad

        best_g: List[str] = []
        best_sc = -10**9
        best_name = ""
        best_name_sc = -10**9
        best_msg = ""
        best_msg_sc = -10**9
        msg_cands: List[str] = []
        for gi in sorted(groups):
            g = [x for x in groups[gi] if x]
            if not g:
                continue
            sc = _score(g) + (5 if len(g) >= 2 else 0)
            if sc > best_sc:
                best_sc = sc
                best_g = g
            # OCR varies by threshold: the high-threshold pass often reads the
            # display name cleanly while the lower pass reads the message body.
            nm = _ocr_norm(g[0])
            ns = _name_score(nm)
            if ns > best_name_sc:
                best_name_sc = ns
                best_name = nm
            if len(g) >= 2:
                msg = _fix_ocr_text(_ocr_norm(" ".join(g[1:])))
                msg_cands.append(msg)
                ms = _msg_score(msg)
                if ms > best_msg_sc:
                    best_msg_sc = ms
                    best_msg = msg
        # The speech-bubble icon can be OCR'd as an extra leading character that
        # varies per threshold (呲/咿/琴...). If dropping the first char of the
        # best candidate matches another candidate closely, it was the icon.
        if best_msg and len(best_msg) > 1 and best_msg[0] in "琴呲伻咿叨":
            import difflib
            tail = best_msg[1:]
            for other in msg_cands:
                if other == best_msg:
                    continue
                if difflib.SequenceMatcher(None, tail, other).ratio() >= 0.7:
                    best_msg = tail
                    break
        if best_name_sc > 0 and best_msg_sc > 0:
            lines = [best_name, best_msg]
        else:
            lines = best_g
        if debug:
            debug("steam toast OCR rc=%s groups=%r chosen=%r" % (p.returncode, groups, lines))
        return lines or None
    except Exception as e:
        if debug:
            debug("steam toast OCR failed: %s" % e)
        return None


def _is_blank_image(img) -> bool:
    try:
        hist = img.convert("L").histogram()
        return sum(1 for c in hist if c > 0) < 8
    except Exception:
        return True


def _grab_screen_rect(l: int, t: int, r: int, b: int):
    """Grab a physical screen region (works on secondary monitors with negative coords)."""
    try:
        from PIL import ImageGrab
        u = ctypes.windll.user32
        vx, vy = int(u.GetSystemMetrics(76)), int(u.GetSystemMetrics(77))
        vw, vh = int(u.GetSystemMetrics(78)), int(u.GetSystemMetrics(79))
        if l < vx or t < vy or r > vx + vw + 1 or b > vy + vh + 1:
            return None
        if r - l < 10 or b - t < 10:
            return None
        im = ImageGrab.grab(bbox=(int(l), int(t), int(r), int(b)), all_screens=True)
        return im.convert("RGB") if im is not None else None
    except Exception:
        return None


def capture_window_printwindow(hwnd: int):
    """Capture a visible window (even if covered) via PrintWindow; None if minimized/failed."""
    try:
        from PIL import Image
        u = ctypes.windll.user32
        g = ctypes.windll.gdi32
        h = int(hwnd)
        if not h or not u.IsWindow(h) or u.IsIconic(h):
            return None
        rect = wt.RECT()
        if not u.GetWindowRect(h, ctypes.byref(rect)):
            return None
        w, hh = rect.right - rect.left, rect.bottom - rect.top
        if w < 80 or hh < 80:
            return None
        hdc = u.GetDC(0)
        mdc = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, w, hh)
        old = g.SelectObject(mdc, bmp)
        ok = u.PrintWindow(h, mdc, 2)  # PW_RENDERFULLCONTENT
        class _BMI(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD),
                        ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                        ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]
        bmi = _BMI()
        bmi.biSize = ctypes.sizeof(_BMI)
        bmi.biWidth = w
        bmi.biHeight = -hh
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(w * hh * 4)
        g.GetDIBits(mdc, bmp, 0, hh, buf, ctypes.byref(bmi), 0)
        try:
            g.SelectObject(mdc, old)
            g.DeleteObject(bmp)
            g.DeleteDC(mdc)
            u.ReleaseDC(0, hdc)
        except Exception:
            pass
        img = None
        if ok:
            img = Image.frombuffer("RGBA", (w, hh), buf, "raw", "BGRA", 0, 1).convert("RGB")
        if img is not None and not _is_blank_image(img):
            return img
        # PrintWindow often renders CEF/Chromium windows blank on a secondary
        # monitor (or while the window is covered) -> grab the visible screen area.
        fb = _grab_screen_rect(rect.left, rect.top, rect.right, rect.bottom)
        if fb is not None and not _is_blank_image(fb):
            return fb
        return None
    except Exception:
        return None


def ocr_steam_chat_latest(chat_title: str,
                           debug: Optional[Callable[[str], None]] = None,
                           timeout: float = 7.0) -> Optional[str]:
    """Capture the Steam chat window and OCR its message area; returns the latest line."""
    try:
        from PIL import Image, ImageOps
        w = None
        want = _sender_norm(chat_title)
        for cand in scan_windows():
            if (cand.exe or "").lower() not in ("steamwebhelper.exe", "steam.exe"):
                continue
            if cand.cls != "SDL_app" or cand.minimized:
                continue
            t = (cand.title or "").strip()
            if not t or t == "Steam" or t.lower().startswith("notificationtoasts"):
                continue
            if want and (_sender_norm(t) == want or want in _sender_norm(t)):
                w = cand
                break
        if w is None:
            return None
        img = capture_window_printwindow(w.hwnd)
        if img is None:
            return None
        ww, hh = img.size
        top = max(38, int(hh * 0.07))
        bottom = hh - max(58, int(hh * 0.12))
        if bottom <= top + 30:
            bottom = hh - 10
        crop_rgb = img.crop((0, top, ww, bottom))
        raw_lines: List[str] = []
        res = _rapid_ocr(crop_rgb)
        if res is not None:
            raw_lines = [d["text"] for d in res]
        else:
            gray = ImageOps.autocontrast(crop_rgb.convert("L"))
            up = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
            os.makedirs(os.path.dirname(OCR_TMP), exist_ok=True)
            path = OCR_TMP[:-4] + "_chat.png"
            up.convert("RGB").save(path)
            p = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", OCR_PS1, path],
                capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
            out = (p.stdout or b"").decode("utf-8", "replace")
            raw_lines = out.splitlines()
        clean: List[str] = []
        title_n = _sender_norm(chat_title)
        for ln in raw_lines:
            t = _ocr_norm(ln)
            if not t or t.startswith("@@"):
                continue
            if t in _OCR_NOISE:
                continue
            if re.search(r"\d{1,2}:\d{2}", t):
                continue
            tn = _sender_norm(t)
            if title_n and tn == title_n:
                continue
            t = _fix_ocr_text(t)
            clean.append(t)
            if len(clean) > 60:
                clean = clean[-60:]
        if debug:
            debug("steam chat OCR lines=%r" % (clean[-5:],))
        return clean[-1] if clean else None
    except Exception as e:
        if debug:
            debug("steam chat OCR failed: %s" % e)
        return None


def guess_steam_chat_title(windows: List[WinInfo], hint: str = "") -> str:
    """Pick the visible Steam chat window title (fuzzy match against hint, else single one)."""
    cands: List[str] = []
    for w in windows:
        if (w.exe or "").lower() not in ("steamwebhelper.exe", "steam.exe"):
            continue
        if w.cls != "SDL_app" or w.minimized:
            continue
        t = (w.title or "").strip()
        if not t or t == "Steam" or t.lower().startswith("notificationtoasts"):
            continue
        if w.width < 250 or w.height < 200:
            continue
        if t not in cands:
            cands.append(t)
    if not cands:
        return ""
    hn = _sender_norm(hint)
    if hn:
        for t in cands:
            tn = _sender_norm(t)
            if tn and (tn == hn or tn.startswith(hn) or hn in tn or (len(tn) >= 2 and tn in hn)):
                return t
    return cands[0] if len(cands) == 1 else ""


def _color_centroid(img, kind: str):
    """Find the center of the green (answer) or red (hangup) round button in a WeChat call toast."""
    try:
        px = img.convert("RGB")
        w, h = px.size
        data = px.load()
        xs: List[int] = []
        ys: List[int] = []
        for y in range(int(h * 0.55), h):
            for x in range(int(w * 0.25), w):
                r, g, b = data[x, y]
                if kind == "green":
                    hit = g > 150 and g > r * 1.5 and g > b * 1.25
                else:
                    hit = r > 170 and g < 110 and b < 110
                if hit:
                    xs.append(x)
                    ys.append(y)
        if len(xs) < 20:
            return None
        # Use median-ish center (average is fine for a uniform disc)
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    except Exception:
        return None


def _ocr_lines_from_image(img, tag: str, timeout: float = 7.0) -> List[str]:
    try:
        from PIL import ImageOps, Image
        os.makedirs(os.path.dirname(OCR_TMP), exist_ok=True)
        path = OCR_TMP[:-4] + "_" + tag + ".png"
        img.save(path)
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", OCR_PS1, path],
            capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        out = (p.stdout or b"").decode("utf-8", "replace")
        lines = []
        for ln in out.splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("@@"):
                lines.append(ln)
        return lines
    except Exception:
        return []


def detect_wechat_call(win: WinInfo, debug: Optional[Callable[[str], None]] = None) -> Optional[Dict[str, str]]:
    """WeChat 4.x incoming-call toast: small Qt window, no UIA text -> OCR by PrintWindow."""
    try:
        if win.cls != "Qt51514QWindowIcon":
            return None
        if not (200 <= win.width <= 1000 and 60 <= win.height <= 450):
            return None
        img = capture_window_printwindow(win.hwnd)
        if img is None:
            return None
        res = _rapid_ocr(img)
        if res is not None:
            lines = [d["text"] for d in res]
        else:
            w, h = img.size
            crop = img.convert("L").crop((int(w * 0.15), 0, w, int(h * 0.6)))
            from PIL import ImageOps as _IO
            crop = _IO.autocontrast(crop)
            lines = _ocr_lines_from_image(crop.convert("RGB"), "wxcall")
        text = " ".join(_ocr_norm(x) for x in lines if x.strip())
        if debug:
            debug("wechat call OCR lines=%r" % (lines,))
        if "语音通话" not in text and "视频通话" not in text:
            return None
        if "邀请" not in text and "来电" not in text and "呼叫" not in text and "通话" not in text:
            return None
        video = "视频通话" in text
        name = "未知联系人"
        if res is not None:
            invite_idx = None
            for i, d in enumerate(res):
                t = d["text"]
                if "通话" in t and any(k in t for k in ("邀请", "来电", "呼叫", "正在")):
                    invite_idx = i
                    break
            if invite_idx is None:
                for i, d in enumerate(res):
                    if "通话" in d["text"]:
                        invite_idx = i
                        break
            if invite_idx is not None and invite_idx > 0:
                cand = _ocr_norm(res[invite_idx - 1]["text"])
                if cand and "通话" not in cand and len(cand) <= 24:
                    name = cand
        else:
            for ln in lines:
                t = _ocr_norm(ln)
                if not t or "通话" in t or "邀请" in t:
                    continue
                if len(t) >= 1 and len(t) <= 24:
                    name = t
        return {
            "source": "WECHAT",
            "kind": "video" if video else "voice",
            "tag": "WECHAT · " + ("视频通话" if video else "语音通话"),
            "name": name,
            "sub": "邀请你" + ("视频通话…" if video else "语音通话…"),
            "state": "ringing",
        }
    except Exception as e:
        if debug:
            debug("wechat call detect failed: %s" % e)
        return None


def detect_qq_call(win: WinInfo, debug: Optional[Callable[[str], None]] = None) -> Optional[Dict[str, str]]:
    """QQNT call window (title 语音通话/视频通话, CEF, no UIA) -> OCR name/kind via PrintWindow."""
    try:
        if (win.exe or "").lower() != "qq.exe":
            return None
        title = (win.title or "").strip()
        if "通话" not in title:
            return None
        img = capture_window_printwindow(win.hwnd)
        if img is None:
            return None
        res = _rapid_ocr(img)
        if res is not None:
            lines = [d["text"] for d in res]
        else:
            # fallback: Windows OCR needs contrast + upscale on 100%-scaled monitors
            try:
                from PIL import ImageOps
                from PIL import Image as _Image
                gray = ImageOps.autocontrast(img.convert("L"))
                scale = 1.5 if gray.width < 500 else 1.0
                up = gray.resize((int(gray.width * scale), int(gray.height * scale)), _Image.LANCZOS)
                lines = _ocr_lines_from_image(up.convert("RGB"), "qqcall")
            except Exception:
                lines = _ocr_lines_from_image(img.convert("RGB"), "qqcall")
        text = " ".join(_ocr_norm(x) for x in lines if x.strip())
        if debug:
            debug("qq call OCR lines=%r" % (lines,))
        video = ("视频" in title) or ("视频通话" in text)
        skip_words = ("通话", "邀请", "来电", "正在", "挂断", "接听", "拒绝", "视频", "语音",
                      "等待", "未知", "确定", "取消", "虚拟音频", "音频设备", "麦克风",
                      "扬声器", "作为", "设备", "使用", "权限", "设置")
        name = ""
        if res is not None:
            invite_idx = None
            for i, d in enumerate(res):
                t = d["text"]
                if "通话" in t and any(k in t for k in ("邀请", "来电", "呼叫", "正在")):
                    invite_idx = i
                    break
            if invite_idx is None:
                for i, d in enumerate(res):
                    if "通话" in d["text"]:
                        invite_idx = i
                        break
            if invite_idx is not None and invite_idx > 0:
                cand = _ocr_norm(res[invite_idx - 1]["text"])
                if cand and not any(k in cand for k in skip_words) and 1 <= len(cand) <= 24:
                    name = cand
            if not name:
                # Some QQ call states (e.g. device prompt shown instead of the
                # "邀请你语音通话" line) lose the invite anchor. In that case the
                # nickname is the last non-noise line above the buttons; avatar
                # artwork text (if any) appears earlier, so taking the last valid
                # candidate avoids it.
                for d in res:
                    t = _ocr_norm(d["text"])
                    if not t:
                        continue
                    if any(k in t for k in skip_words):
                        continue
                    if re.fullmatch(r"[\d:：\s\-./]+", t):
                        continue
                    if 1 <= len(t) <= 24:
                        name = t
        else:
            for ln in lines:
                t = _ocr_norm(ln)
                if not t:
                    continue
                if any(k in t for k in skip_words):
                    continue
                if re.fullmatch(r"[\d:：\s\-./]+", t):
                    continue
                if 1 <= len(t) <= 24:
                    name = t
                    break
        if not name:
            name = "未知联系人"
        return {
            "source": "QQ",
            "kind": "video" if video else "voice",
            "tag": "QQ · " + ("视频通话" if video else "语音通话"),
            "name": name,
            "sub": "邀请你" + ("视频通话…" if video else "语音通话…"),
            "state": "ringing",
        }
    except Exception as e:
        if debug:
            debug("qq call detect failed: %s" % e)
        return None


def wechat_call_button_screen_pos(hwnd: int, which: str):
    """Return physical screen (x,y) of the red hangup / green answer button in a WeChat call toast."""
    try:
        img = capture_window_printwindow(hwnd)
        if img is None:
            return None
        c = _color_centroid(img, "green" if which == "answer" else "red")
        if c is None:
            return None
        u = ctypes.windll.user32
        rect = wt.RECT()
        if not u.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return None
        return (int(rect.left + c[0]), int(rect.top + c[1]))
    except Exception:
        return None


def parse_call_info(source: str, win: WinInfo, nodes: Optional[List[Dict[str, Any]]],
                    rules: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """判定窗口是否是通话窗口，并提取 {source, kind, tag, name, sub, state}；不是则 None。"""
    c = rules.get("call", {})
    src_rule = (c.get("sources") or {}).get(source, {})
    title = _norm(win.title)
    keyw = src_rule.get("title_keywords") or c.get("title_keywords", [])
    title_hit = any(k in title for k in keyw)
    noise = set(c.get("noise_names", []))
    generic_titles = set(c.get("generic_titles", []))
    answer_names = set(c.get("button_answer", []))
    hangup_names = set(c.get("button_hangup", []))
    texts = _uia_texts(nodes) if nodes else []
    all_text = "\n".join([title] + texts)

    buttons = set()
    for n in nodes or []:
        if not isinstance(n, dict) or n.get("offscreen"):
            continue
        nm = _norm(n.get("name") or "")
        if not nm:
            continue
        ct = str(n.get("ct") or "")
        if ct in ("Button", "MenuItem", "Hyperlink", "Custom") or n.get("invokable"):
            buttons.add(nm)
    has_answer_btn = any(b in answer_names for b in buttons) or any(t in answer_names for t in texts)
    has_hangup_btn = any(b in hangup_names for b in buttons) or any(t in hangup_names for t in texts)

    strong_pat = re.compile(
        r"(邀请你\s*(语音|视频)通话|正在呼叫|等待接听|(语音|视频)通话中|正在(语音|视频)通话|来电)")
    strong_uia = any(strong_pat.search(t) for t in texts)
    call_word_in_text = any(k in all_text for k in (
        "语音通话", "视频通话", "通话中", "邀请你", "来电", "正在呼叫", "等待接听", "接听", "挂断"))

    if not title_hit:
        if not (strong_uia or (call_word_in_text and (has_answer_btn or has_hangup_btn))):
            return None

    # 类型
    if "视频" in title:
        kind = "video"
    elif "语音" in title:
        kind = "voice"
    elif any(("视频通话" in t or "视频呼叫" in t or "视频来电" in t) for t in texts):
        kind = "video"
    else:
        kind = "voice"

    # 状态
    if has_answer_btn:
        state = "ringing"
    elif any(k in all_text for k in ("通话中", "正在通话")):
        state = "active"
    elif has_hangup_btn and not any(k in all_text for k in ("邀请你", "来电", "等待接听")):
        state = "active"
    else:
        state = "ringing"

    # 名字
    patterns = list(c.get("name_patterns", []))

    def _from_texts(s_list: List[str]) -> Optional[str]:
        for pat in patterns:
            for s in s_list:
                try:
                    m = re.search(pat, s)
                except re.error:
                    continue
                if not m:
                    continue
                gd = m.groupdict()
                nm = _norm(gd.get("name") or "").strip(" -–—·:：|")
                if (nm and len(nm) <= 24 and nm not in noise and nm not in generic_titles
                        and not any(k in nm for k in ("接听", "挂断", "拒绝", "取消", "静音"))):
                    return nm
        return None

    name = _from_texts([title] + texts)
    if not name:
        t2 = title
        for k in ("语音通话", "视频通话", "来电", "正在呼叫", "等待接听", "通话中", "邀请你"):
            t2 = t2.replace(k, " ")
        t2 = _norm(t2).strip(" -–—·:：|")
        if (t2 and t2 not in generic_titles and t2 not in noise and len(t2) <= 24
                and not re.fullmatch(r"[\d\s:：./\-+()]+", t2)
                and not any(k in t2 for k in ("语音", "视频", "通话", "来电"))):
            name = t2
    if not name:
        for t in texts:
            cand = _norm(t)
            if not cand or len(cand) > 24:
                continue
            if cand in noise or cand in generic_titles or cand in answer_names or cand in hangup_names:
                continue
            if any(k in cand for k in ("通话", "接听", "挂断", "拒绝", "取消", "静音", "摄像头",
                                        "麦克风", "屏幕", "设置", "消息", "发送", "表情", "文件")):
                continue
            if re.fullmatch(r"[\d\s:：./\-+()]+", cand):
                continue
            if cand == title and title in generic_titles:
                continue
            name = cand
            break
    if not name:
        name = "未知联系人"

    kind_cn = "视频通话" if kind == "video" else "语音通话"
    sub = ("邀请你" if state == "ringing" else "正在") + kind_cn + "…"
    tag = "%s · %s" % (source, kind_cn)
    return {"source": source, "kind": kind, "tag": tag, "name": name, "sub": sub, "state": state}


# ---------------------------------------------------------------------------
# Notifier
# ---------------------------------------------------------------------------
@dataclass
class _Popup:
    data: Dict[str, Any]
    origin: str = "steam"          # "steam" | "dsh"
    hwnd: int = 0
    session_id: str = ""
    session_title: str = ""
    event_kind: str = ""
    source_key: str = ""
    fingerprint: str = ""


def _coerce_win(w: Any) -> Optional[WinInfo]:
    if isinstance(w, WinInfo):
        return w
    if isinstance(w, dict):
        rect = w.get("rect") or w.get("bounds") or (0, 0, 0, 0)
        try:
            rect_t = tuple(int(x) for x in rect)  # type: ignore[arg-type]
            if len(rect_t) != 4:
                rect_t = (0, 0, 0, 0)
        except Exception:
            rect_t = (0, 0, 0, 0)
        try:
            return WinInfo(
                hwnd=int(w.get("hwnd", 0)), pid=int(w.get("pid", 0)),
                exe=str(w.get("exe", "")), cls=str(w.get("cls", w.get("class", ""))),
                title=str(w.get("title", "")), rect=rect_t,
                visible=bool(w.get("visible", True)), enabled=bool(w.get("enabled", True)),
                minimized=bool(w.get("minimized", False)),
                foreground=bool(w.get("foreground", False)), cloaked=bool(w.get("cloaked", False)),
            )
        except Exception:
            return None
    return None


class Notifier:
    """Steam / WeChat / QQ 通知监听器。接口文档见模块顶部 docstring。"""

    OWNED_COMMANDS = ("popup_click", "msg_click", "call_click", "call_answer", "call_hangup")

    def __init__(self, event_cb: Optional[Callable[[Dict[str, Any]], Any]] = None, *,
                 poll_interval: Optional[float] = None,
                 popup_ttl_ms: Optional[int] = None,
                 rules: Optional[Dict[str, Any]] = None,
                 rules_path: Optional[str] = None,
                 dry_run: bool = False,
                 enable_steam: bool = True, enable_calls: bool = True,
                 window_provider: Optional[Callable[[], List[Any]]] = None,
                 uia: Any = None,
                 activator: Optional[Callable[[int], bool]] = None,
                 clock_ms: Optional[Callable[[], int]] = None,
                 debug: bool = False):
        self._rules = load_rules(rules_path, rules)
        self._event_cb = event_cb
        self._poll_interval = float(poll_interval if poll_interval is not None
                                    else self._rules.get("poll_interval", 0.5))
        self._popup_ttl_ms = int(popup_ttl_ms if popup_ttl_ms is not None
                                 else self._rules.get("popup_ttl_ms", 20000))
        self._dry_run = bool(dry_run)
        self._enable_steam = bool(enable_steam)
        self._enable_calls = bool(enable_calls)
        self._window_provider = window_provider or scan_windows
        self._uia = uia if uia is not None else UiaBridge()
        self._activator = activator or activate_window
        self._clock = clock_ms or (lambda: int(time.time() * 1000))
        self._debug = bool(debug)

        self._lock = threading.RLock()
        self._popups: List[_Popup] = []
        self._popup_seq = 0
        self._call_seq = 0
        self._call_data: Optional[Dict[str, Any]] = None
        self._call_hwnd = 0
        self._call_miss = 0
        self._origins: Dict[str, Dict[str, Any]] = {}
        self._steam_seen: Dict[int, Dict[str, Any]] = {}
        self._steam_ocr_cache: Dict[int, Tuple[str, str]] = {}
        self._wechat_call_cache: Dict[int, Dict[str, str]] = {}
        self._qq_call_cache: Dict[int, Dict[str, str]] = {}
        self._uia_cache: Dict[int, Tuple[int, List[Dict[str, Any]]]] = {}
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._closed = False
        self._last_tick_ms = 0

    # -- 日志 -------------------------------------------------------------
    def _debug_log(self, msg: str) -> None:
        if self._debug:
            try:
                _log.info("[notify] %s", msg)
            except Exception:
                pass
            try:
                sys.stderr.write("[notifications] %s\n" % msg)
                sys.stderr.flush()
            except Exception:
                pass

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Notifier 已关闭")
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_evt.clear()
            self._thread = threading.Thread(target=self._run, name="notifier-poll", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        if not self._dry_run:
            warmup_ocr()
        try:
            self.tick()
        except Exception:
            self._debug_log("tick 异常:\n" + traceback.format_exc())
        while not self._stop_evt.wait(self._poll_interval):
            try:
                self.tick()
            except Exception:
                self._debug_log("tick 异常:\n" + traceback.format_exc())

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._stop_evt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2.0)
        try:
            self._uia.close()
        except Exception:
            pass

    stop = close

    # -- 状态读取 ---------------------------------------------------------
    def _now(self) -> int:
        try:
            return int(self._clock())
        except Exception:
            return int(time.time() * 1000)

    def _popup_copy_locked(self, p: _Popup, now: int) -> Dict[str, Any]:
        d = dict(p.data)
        created = int(d.get("created_ms", 0))
        expires = int(d.get("expires_ms", 0))
        ttl = max(1, expires - created)
        rem = max(0, min(ttl, expires - int(now)))
        d["bar_pct"] = int(round(rem * 100.0 / ttl))
        return d

    def _state_popup_locked(self, now: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if not self._popups:
            return None
        now_v = self._now() if now is None else int(now)
        p = self._popups[0]
        if int(p.data.get("expires_ms", 0)) <= now_v:
            return None
        return self._popup_copy_locked(p, now_v)

    def _state_call_locked(self) -> Optional[Dict[str, Any]]:
        return dict(self._call_data) if self._call_data is not None else None

    def state_popup(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._state_popup_locked(self._now())

    def popup_for_state(self) -> Optional[Dict[str, Any]]:
        return self.state_popup()

    def state_call(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._state_call_locked()

    def call_for_state(self) -> Optional[Dict[str, Any]]:
        return self.state_call()

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            now = self._now()
            return {"popup": self._state_popup_locked(now), "call": self._state_call_locked()}

    # -- 内部工具 ---------------------------------------------------------
    def _find_popup_locked(self, popup_id: str) -> Optional[_Popup]:
        if not popup_id:
            return None
        for p in self._popups:
            if p.data.get("id") == popup_id:
                return p
        return None

    def _remove_popup_locked(self, p: _Popup, events: List[Dict[str, Any]],
                             event_type: str, reason: str, now: int) -> None:
        try:
            self._popups.remove(p)
        except ValueError:
            pass
        events.append({"type": event_type, "popup": self._popup_copy_locked(p, now), "reason": reason})

    def _record_expired_origin_locked(self, p: _Popup, now: int) -> None:
        self._origins[p.data["id"]] = {
            "origin": p.origin,
            "hwnd": p.hwnd,
            "session_id": p.session_id,
            "source": p.data.get("source"),
            "sender": (str(p.data.get("text", "")).split("：", 1)[0] if p.origin == "steam" else ""),
            "fp": p.fingerprint,
            "expired_ms": now,
        }

    def _cleanup_origins_locked(self, now: int) -> None:
        if not self._origins:
            return
        dead = [k for k, v in self._origins.items()
                if now - int(v.get("expired_ms", 0)) > ORIGIN_RETENTION_MS]
        for k in dead:
            self._origins.pop(k, None)

    def _expire_popups_locked(self, now: int, events: List[Dict[str, Any]]) -> None:
        while self._popups and int(self._popups[0].data.get("expires_ms", 0)) <= now:
            p = self._popups.pop(0)
            self._record_expired_origin_locked(p, now)
            if p.origin == "steam" and p.hwnd:
                seen = self._steam_seen.get(p.hwnd)
                if seen is not None and seen.get("popup_id") == p.data.get("id"):
                    seen["state"] = "dismissed"
            events.append({"type": "popup_expired", "popup": self._popup_copy_locked(p, now)})

    def _uia_tree_locked(self, hwnd: int, now: int, ttl_ms: int) -> List[Dict[str, Any]]:
        hit = self._uia_cache.get(hwnd)
        if hit is not None and (now - hit[0]) < max(0, int(ttl_ms)):
            return hit[1]
        nodes: List[Dict[str, Any]] = []
        try:
            res = self._uia.tree(int(hwnd), 8, 260)
            if isinstance(res, list):
                nodes = res
        except Exception as e:
            self._debug_log("UIA tree 失败 hwnd=%s: %s" % (hwnd, e))
        self._uia_cache[hwnd] = (now, nodes)
        if len(self._uia_cache) > 96:
            # 删掉最旧的
            for k in sorted(self._uia_cache.keys(), key=lambda kk: self._uia_cache[kk][0])[:32]:
                self._uia_cache.pop(k, None)
        return nodes

    def _cleanup_uia_cache_locked(self, windows: List[WinInfo], now: int) -> None:
        if not self._uia_cache:
            return
        alive = {w.hwnd for w in windows}
        dead = [k for k, v in self._uia_cache.items()
                if k not in alive and (now - v[0]) > 3000]
        for k in dead:
            self._uia_cache.pop(k, None)

    def _dispatch(self, events: List[Dict[str, Any]]) -> None:
        cb = self._event_cb
        if not cb or not events:
            return
        for ev in events:
            try:
                cb(ev)
            except Exception:
                self._debug_log("event_cb 异常:\n" + traceback.format_exc())

    # -- 轮询主逻辑 -------------------------------------------------------
    def tick(self, now_ms: Optional[int] = None) -> Dict[str, Any]:
        events: List[Dict[str, Any]] = []
        with self._lock:
            now = int(now_ms) if now_ms is not None else self._now()
            self._last_tick_ms = now
            self._expire_popups_locked(now, events)
            self._cleanup_origins_locked(now)

            windows: List[WinInfo] = []
            if self._enable_steam or self._enable_calls:
                try:
                    raw_wins = self._window_provider() or []
                except Exception as e:
                    self._debug_log("window_provider 失败: %s" % e)
                    raw_wins = []
                for raw in raw_wins:
                    w = _coerce_win(raw)
                    if w is not None:
                        windows.append(w)

            if self._enable_steam:
                try:
                    self._process_steam_locked(windows, now, events)
                except Exception:
                    self._debug_log("steam 处理异常:\n" + traceback.format_exc())
            if self._enable_calls:
                try:
                    self._process_calls_locked(windows, now, events)
                except Exception:
                    self._debug_log("call 处理异常:\n" + traceback.format_exc())
            self._cleanup_uia_cache_locked(windows, now)

            snap = {"popup": self._state_popup_locked(now), "call": self._state_call_locked()}
        self._dispatch(events)
        return snap

    def _process_steam_locked(self, windows: List[WinInfo], now: int,
                              events: List[Dict[str, Any]]) -> None:
        st = self._rules.get("steam", {})
        exes = {str(e).lower() for e in st.get("exe", [])}
        inc_cls = set(st.get("include_classes", []))
        exc_cls = set(st.get("exclude_classes", []))
        exc_titles = set(st.get("exclude_titles", []))
        min_w = int(st.get("min_width", 140))
        min_h = int(st.get("min_height", 40))
        max_w = int(st.get("max_width", 640))
        max_h = int(st.get("max_height", 320))
        ttl = int(st.get("uia_ttl_ms", 600))

        cands: List[Tuple[WinInfo, bool]] = []
        steam_fg_now = False
        for w in windows:
            if w.exe.lower() not in exes:
                continue
            if not w.visible and not w.foreground:
                continue
            if w.cloaked:
                continue
            if w.foreground:
                steam_fg_now = True
            if w.minimized:
                continue
            # Steam's desktop "好友消息" toast is a small SDL_app CEF window (about
            # 425x105, title empty); its text is not exposed via UIA -> OCR fallback.
            is_toast_win = (w.cls == "SDL_app" and (
                str(w.title or "").lower().startswith("notificationtoasts")
                or (330 <= w.width <= 560 and 70 <= w.height <= 170)))
            if w.cls in exc_cls and w.cls not in inc_cls and not is_toast_win:
                continue
            if w.width < min_w or w.height < min_h:
                continue
            if w.width > max_w or w.height > max_h:
                continue
            if w.title in exc_titles and (w.width >= 700 or w.height >= 500) and not is_toast_win:
                continue
            cands.append((w, is_toast_win))

        present = set()
        for w, is_toast_win in cands:
            nodes = self._uia_tree_locked(w.hwnd, now, ttl)
            parsed = parse_steam_info(w.title, nodes, self._rules)
            if not parsed and is_toast_win:
                parsed = self._steam_ocr_cache.get(w.hwnd)
                if parsed is None:
                    lines = ocr_steam_toast(w, self._debug_log)
                    parsed = parse_steam_ocr_lines(lines)
                    hint = parsed[0] if parsed else (lines[0] if lines else "")
                    chat_title = guess_steam_chat_title(windows, hint)
                    if chat_title:
                        latest = ocr_steam_chat_latest(chat_title, self._debug_log)
                        if latest:
                            parsed = (chat_title.strip(), latest)
                        elif parsed:
                            parsed = (chat_title.strip(), parsed[1])
                    if parsed is not None:
                        self._steam_ocr_cache[w.hwnd] = parsed
                        self._debug_log("steam parsed: %r" % (parsed,))
            if not parsed:
                continue
            sender, text = parsed
            if _looks_like_url_text(sender + "：" + text) or _is_steam_internal_name(sender):
                continue
            if is_toast_win:
                # Prefer the exact contact name from an existing Steam chat window
                # (OCR of the small toast can misread a character or two).
                sn = _sender_norm(sender)
                if sn:
                    for ww in windows:
                        if (ww.exe or "").lower() not in exes or ww.cls != "SDL_app":
                            continue
                        t = (ww.title or "").strip()
                        if not t or t == "Steam" or t.lower().startswith("notificationtoasts"):
                            continue
                        tn = _sender_norm(t)
                        if tn and (tn == sn or tn.startswith(sn) or sn in tn):
                            sender = t
                            break
            fp = sender + "\x1f" + text
            seen = self._steam_seen.get(w.hwnd)
            if seen is None:
                seen = {"fp": fp, "popup_id": None, "state": "new", "ever_not_fg": not w.foreground}
                self._steam_seen[w.hwnd] = seen

            if seen.get("fp") != fp:
                old = self._find_popup_locked(seen.get("popup_id") or "")
                if old is not None and old.origin == "steam":
                    self._remove_popup_locked(old, events, "popup_resolved", "replaced", now)
                seen.update({"fp": fp, "popup_id": None, "state": "new",
                             "ever_not_fg": not w.foreground})

            if seen["state"] == "new":
                dup = None
                for p in self._popups:
                    if p.origin == "steam" and p.fingerprint == fp:
                        dup = p
                        break
                if dup is not None:
                    seen["popup_id"] = dup.data["id"]
                    seen["state"] = "active"
                    dup.hwnd = w.hwnd
                else:
                    self._popup_seq += 1
                    pid = "p%d" % self._popup_seq
                    data = {
                        "id": pid, "kind": "notify", "source": "STEAM", "tag": "STEAM",
                        "title": "", "text": "%s：%s" % (sender, text),
                        "created_ms": now, "expires_ms": now + self._popup_ttl_ms,
                        "bar_pct": 100,
                    }
                    p = _Popup(data=data, origin="steam", hwnd=w.hwnd,
                               source_key="steam", fingerprint=fp)
                    self._popups.append(p)
                    if len(self._popups) > MAX_QUEUE:
                        # 队列保护：挤掉最旧的，不计入列表（极端情况）
                        dropped = self._popups.pop(0)
                        self._debug_log("popup 队列超过 %d，丢弃 %s" % (MAX_QUEUE, dropped.data.get("id")))
                    seen["popup_id"] = pid
                    seen["state"] = "active"
                    events.append({"type": "popup_new", "popup": self._popup_copy_locked(p, now)})
            elif seen["state"] == "active":
                pop = self._find_popup_locked(seen.get("popup_id") or "")
                if pop is None:
                    seen["state"] = "dismissed"
                else:
                    if pop.hwnd != w.hwnd:
                        pop.hwnd = w.hwnd
                    if not w.foreground:
                        seen["ever_not_fg"] = True
                    if w.foreground and seen.get("ever_not_fg"):
                        # 出现后曾被观察到非前台，如今变成前台 → 用户操作了通知窗
                        self._remove_popup_locked(pop, events, "popup_resolved", "handled", now)
                        seen["state"] = "dismissed"
            # state == "dismissed": 同一指纹窗口还在，不重复弹
            present.add(w.hwnd)

        # 窗口消失
        disappear_resolves = bool(st.get("disappear_resolves", False))
        for hwnd in list(self._steam_seen.keys()):
            if hwnd in present:
                continue
            seen = self._steam_seen.get(hwnd)
            if seen is None:
                continue
            pop = self._find_popup_locked(seen.get("popup_id") or "")
            if pop is None:
                # 弹窗已过期/已点击且窗口也没了 → 清掉跟踪；窗口还在时不进这里（present 里有）
                self._steam_seen.pop(hwnd, None)
                continue
            if disappear_resolves or steam_fg_now:
                self._steam_seen.pop(hwnd, None)
                self._remove_popup_locked(pop, events, "popup_resolved", "handled", now)
            else:
                # 通知窗自己隐藏了（可能点了 NOACTIVATE toast，也可能 Steam 自动收起）：
                # 手机弹窗保留到 20 秒后进消息列表；点击时回退激活 Steam 主窗口。
                # 保留 seen 记录一小会儿：同一 hwnd 再次可见且指纹相同则不会重复弹。
                pop.hwnd = 0
            self._steam_ocr_cache.pop(hwnd, None)

    def _process_calls_locked(self, windows: List[WinInfo], now: int,
                              events: List[Dict[str, Any]]) -> None:
        c = self._rules.get("call", {})
        sources = c.get("sources", {}) or {}
        ttl = int(c.get("uia_ttl_ms", 700))
        detected = None  # (source, WinInfo, info)
        for src, rule in sources.items():
            exes = {str(e).lower() for e in rule.get("exe", [])}
            exc_cls = set(rule.get("exclude_classes", []))
            exc_titles = set(rule.get("exclude_titles", []))
            main_titles = set(rule.get("main_titles", []))
            keyw = rule.get("title_keywords") or c.get("title_keywords", [])
            for w in windows:
                if w.exe.lower() not in exes:
                    continue
                if not w.visible or w.cloaked:
                    continue
                if w.cls in exc_cls:
                    continue
                if w.title in exc_titles:
                    continue
                kw_hit = any(k in w.title for k in keyw)
                if (w.title in main_titles and w.width >= int(c.get("main_min_width", 800))
                        and w.height >= int(c.get("main_min_height", 500))):
                    continue
                if (w.width < int(c.get("small_min_width", 120))
                        or w.height < int(c.get("small_min_height", 90))) and not kw_hit:
                    continue
                nodes: List[Dict[str, Any]] = []
                if kw_hit or (w.width < 1000 and w.height < 800):
                    nodes = self._uia_tree_locked(w.hwnd, now, ttl)
                info = parse_call_info(src, w, nodes, self._rules)
                if (info is not None and src == "QQ" and (w.exe or "").lower() == "qq.exe"
                        and "通话" in (w.title or "")):
                    qq_info = self._qq_call_cache.get(w.hwnd)
                    if qq_info is None:
                        qq_info = detect_qq_call(w, self._debug_log)
                        if qq_info is not None:
                            self._qq_call_cache[w.hwnd] = qq_info
                    if qq_info is not None:
                        info = qq_info
                if not info and src == "WECHAT":
                    info = self._wechat_call_cache.get(w.hwnd)
                    if info is None:
                        info = detect_wechat_call(w, self._debug_log)
                        if info is not None:
                            self._wechat_call_cache[w.hwnd] = info
                if info:
                    detected = (src, w, info)
                    break
            if detected:
                break

        if detected is not None:
            src, w, info = detected
            self._call_miss = 0
            if (self._call_data is not None and self._call_hwnd == w.hwnd
                    and self._call_data.get("source") == src
                    and self._call_data.get("kind") == info["kind"]):
                old = dict(self._call_data)
                new_data = dict(self._call_data)
                new_data.update(info)
                if new_data != old:
                    self._call_data = new_data
                    events.append({"type": "call_changed", "call": dict(new_data), "old": old})
            else:
                old = dict(self._call_data) if self._call_data is not None else None
                self._call_seq += 1
                data = {"id": "c%d" % self._call_seq}
                data.update(info)
                self._call_data = data
                self._call_hwnd = w.hwnd
                events.append({"type": "call_changed", "call": dict(data), "old": old})
        else:
            if self._call_data is not None:
                self._call_miss += 1
                miss_limit = max(1, int(c.get("miss_ticks", 1)))
                if self._call_miss >= miss_limit:
                    old = self._call_data
                    self._call_data = None
                    self._call_hwnd = 0
                    self._wechat_call_cache.clear()
                    self._qq_call_cache.clear()
                    self._call_miss = 0
                    events.append({"type": "call_changed", "call": None, "old": dict(old)})

    # -- 激活辅助 ---------------------------------------------------------
    def _find_steam_main_hwnd_locked(self) -> int:
        st = self._rules.get("steam", {})
        exes = {str(e).lower() for e in st.get("exe", [])}
        try:
            raw_wins = self._window_provider() or []
        except Exception:
            raw_wins = []
        best = None  # (score, hwnd)
        for raw in raw_wins:
            w = _coerce_win(raw)
            if w is None or w.exe.lower() not in exes:
                continue
            if not w.visible or w.cloaked:
                continue
            if w.cls in ("GameOverlayUI",):
                continue
            if w.minimized and w.title.strip() != "Steam":
                continue
            if (w.title or "").strip().lower().startswith("notificationtoasts"):
                continue
            if w.area < 200000:
                continue
            score = (w.title.strip() == "Steam", w.area)
            if best is None or score > best[0]:
                best = (score, w.hwnd)
        return best[1] if best else 0

    def _find_steam_chat_hwnd_locked(self, sender: str) -> int:
        """Find an open/minimized Steam chat window whose title matches the sender."""
        sender = (sender or "").strip()
        if not sender:
            return 0
        sn = _sender_norm(sender)
        try:
            raw_ws = self._window_provider() or []
        except Exception:
            return 0
        ws = []
        for raw in raw_ws:
            w = _coerce_win(raw)
            if w is not None:
                ws.append(w)
        chats: List[WinInfo] = []
        for w in ws:
            if (w.exe or "").lower() not in ("steamwebhelper.exe", "steam.exe"):
                continue
            if w.cls != "SDL_app":
                continue
            t = (w.title or "").strip()
            if not t or t == "Steam" or t.lower().startswith("notificationtoasts"):
                continue
            chats.append(w)
        for w in chats:
            t = (w.title or "").strip()
            tn = _sender_norm(t)
            if sender in t or (sn and tn and (sn in tn or tn in sn)):
                return w.hwnd
        return chats[0].hwnd if len(chats) == 1 else 0

    def _activate_steam_locked(self, hwnd: int, sender: str = "") -> bool:
        ok = False
        chat = self._find_steam_chat_hwnd_locked(sender)
        if chat:
            try:
                if self._activator(chat):
                    return True
            except Exception:
                pass
        h = int(hwnd or 0)
        if h and (self._activator is not activate_window or is_window(h)):
            try:
                ok = bool(self._activator(h))
            except Exception:
                ok = False
        # 无论通知窗是否激活成功，再尝试把 Steam 主窗口（聊天所在）调到前台
        main = self._find_steam_main_hwnd_locked()
        if main and main != h:
            try:
                if self._activator(main):
                    ok = True
            except Exception:
                pass
        return ok

    def activate_steam(self, hwnd: Optional[int] = None) -> bool:
        """供 daemon 在 msg_click 时调用：激活 Steam 窗口（或主窗口）。"""
        with self._lock:
            return self._activate_steam_locked(int(hwnd or 0))

    def _mouse_click_screen(self, x: int, y: int) -> bool:
        try:
            u = ctypes.windll.user32
            u.SetCursorPos(int(x), int(y))
            time.sleep(0.05)
            u.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
            time.sleep(0.03)
            u.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
            return True
        except Exception:
            return False

    # -- 命令处理 ---------------------------------------------------------
    def handle_cmd(self, cmd: Any) -> Dict[str, Any]:
        """处理通知相关 /cmd。返回 {"ok":bool,"handled":bool,...}。"""
        if isinstance(cmd, str):
            cmd = {"type": cmd}
        if not isinstance(cmd, dict):
            return {"ok": False, "handled": True, "msg": "无效命令"}
        t = str(cmd.get("type") or "")
        cid = cmd.get("id")
        cid_s = "" if cid is None else str(cid)
        events: List[Dict[str, Any]] = []
        result: Dict[str, Any]
        with self._lock:
            now = self._now()
            if t == "popup_click":
                pop = self._find_popup_locked(cid_s)
                if pop is None:
                    result = {"ok": False, "handled": True, "msg": "弹窗不存在或已关闭"}
                else:
                    self._remove_popup_locked(pop, events, "popup_clicked", "clicked", now)
                    if pop.origin == "steam":
                        sender = str(pop.data.get("text", "")).split("：", 1)[0]
                        ok = self._activate_steam_locked(pop.hwnd, sender)
                        result = {"ok": bool(ok), "handled": True,
                                  "msg": "" if ok else "未能激活 Steam 窗口"}
                    elif pop.origin == "dsh":
                        events.append({"type": "dsh_click", "sessionId": pop.session_id,
                                       "id": pop.data.get("id")})
                        result = {"ok": True, "handled": True, "forwarded": "dsh"}
                    else:
                        result = {"ok": True, "handled": True}
            elif t == "call_click":
                if self._call_data is None or self._call_data.get("id") != cid_s:
                    result = {"ok": False, "handled": True, "msg": "通话不存在或已结束"}
                else:
                    try:
                        ok = bool(self._activator(self._call_hwnd))
                    except Exception:
                        ok = False
                    result = {"ok": ok, "handled": True,
                              "msg": "" if ok else "未能激活通话窗口"}
            elif t in ("call_answer", "call_hangup"):
                if self._call_data is None or self._call_data.get("id") != cid_s:
                    result = {"ok": False, "handled": True, "msg": "通话不存在或已结束"}
                else:
                    key = "button_answer" if t == "call_answer" else "button_hangup"
                    names = list(self._rules.get("call", {}).get(key, []))
                    which = "answer" if t == "call_answer" else "hangup"
                    is_wx = self._call_data.get("source") in ("WECHAT", "QQ")
                    try:
                        resp = self._uia.invoke(self._call_hwnd, names, dry_run=self._dry_run) or {}
                    except Exception as e:
                        resp = {"ok": False, "err": str(e)}
                    if self._dry_run:
                        if resp.get("ok"):
                            found = resp.get("found")
                            result = {
                                "ok": True, "handled": True, "dry_run": True, "invoked": False,
                                "found": found,
                                "msg": ("干跑：将点击 " + str(found)) if found
                                       else ("干跑：未找到按钮(" + str(resp.get("err") or "") + ")"),
                            }
                        elif is_wx and wechat_call_button_screen_pos(self._call_hwnd, which) is not None:
                            pos = wechat_call_button_screen_pos(self._call_hwnd, which)
                            result = {"ok": bool(pos), "handled": True, "dry_run": True,
                                      "invoked": False, "msg": "干跑：将点击微信按钮 " + str(pos)}
                        else:
                            result = {"ok": False, "handled": True, "dry_run": True,
                                      "msg": "UI Automation 不可用: " + str(resp.get("err") or "")}
                    else:
                        ok = bool(resp.get("ok") and resp.get("invoked"))
                        if not ok and is_wx:
                            pos = wechat_call_button_screen_pos(self._call_hwnd, which)
                            if pos is not None:
                                ok = self._mouse_click_screen(pos[0], pos[1])
                            else:
                                ok = False
                        result = {"ok": ok, "handled": True, "found": resp.get("found"),
                                  "msg": "" if ok else str(resp.get("err") or "未能点击按钮")}
            elif t == "msg_click":
                result = self._handle_msg_click_locked(cmd, events, now)
            else:
                result = {"ok": False, "handled": False, "msg": "notifications 不处理该命令"}
        self._dispatch(events)
        return result

    def _handle_msg_click_locked(self, cmd: Dict[str, Any], events: List[Dict[str, Any]],
                                 now: int) -> Dict[str, Any]:
        cid = str(cmd.get("id") or "")
        src = str(cmd.get("source") or "").upper()
        rec = self._origins.get(cid)
        if rec is not None:
            origin = rec.get("origin")
            if origin == "steam":
                hwnd = int(rec.get("hwnd") or cmd.get("hwnd") or 0)
                ok = self._activate_steam_locked(hwnd, rec.get("sender") or "")
                self._origins.pop(cid, None)
                return {"ok": bool(ok), "handled": True,
                        "msg": "" if ok else "未能激活 Steam 窗口"}
            if origin == "dsh":
                events.append({"type": "dsh_click", "sessionId": rec.get("session_id") or "", "id": cid})
                return {"ok": True, "handled": True, "forwarded": "dsh"}
        if src == "STEAM":
            hwnd = int(cmd.get("hwnd") or 0)
            ok = self._activate_steam_locked(hwnd, str(cmd.get("sender") or ""))
            return {"ok": bool(ok), "handled": True, "msg": "" if ok else "未能激活 Steam 窗口"}
        if src == "DSH":
            events.append({"type": "dsh_click",
                           "sessionId": str(cmd.get("sessionId") or cmd.get("session_id") or ""),
                           "id": cid})
            return {"ok": True, "handled": True, "forwarded": "dsh"}
        return {"ok": False, "handled": False, "msg": "该消息不属于通知模块"}

    # -- DSH 事件接入（可选辅助） ----------------------------------------
    def _resolve_dsh_locked(self, session_id: str, events: List[Dict[str, Any]], now: int) -> int:
        removed = 0
        if session_id:
            for p in list(self._popups):
                if p.origin == "dsh" and p.session_id == session_id:
                    self._remove_popup_locked(p, events, "popup_resolved", "dsh_resolved", now)
                    removed += 1
            dead = [k for k, v in self._origins.items()
                    if v.get("origin") == "dsh" and v.get("session_id") == session_id]
            for k in dead:
                self._origins.pop(k, None)
            if removed:
                events.append({"type": "dsh_resolved", "sessionId": session_id})
        return removed

    def resolve_dsh(self, session_id: str) -> bool:
        events: List[Dict[str, Any]] = []
        with self._lock:
            now = self._now()
            removed = self._resolve_dsh_locked(str(session_id or ""), events, now)
        self._dispatch(events)
        return removed > 0

    def ingest_dsh(self, event: Any) -> Optional[Dict[str, Any]]:
        """DSH 事件 → popup（可选辅助）。返回 popup dict 或 None。"""
        if isinstance(event, str):
            ev: Dict[str, Any] = {"event": event}
        elif isinstance(event, dict):
            ev = event
        else:
            return None
        etype = str(ev.get("type") or "").lower()
        ekind = str(ev.get("event") or "").lower()
        session_id = str(ev.get("sessionId") or ev.get("session_id") or "")
        events: List[Dict[str, Any]] = []
        result: Optional[Dict[str, Any]] = None
        with self._lock:
            now = self._now()
            if etype == "dsh_resolve" or ekind == "dsh_resolve":
                self._resolve_dsh_locked(session_id, events, now)
            elif ekind in ("waiting", "completed") or etype in ("waiting", "completed"):
                kind = ekind if ekind in ("waiting", "completed") else etype
                text = str(ev.get("text") or "").strip()
                if not text:
                    text = ("DSH 正在等待你的回应/确认" if kind == "waiting"
                            else "对话请求已完成 · 点击查看")
                session_title = str(ev.get("sessionTitle") or ev.get("session_title") or "")
                existing: Optional[_Popup] = None
                for p in self._popups:
                    if p.origin == "dsh" and p.session_id == session_id:
                        existing = p
                        break
                if existing is not None:
                    existing.data["text"] = text
                    existing.data["created_ms"] = now
                    existing.data["expires_ms"] = now + self._popup_ttl_ms
                    existing.event_kind = kind
                    existing.session_title = session_title
                    result = self._popup_copy_locked(existing, now)
                    events.append({"type": "popup_updated", "popup": result})
                else:
                    self._popup_seq += 1
                    pid = "p%d" % self._popup_seq
                    data = {
                        "id": pid, "kind": "notify", "source": "DSH", "tag": "DSH", "title": "",
                        "text": text, "created_ms": now, "expires_ms": now + self._popup_ttl_ms,
                        "bar_pct": 100,
                    }
                    p = _Popup(data=data, origin="dsh", session_id=session_id,
                               session_title=session_title, event_kind=kind,
                               source_key="dsh:" + session_id,
                               fingerprint=session_id + "|" + kind)
                    self._popups.append(p)
                    result = self._popup_copy_locked(p, now)
                    events.append({"type": "popup_new", "popup": result})
            else:
                result = None
        self._dispatch(events)
        return result


# ---------------------------------------------------------------------------
# 只读探测 & 命令行
# ---------------------------------------------------------------------------
def probe_windows(include_uia: bool = False, rules: Optional[Dict[str, Any]] = None,
                  uia: Any = None) -> List[Dict[str, Any]]:
    """只读探测：扫描可见窗口，标注候选分类；不激活窗口、不点按钮、不弹任何东西。"""
    rules_v = rules or load_rules()
    wins = scan_windows()
    st = rules_v.get("steam", {})
    call_rules = rules_v.get("call", {})
    steam_exes = {str(e).lower() for e in st.get("exe", [])}
    call_exes = set()
    for src, rule in (call_rules.get("sources") or {}).items():
        call_exes |= {str(e).lower() for e in rule.get("exe", [])}
    bridge = uia
    rows: List[Dict[str, Any]] = []
    for w in wins:
        row: Dict[str, Any] = {
            "hwnd": w.hwnd, "exe": w.exe, "cls": w.cls, "title": w.title,
            "rect": list(w.rect), "visible": w.visible, "enabled": w.enabled,
            "minimized": w.minimized, "foreground": w.foreground, "cloaked": w.cloaked,
            "is_steam_process": w.exe.lower() in steam_exes,
            "is_call_process": w.exe.lower() in call_exes,
        }
        if include_uia and (w.exe.lower() in steam_exes or w.exe.lower() in call_exes):
            nodes: List[Dict[str, Any]] = []
            if bridge is not None:
                try:
                    nodes = bridge.tree(w.hwnd, 8, 260) or []
                except Exception:
                    nodes = []
            row["uia_texts"] = _uia_texts(nodes, 40)
            row["uia_node_count"] = len(nodes)
            row["steam_parse"] = None
            if w.exe.lower() in steam_exes:
                sp = parse_steam_info(w.title, nodes, rules_v)
                row["steam_parse"] = list(sp) if sp else None
            row["call_parse"] = None
            for src in (call_rules.get("sources") or {}):
                rule = call_rules["sources"][src]
                if w.exe.lower() in {str(e).lower() for e in rule.get("exe", [])}:
                    row["call_parse"] = parse_call_info(src, w, nodes, rules_v)
                    break
        rows.append(row)
    return rows


def _print_lines(lines: List[str]) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    for ln in lines:
        print(ln)
    sys.stdout.flush()


def _cli_probe(argv: List[str]) -> int:
    use_uia = "--uia" in argv
    show_all = "--all" in argv
    bridge = None
    if use_uia:
        bridge = UiaBridge()
    rows = probe_windows(include_uia=use_uia, uia=bridge)
    if bridge is not None:
        bridge.close()
    lines = ["visible windows: %d  (只读探测，未激活任何窗口)" % len(rows)]
    for r in rows:
        if not show_all and not r["is_steam_process"] and not r["is_call_process"]:
            continue
        flag = ""
        if r["is_steam_process"]:
            flag += " [STEAM进程]"
        if r["is_call_process"]:
            flag += " [微信/QQ进程]"
        if r["foreground"]:
            flag += " [前台]"
        if r["minimized"]:
            flag += " [最小化]"
        lines.append("hwnd=%-10s exe=%-22s cls=%-42s rect=%s title=%r%s" % (
            r["hwnd"], r["exe"], r["cls"], tuple(r["rect"]), r["title"], flag))
        if use_uia:
            lines.append("    uia_nodes=%s texts=%r" % (r.get("uia_node_count"), (r.get("uia_texts") or [])[:8]))
            if r.get("steam_parse"):
                lines.append("    steam_parse=%r" % (r["steam_parse"],))
            if r.get("call_parse"):
                lines.append("    call_parse=%r" % (r["call_parse"],))
    if not show_all:
        lines.append("（只列出 Steam/微信/QQ 进程窗口；加 --all 显示全部可见窗口）")
    _print_lines(lines)
    return 0


def _cli_dump(argv: List[str]) -> int:
    if not argv:
        _print_lines(["用法: notifications.py dump <hwnd> [depth] [maxnodes]"])
        return 2
    hwnd = int(argv[0], 0)
    depth = int(argv[1]) if len(argv) > 1 else 8
    nodes_max = int(argv[2]) if len(argv) > 2 else 300
    bridge = UiaBridge()
    nodes = bridge.tree(hwnd, depth, nodes_max)
    bridge.close()
    lines = ["UIA nodes: %d  hwnd=%s" % (len(nodes), hwnd)]
    for n in nodes:
        lines.append("%s%-14s %r cls=%r aid=%r rect=%s%s%s" % (
            "  " * int(n.get("depth", 0)), n.get("ct", ""), n.get("name", ""),
            n.get("cls", ""), n.get("aid", ""), n.get("rect"),
            " [invokable]" if n.get("invokable") else "",
            " [offscreen]" if n.get("offscreen") else ""))
    _print_lines(lines)
    return 0


def _cli_invoke(argv: List[str]) -> int:
    if len(argv) < 2:
        _print_lines(["用法: notifications.py invoke <hwnd> <名字1,名字2,...> [--do]"])
        return 2
    hwnd = int(argv[0], 0)
    names = [x.strip() for x in argv[1].split(",") if x.strip()]
    dry = "--do" not in argv
    bridge = UiaBridge()
    resp = bridge.invoke(hwnd, names, dry_run=dry)
    bridge.close()
    _print_lines([json.dumps(resp, ensure_ascii=False)])
    return 0


def _cli_watch(argv: List[str]) -> int:
    seconds = float(argv[0]) if argv else 10.0
    last_state = {"popup": None, "call": None}
    lines: List[str] = []

    def cb(ev):
        lines.append("EVENT " + json.dumps(ev, ensure_ascii=False))
        _print_lines([lines[-1]])

    n = Notifier(event_cb=cb, dry_run=True, debug="--debug" in argv)
    lines.append("watch %.1fs（dry_run，只读；Ctrl+C 退出）" % seconds)
    _print_lines([lines[-1]])
    t0 = time.time()
    try:
        while time.time() - t0 < seconds:
            snap = n.tick()
            if snap != last_state:
                last_state = snap
                _print_lines(["STATE " + json.dumps(snap, ensure_ascii=False)])
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        n.close()
    return 0


def _cli_selftest() -> int:
    import importlib.util
    path = os.path.join(HERE, "notifications_selftest.py")
    if not os.path.exists(path):
        _print_lines(["自测脚本不存在: " + path])
        return 2
    spec = importlib.util.spec_from_file_location("notifications_selftest", path)
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    assert spec and spec.loader
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    runner = getattr(mod, "main", None)
    if callable(runner):
        return int(runner())
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        _print_lines([
            "用法: notifications.py <probe|dump|invoke|watch|build-helper|selftest> [参数]",
            "  probe [--uia] [--all]",
            "  dump <hwnd> [depth] [maxnodes]",
            "  invoke <hwnd> <名字1,名字2,...> [--do]",
            "  watch [seconds]",
            "  build-helper",
            "  selftest",
        ])
        return 0
    cmd = args[0]
    if cmd == "probe":
        return _cli_probe(args[1:])
    if cmd == "dump":
        return _cli_dump(args[1:])
    if cmd == "invoke":
        return _cli_invoke(args[1:])
    if cmd == "watch":
        return _cli_watch(args[1:])
    if cmd == "build-helper":
        ok = compile_uia_helper()
        _print_lines(["build-helper: " + ("OK " if ok else "FAILED ") + HELPER_EXE])
        return 0 if ok else 1
    if cmd == "selftest":
        return _cli_selftest()
    _print_lines(["未知命令: " + cmd])
    return 2


if __name__ == "__main__":
    sys.exit(main())
