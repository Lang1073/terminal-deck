#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""notifications.py 的离线自测（不依赖真实 Steam/微信/QQ 窗口，不激活窗口，不点按钮）。

运行：
    python notifications_selftest.py
    python notifications.py selftest
    python -m unittest notifications_selftest -v

用桩数据（FakeUia / FakeClock / FakeActivator）覆盖：
  - Steam popup 生成/字段/去重/20 秒过期进列表事件/点击撤掉/电脑前台处理撤掉/窗口消失策略
  - Steam 两行文本提取 & “谁：内容”提取 & 噪声过滤
  - 微信/QQ 通话窗口识别、字段、稳定性、窗口消失清空、QQ 视频标题取名
  - 普通聊天窗口/主窗口不误判
  - call_click / call_answer / call_hangup（干跑 + 真实 Invoke 桩）
  - DSH ingest_dsh / resolve_dsh / 过期 / msg_click 转发
  - 未知命令返回 handled False；popup FIFO 队列
  - 后台线程 start()/close()
  - 规则覆盖（disappear_resolves）
"""

import os
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import notifications as nt  # noqa: E402
from notifications import Notifier, WinInfo, parse_call_info, parse_steam_info  # noqa: E402


T0 = 1_700_000_000_000


class FakeClock:
    def __init__(self, t=T0):
        self.t = int(t)

    def __call__(self):
        return self.t

    def advance(self, ms):
        self.t += int(ms)
        return self.t


class FakeUia:
    """按 hwnd 返回预设 UIA 节点；invoke 只做查找，不触碰真实桌面。"""

    def __init__(self, trees=None, available=True):
        self.trees = dict(trees or {})
        self.available = available
        self.tree_calls = []
        self.invoke_calls = []
        self.closed = False

    def tree(self, hwnd, max_depth=8, max_nodes=300):
        self.tree_calls.append((hwnd, max_depth, max_nodes))
        if not self.available:
            return []
        return [dict(n) for n in self.trees.get(hwnd, [])]

    def invoke(self, hwnd, names, dry_run=False):
        self.invoke_calls.append((hwnd, list(names), dry_run))
        if not self.available:
            return {"ok": False, "err": "UIA unavailable"}
        for want in names:
            for n in self.trees.get(hwnd, []):
                if not n.get("invokable"):
                    continue
                if n.get("offscreen") or not n.get("enabled", True):
                    continue
                if str(n.get("name", "")).strip().lower() == str(want).strip().lower():
                    return {"ok": True, "invoked": not dry_run, "dry_run": dry_run,
                            "found": n.get("name"), "control_type": n.get("ct", "Button")}
        return {"ok": True, "invoked": False, "dry_run": dry_run, "found": None,
                "err": "button not found"}

    def close(self):
        self.closed = True


class FakeActivator:
    def __init__(self, result=True):
        self.calls = []
        self.result = result

    def __call__(self, hwnd):
        self.calls.append(int(hwnd))
        return self.result


def steam_win(hwnd=100, fg=False, title="Steam", exe="steamwebhelper.exe",
              cls="Chrome_WidgetWin_1", rect=(100, 100, 460, 220)):
    return WinInfo(hwnd=hwnd, exe=exe, cls=cls, title=title, rect=rect, foreground=fg)


def steam_main_win(hwnd=101, fg=False):
    return WinInfo(hwnd=hwnd, exe="steam.exe", cls="Steam", title="Steam",
                   rect=(0, 0, 1600, 900), foreground=fg)


def steam_nodes(sender, text):
    return [
        {"name": sender, "ct": "Text", "offscreen": False, "invokable": False},
        {"name": text, "ct": "Text", "offscreen": False, "invokable": False},
        {"name": "关闭", "ct": "Button", "offscreen": False, "invokable": True},
    ]


def wechat_call_win(hwnd=200, title="语音通话", exe="Weixin.exe"):
    return WinInfo(hwnd=hwnd, exe=exe, cls="Qt51514QWindowIcon", title=title,
                   rect=(100, 100, 460, 560))


def wechat_call_nodes():
    return [
        {"name": "李四", "ct": "Text", "offscreen": False, "invokable": False},
        {"name": "邀请你语音通话", "ct": "Text", "offscreen": False, "invokable": False},
        {"name": "接听", "ct": "Button", "offscreen": False, "invokable": True, "enabled": True},
        {"name": "挂断", "ct": "Button", "offscreen": False, "invokable": True, "enabled": True},
    ]


def qq_video_win(hwnd=300, title="视频通话 - 王五"):
    return WinInfo(hwnd=hwnd, exe="QQ.exe", cls="TXGuiFoundation", title=title,
                   rect=(100, 100, 460, 500))


class BaseCase(unittest.TestCase):
    def make(self, windows=None, trees=None, dry_run=True, rules=None,
             activator=None, event_cb=None, uia_available=True, **kw):
        self.windows = list(windows or [])
        self.clock = FakeClock()
        self.uia = FakeUia(trees or {}, available=uia_available)
        self.activator = activator or FakeActivator()
        self.events = []
        cb = event_cb

        def _cb(ev):
            self.events.append(ev)
            if cb:
                cb(ev)

        self.n = Notifier(
            _cb, window_provider=lambda: list(self.windows), uia=self.uia,
            activator=self.activator, clock_ms=self.clock, dry_run=dry_run,
            rules=rules, **kw,
        )
        return self.n

    def tearDown(self):
        try:
            self.n.close()
        except Exception:
            pass

    def types(self):
        return [e["type"] for e in self.events]


class SteamTests(BaseCase):
    def test_popup_creation_fields(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "今晚来不来一起打？")})
        snap = self.n.tick()
        p = snap["popup"]
        self.assertIsNotNone(p)
        self.assertEqual(p["id"], "p1")
        self.assertEqual(p["kind"], "notify")
        self.assertEqual(p["source"], "STEAM")
        self.assertEqual(p["tag"], "STEAM")
        self.assertEqual(p["title"], "")
        self.assertEqual(p["text"], "张三：今晚来不来一起打？")
        self.assertEqual(p["created_ms"], T0)
        self.assertEqual(p["expires_ms"], T0 + 20000)
        self.assertEqual(p["bar_pct"], 100)
        self.assertEqual(self.types().count("popup_new"), 1)
        # 再 tick 一次：同一窗口同一指纹不重复弹
        snap2 = self.n.tick()
        self.assertEqual(snap2["popup"]["id"], "p1")
        self.assertEqual(self.types().count("popup_new"), 1)
        self.assertEqual(self.n.state_popup()["id"], "p1")
        self.assertEqual(self.n.popup_for_state()["id"], "p1")

    def test_expiry_after_20s_and_no_repopup(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        self.clock.advance(5000)
        self.assertEqual(self.n.state_popup()["bar_pct"], 75)
        self.clock.advance(15000)  # 20.000s 整
        snap = self.n.tick()       # +20000 → 过期
        self.assertIsNone(snap["popup"])
        expired = [e for e in self.events if e["type"] == "popup_expired"]
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["popup"]["id"], "p1")
        self.assertEqual(expired[0]["popup"]["bar_pct"], 0)
        self.assertEqual(expired[0]["popup"]["text"], "张三：在吗")
        # 窗口还在（Steam toast 还挂着）：不再重复弹
        self.clock.advance(1000)
        snap2 = self.n.tick()
        self.assertIsNone(snap2["popup"])
        self.assertEqual(len([e for e in self.events if e["type"] == "popup_expired"]), 1)
        self.assertEqual(self.types().count("popup_new"), 1)

    def test_bar_pct_50(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        self.clock.advance(10000)
        self.assertEqual(self.n.state_popup()["bar_pct"], 50)

    def test_popup_click_activates_and_no_list(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        res = self.n.handle_cmd({"type": "popup_click", "id": "p1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertIn(100, self.activator.calls)
        self.assertIsNone(self.n.state_popup())
        self.assertIn("popup_clicked", self.types())
        # 20 秒后不会再发 expired
        self.clock.advance(25000)
        self.n.tick()
        self.assertEqual([e for e in self.events if e["type"] == "popup_expired"], [])
        # 重复点击未知 id
        res2 = self.n.handle_cmd({"type": "popup_click", "id": "p1"})
        self.assertFalse(res2["ok"])
        self.assertTrue(res2["handled"])

    def test_pc_handled_foreground_removes_popup(self):
        w = steam_win(fg=False)
        self.make([w], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        # 模拟用户在电脑上点了通知窗 → 窗口变前台
        self.windows = [steam_win(fg=True)]
        snap = self.n.tick()
        self.assertIsNone(snap["popup"])
        resolved = [e for e in self.events if e["type"] == "popup_resolved"]
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["reason"], "handled")
        self.clock.advance(25000)
        self.n.tick()
        self.assertEqual([e for e in self.events if e["type"] == "popup_expired"], [])

    def test_foreground_at_first_sighting_not_auto_resolved(self):
        # 通知窗一出现就是前台时，不能立刻误判成“用户处理了”
        self.make([steam_win(fg=True)], trees={100: steam_nodes("张三", "在吗")})
        snap = self.n.tick()
        self.assertIsNotNone(snap["popup"])
        snap2 = self.n.tick()
        self.assertIsNotNone(snap2["popup"])

    def test_window_autohide_keeps_popup_then_expires(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        self.windows = []  # Steam toast 自己隐藏了（非用户处理）
        snap = self.n.tick()
        self.assertIsNotNone(snap["popup"])
        self.assertEqual(self.n._popups[0].hwnd, 0)
        self.clock.advance(20001)
        self.n.tick()
        self.assertIsNone(self.n.state_popup())
        self.assertEqual(len([e for e in self.events if e["type"] == "popup_expired"]), 1)

    def test_toast_hidden_then_reappears_no_duplicate(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        self.windows = []
        snap = self.n.tick()
        self.assertEqual(snap["popup"]["id"], "p1")
        self.assertEqual(self.n._popups[0].hwnd, 0)
        # 同一个 hwnd 又可见（闪烁/重绘），指纹相同 → 不重复弹
        self.windows = [steam_win()]
        snap2 = self.n.tick()
        self.assertEqual(snap2["popup"]["id"], "p1")
        self.assertIsNone(self.n.state_call())
        self.assertEqual(self.types().count("popup_new"), 1)
        self.assertEqual(self.n._popups[0].hwnd, 100)
        # 之后窗口消失且弹窗过期 → 只进一次消息列表，跟踪被清理
        self.windows = []
        self.clock.advance(20001)
        self.n.tick()
        self.assertIsNone(self.n.state_popup())
        self.assertEqual(len([e for e in self.events if e["type"] == "popup_expired"]), 1)
        self.assertEqual(self.n._steam_seen, {})

    def test_window_disappear_while_steam_foreground_resolves(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        # toast 消失，同时 Steam 主窗口在前台（比如点了 toast 打开了聊天）
        self.windows = [steam_main_win(fg=True)]
        snap = self.n.tick()
        self.assertIsNone(snap["popup"])
        self.assertIn("popup_resolved", self.types())

    def test_disappear_resolves_rule_override(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")},
                  rules={"steam": {"disappear_resolves": True}})
        self.n.tick()
        self.windows = []
        snap = self.n.tick()
        self.assertIsNone(snap["popup"])
        self.assertEqual([e for e in self.events if e["type"] == "popup_resolved"][0]["reason"], "handled")

    def test_msg_click_after_expiry_activates_steam_main(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        self.windows = [steam_main_win(hwnd=101)]
        self.clock.advance(20001)
        self.n.tick()
        self.assertIsNone(self.n.state_popup())
        res = self.n.handle_cmd({"type": "msg_click", "id": "p1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertIn(101, self.activator.calls)
        # 已处理过的 origin 移除，再点返回 handled False（无 source）
        res2 = self.n.handle_cmd({"type": "msg_click", "id": "p1"})
        self.assertFalse(res2["handled"])

    def test_msg_click_with_daemon_own_id_and_source(self):
        self.make([], trees={})
        res = self.n.handle_cmd({"type": "msg_click", "id": "m9", "source": "STEAM", "hwnd": 555})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertIn(555, self.activator.calls)

    def test_two_windows_fifo_queue(self):
        self.make([steam_win(hwnd=100)],
                  trees={100: steam_nodes("张三", "第一条"), 110: steam_nodes("李四", "第二条")})
        snap = self.n.tick()
        self.assertEqual(snap["popup"]["text"], "张三：第一条")
        self.assertEqual(snap["popup"]["id"], "p1")
        self.clock.advance(5000)
        self.windows = [steam_win(hwnd=100), steam_win(hwnd=110, rect=(100, 300, 460, 420))]
        self.n.tick()  # p2 在 +5000 入队，过期时间 T0+25000
        self.assertEqual(self.n.state_popup()["id"], "p1")
        self.assertEqual(len(self.n._popups), 2)
        self.clock.advance(15001)  # +20001：p1 过期，p2 还剩 ~5s
        snap2 = self.n.tick()
        self.assertEqual(snap2["popup"]["id"], "p2")
        self.assertEqual(snap2["popup"]["text"], "李四：第二条")
        self.assertEqual(snap2["popup"]["bar_pct"], 25)

    def test_old_style_notify_class_and_title_pattern(self):
        w = steam_win(hwnd=150, exe="steam.exe", cls="SteamNotifyWindow", title="王五：上线了")
        nodes = {}
        self.make([w], trees=nodes)
        snap = self.n.tick()
        self.assertEqual(snap["popup"]["text"], "王五：上线了")

    def test_main_window_not_candidate(self):
        main = WinInfo(hwnd=160, exe="steam.exe", cls="Chrome_WidgetWin_1", title="Steam",
                       rect=(0, 0, 1600, 900))
        self.make([main], trees={160: steam_nodes("张三", "在吗")})
        self.assertIsNone(self.n.tick()["popup"])

    def test_no_uia_graceful(self):
        w = steam_win()
        self.make([w], uia_available=False)
        snap = self.n.tick()
        self.assertIsNone(snap["popup"])

    def test_parse_steam_two_line_and_noise(self):
        rules = nt.DEFAULT_RULES
        nodes = steam_nodes("李雷", "在吗")
        self.assertEqual(parse_steam_info("Steam", nodes, rules), ("李雷", "在吗"))
        # 单行冒号格式
        self.assertEqual(parse_steam_info("", [{"name": "韩梅梅：晚上好", "ct": "Text"}], rules),
                         ("韩梅梅", "晚上好"))
        # 全是噪声 → None
        self.assertIsNone(parse_steam_info("Steam", [{"name": "Steam", "ct": "Text"},
                                                    {"name": "关闭", "ct": "Button"}], rules))


class CallTests(BaseCase):
    def test_wechat_voice_call_detection(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()})
        snap = self.n.tick()
        call = snap["call"]
        self.assertIsNotNone(call)
        self.assertEqual(call["id"], "c1")
        self.assertEqual(call["source"], "WECHAT")
        self.assertEqual(call["kind"], "voice")
        self.assertEqual(call["tag"], "WECHAT · 语音通话")
        self.assertEqual(call["name"], "李四")
        self.assertEqual(call["sub"], "邀请你语音通话…")
        self.assertEqual(call["state"], "ringing")
        self.assertEqual(self.types().count("call_changed"), 1)
        # 持续存在：同一 id 不重复发事件
        snap2 = self.n.tick()
        self.assertEqual(snap2["call"]["id"], "c1")
        self.assertEqual(self.types().count("call_changed"), 1)
        self.assertEqual(self.n.call_for_state()["id"], "c1")
        # 窗口消失 → 清空
        self.windows = []
        snap3 = self.n.tick()
        self.assertIsNone(snap3["call"])
        self.assertEqual(self.n.state_call(), None)
        ch = [e for e in self.events if e["type"] == "call_changed"]
        self.assertEqual(len(ch), 2)
        self.assertIsNone(ch[1]["call"])
        self.assertEqual(ch[1]["old"]["id"], "c1")

    def test_qq_video_call_title_only(self):
        self.make([qq_video_win()], trees={})
        call = self.n.tick()["call"]
        self.assertIsNotNone(call)
        self.assertEqual(call["source"], "QQ")
        self.assertEqual(call["kind"], "video")
        self.assertEqual(call["tag"], "QQ · 视频通话")
        self.assertEqual(call["name"], "王五")
        self.assertEqual(call["sub"], "邀请你视频通话…")
        self.assertEqual(call["state"], "ringing")

    def test_wechat_video_call_uia_name(self):
        w = wechat_call_win(title="视频通话")
        nodes = [
            {"name": "赵六 邀请你视频通话", "ct": "Text", "offscreen": False},
            {"name": "接听", "ct": "Button", "invokable": True, "enabled": True},
            {"name": "挂断", "ct": "Button", "invokable": True, "enabled": True},
        ]
        self.make([w], trees={200: nodes})
        call = self.n.tick()["call"]
        self.assertEqual(call["kind"], "video")
        self.assertEqual(call["name"], "赵六")
        self.assertEqual(call["sub"], "邀请你视频通话…")

    def test_active_state_with_hangup_only(self):
        w = qq_video_win(title="视频通话")
        nodes = [
            {"name": "王五", "ct": "Text", "offscreen": False},
            {"name": "通话中 00:12", "ct": "Text", "offscreen": False},
            {"name": "挂断", "ct": "Button", "invokable": True, "enabled": True},
        ]
        self.make([w], trees={300: nodes})
        call = self.n.tick()["call"]
        self.assertEqual(call["state"], "active")
        self.assertEqual(call["sub"], "正在视频通话…")

    def test_normal_chat_window_not_call(self):
        # 微信主窗口（标题“微信”，大尺寸）
        main = WinInfo(hwnd=210, exe="Weixin.exe", cls="Qt51514QWindowIcon", title="微信",
                       rect=(368, 264, 1340, 811))
        # 普通聊天窗口（标题是联系人名，无通话特征）
        chat = WinInfo(hwnd=211, exe="Weixin.exe", cls="Qt51514QWindowIcon", title="张三",
                       rect=(400, 200, 900, 700))
        chat_nodes = [
            {"name": "张三", "ct": "Text", "offscreen": False},
            {"name": "今晚吃什么", "ct": "Text", "offscreen": False},
            {"name": "发送", "ct": "Button", "invokable": True, "enabled": True},
        ]
        self.make([main, chat], trees={210: wechat_call_nodes(), 211: chat_nodes})
        snap = self.n.tick()
        self.assertIsNone(snap["call"])
        # 主窗口不应触发 UIA 探测
        self.assertNotIn(210, [c[0] for c in self.uia.tree_calls])

    def test_chat_message_with_keyword_but_no_call_button(self):
        chat = WinInfo(hwnd=212, exe="Weixin.exe", cls="Qt51514QWindowIcon", title="张三",
                       rect=(400, 200, 900, 700))
        nodes = [
            {"name": "张三", "ct": "Text", "offscreen": False},
            {"name": "刚才语音通话怎么断了", "ct": "Text", "offscreen": False},
            {"name": "发送", "ct": "Button", "invokable": True, "enabled": True},
        ]
        self.make([chat], trees={212: nodes})
        self.assertIsNone(self.n.tick()["call"])

    def test_call_click_activates(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()})
        self.n.tick()
        res = self.n.handle_cmd({"type": "call_click", "id": "c1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertEqual(self.activator.calls[-1], 200)
        bad = self.n.handle_cmd({"type": "call_click", "id": "c999"})
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["handled"])

    def test_call_answer_and_hangup_dry_run(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()}, dry_run=True)
        self.n.tick()
        res = self.n.handle_cmd({"type": "call_answer", "id": "c1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertFalse(res["invoked"])
        self.assertEqual(res["found"], "接听")
        self.assertEqual(self.uia.invoke_calls[-1], (200, nt.DEFAULT_RULES["call"]["button_answer"], True))
        res2 = self.n.handle_cmd({"type": "call_hangup", "id": "c1"})
        self.assertEqual(res2["found"], "挂断")
        self.assertEqual(self.uia.invoke_calls[-1][2], True)
        # 干跑不会真的调用 Invoke（FakeUia 返回 invoked=False）
        self.assertTrue(all(c[2] is True for c in self.uia.invoke_calls))

    def test_call_answer_real_invoke(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()}, dry_run=False)
        self.n.tick()
        res = self.n.handle_cmd({"type": "call_answer", "id": "c1"})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertEqual(res["found"], "接听")
        self.assertEqual(self.uia.invoke_calls[-1][2], False)
        res2 = self.n.handle_cmd({"type": "call_hangup", "id": "c1"})
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["found"], "挂断")

    def test_call_answer_no_call(self):
        self.make([], trees={})
        res = self.n.handle_cmd({"type": "call_answer", "id": "c1"})
        self.assertFalse(res["ok"])
        self.assertTrue(res["handled"])

    def test_call_answer_uia_unavailable(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()}, dry_run=True)
        self.n.tick()
        self.uia.available = False
        res = self.n.handle_cmd({"type": "call_answer", "id": "c1"})
        self.assertFalse(res["ok"])
        self.assertIn("UI Automation", res["msg"])

    def test_call_priority_wechat_over_qq(self):
        self.make([qq_video_win(), wechat_call_win()], trees={200: wechat_call_nodes()})
        call = self.n.tick()["call"]
        self.assertEqual(call["source"], "WECHAT")

    def test_call_miss_ticks_debounce(self):
        self.make([wechat_call_win()], trees={200: wechat_call_nodes()},
                  rules={"call": {"miss_ticks": 2}})
        self.n.tick()
        self.windows = []
        self.assertIsNotNone(self.n.tick()["call"])   # 第 1 次缺失仍保留
        self.assertIsNone(self.n.tick()["call"])      # 第 2 次缺失才清空

    def test_parse_call_info_silent_without_evidence(self):
        w = WinInfo(hwnd=220, exe="Weixin.exe", cls="Qt51514QWindowIcon", title="张三",
                    rect=(400, 200, 900, 700))
        self.assertIsNone(parse_call_info("WECHAT", w, [], nt.DEFAULT_RULES))


class DshTests(BaseCase):
    def test_ingest_waiting_and_completed_update_same_session(self):
        self.make([], trees={})
        p = self.n.ingest_dsh({"type": "dsh", "event": "waiting", "sessionId": "s1",
                               "sessionTitle": "修复通知模块"})
        self.assertIsNotNone(p)
        self.assertEqual(p["source"], "DSH")
        self.assertEqual(p["tag"], "DSH")
        self.assertEqual(p["kind"], "notify")
        self.assertEqual(p["text"], "DSH 正在等待你的回应/确认")
        self.assertEqual(p["expires_ms"], T0 + 20000)
        self.assertEqual(self.n.state_popup()["id"], p["id"])
        self.assertEqual(self.types().count("popup_new"), 1)
        # completed 同会话：原地更新，不新增队列
        p2 = self.n.ingest_dsh({"event": "completed", "sessionId": "s1"})
        self.assertEqual(p2["id"], p["id"])
        self.assertEqual(p2["text"], "对话请求已完成 · 点击查看")
        self.assertEqual(len(self.n._popups), 1)
        self.assertIn("popup_updated", self.types())
        # 自定义 text 优先
        p3 = self.n.ingest_dsh({"event": "waiting", "sessionId": "s1", "text": "自定义等待文案"})
        self.assertEqual(p3["text"], "自定义等待文案")

    def test_dsh_resolve(self):
        self.make([], trees={})
        # 空 session 不处理
        self.assertFalse(self.n.resolve_dsh(""))
        p = self.n.ingest_dsh({"event": "waiting", "sessionId": "s1"})
        self.assertIsNotNone(p)
        self.assertIsNotNone(self.n.state_popup())
        self.assertFalse(self.n.resolve_dsh("s_other"))
        self.assertIsNotNone(self.n.state_popup())
        res = self.n.ingest_dsh({"type": "dsh_resolve", "sessionId": "s1"})
        self.assertIsNone(res)
        self.assertIsNone(self.n.state_popup())
        resolved = [e for e in self.events if e["type"] == "popup_resolved"]
        self.assertEqual(resolved[-1]["reason"], "dsh_resolved")
        self.assertIn({"type": "dsh_resolved", "sessionId": "s1"}, self.events)
        # 直接调用 resolve_dsh 也可
        p2 = self.n.ingest_dsh({"event": "waiting", "sessionId": "s9"})
        self.assertTrue(self.n.resolve_dsh("s9"))
        self.assertIsNone(self.n.state_popup())
        self.assertIsNotNone(p2)

    def test_dsh_expiry_then_msg_click(self):
        self.make([], trees={})
        p = self.n.ingest_dsh({"event": "waiting", "sessionId": "s2"})
        self.clock.advance(20001)
        self.n.tick()
        self.assertIsNone(self.n.state_popup())
        expired = [e for e in self.events if e["type"] == "popup_expired"]
        self.assertEqual(expired[0]["popup"]["id"], p["id"])
        res = self.n.handle_cmd({"type": "msg_click", "id": p["id"]})
        self.assertTrue(res["ok"])
        self.assertTrue(res["handled"])
        self.assertEqual(res["forwarded"], "dsh")
        clicks = [e for e in self.events if e["type"] == "dsh_click"]
        self.assertEqual(clicks[-1]["sessionId"], "s2")
        self.assertEqual(clicks[-1]["id"], p["id"])

    def test_popup_click_dsh_forwards(self):
        self.make([], trees={})
        p = self.n.ingest_dsh({"event": "completed", "sessionId": "s3"})
        res = self.n.handle_cmd({"type": "popup_click", "id": p["id"]})
        self.assertTrue(res["ok"])
        self.assertEqual(res["forwarded"], "dsh")
        self.assertIsNone(self.n.state_popup())
        self.assertEqual([e for e in self.events if e["type"] == "dsh_click"][-1]["sessionId"], "s3")


class MiscTests(BaseCase):
    def test_unknown_cmd_not_handled(self):
        self.make([], trees={})
        res = self.n.handle_cmd({"type": "media_next"})
        self.assertFalse(res["ok"])
        self.assertFalse(res["handled"])
        res2 = self.n.handle_cmd("launch_app")
        self.assertFalse(res2["handled"])

    def test_msg_click_unknown_no_source(self):
        self.make([], trees={})
        res = self.n.handle_cmd({"type": "msg_click", "id": "m1"})
        self.assertFalse(res["handled"])

    def test_state_popup_shapecopy(self):
        self.make([steam_win()], trees={100: steam_nodes("张三", "在吗")})
        self.n.tick()
        p = self.n.state_popup()
        p["text"] = "hacked"
        self.assertEqual(self.n.state_popup()["text"], "张三：在吗")

    def test_start_thread_and_close(self):
        self.make([], trees={})
        n = Notifier(
            window_provider=lambda: [steam_win()], uia=FakeUia({100: steam_nodes("张三", "线程测试")}),
            activator=FakeActivator(), clock_ms=lambda: T0, dry_run=True, poll_interval=0.05,
        )
        self.n = n
        n.start()
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if n.state_popup() is not None:
                break
            time.sleep(0.02)
        self.assertIsNotNone(n.state_popup())
        self.assertEqual(n.state_popup()["text"], "张三：线程测试")
        n.close()
        n.close()  # 幂等

    def test_empty_state(self):
        self.make([], trees={})
        snap = self.n.tick()
        self.assertEqual(snap, {"popup": None, "call": None})
        self.assertIsNone(self.n.state_popup())
        self.assertIsNone(self.n.state_call())

    def test_rules_json_file_valid_and_merge(self):
        path = nt.DEFAULT_RULES_PATH
        self.assertTrue(os.path.exists(path), path)
        import json
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        self.assertIn("steam", data)
        self.assertIn("call", data)
        merged = nt.load_rules()
        self.assertIn("WECHAT", merged["call"]["sources"])
        self.assertIn("QQ", merged["call"]["sources"])
        # 覆盖局部字段仍保留其它默认字段
        m2 = nt.load_rules(overrides={"steam": {"max_width": 500}})
        self.assertEqual(m2["steam"]["max_width"], 500)
        self.assertEqual(m2["steam"]["min_width"], nt.DEFAULT_RULES["steam"]["min_width"])


def main():
    import sys
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
