# -*- coding: utf-8 -*-
"""Self-test for the terminal-deck PC daemon.

Runs daemon.py in a subprocess on a random free port with --dry-run, a temporary
config file and a temporary inbox directory.  No real volume / brightness / power /
launch / like operation is performed.

Usage:
  python selftest.py            # exits 0 when all checks pass
  python selftest.py --keep     # keep the temp directory for inspection
"""
import base64
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

RESULTS = []
CREATE_NEW_PROCESS_GROUP = 0x00000200

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("PASS  " if cond else "FAIL  ") + name + (("  -- " + str(detail)) if detail and not cond else ""), flush=True)
    return bool(cond)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def req(port, method, path, obj=None, raw=None, headers=None, timeout=10):
    url = "http://127.0.0.1:%d%s" % (port, path)
    data = raw
    hdrs = dict(headers or {})
    if obj is not None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            body = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(body.decode("utf-8")) if body else None), ctype
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            j = json.loads(body.decode("utf-8"))
        except Exception:
            j = None
        return e.code, j, e.headers.get("Content-Type", "")


def wait_for(port, path, pred, timeout=10.0, interval=0.15):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            st, obj, _ = req(port, "GET", path, timeout=5)
            last = obj
            if st == 200 and pred(obj):
                return obj
        except Exception:
            pass
        time.sleep(interval)
    return last


def main():
    keep = "--keep" in sys.argv
    tmp = tempfile.mkdtemp(prefix="td_selftest_")
    cfg_path = os.path.join(tmp, "config.json")
    inbox = os.path.join(tmp, "inbox")
    err_path = os.path.join(tmp, "daemon_stderr.log")
    os.makedirs(inbox, exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"rev": 0, "pages": [[]]}, f)

    port = free_port()
    env = dict(os.environ)
    env["TERMINAL_DECK_POPUP_TTL_MS"] = "1200"
    env.pop("SMTC_WORKER_DEBUG", None)
    errf = open(err_path, "wb")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "daemon.py"), "--port", str(port),
         "--config", cfg_path, "--inbox-dir", inbox, "--dry-run"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=errf,
        creationflags=CREATE_NEW_PROCESS_GROUP)
    print("== daemon pid=%s port=%d tmp=%s" % (proc.pid, port, tmp), flush=True)
    try:
        # ---------------------------------------------------------- startup
        health = None
        t0 = time.time()
        while time.time() - t0 < 30:
            try:
                st, obj, _ = req(port, "GET", "/health", timeout=2)
                if st == 200 and obj and obj.get("ok"):
                    health = obj
                    break
            except Exception:
                pass
            if proc.poll() is not None:
                break
            time.sleep(0.2)
        check("daemon starts and /health answers", health is not None, "startup timeout")
        if health is None:
            raise SystemExit(1)

        # ---------------------------------------------------------- /state schema
        st, state, ctype = req(port, "GET", "/state")
        check("/state HTTP 200", st == 200)
        check("/state Content-Type json utf-8", "application/json" in (ctype or ""))
        for k in ("ts", "clock", "weather", "system", "fps", "media", "msg", "popup", "call",
                  "ctrl", "apps_rev", "alarms", "countdown", "timer_popup"):
            check("state has key '%s'" % k, k in state)
        clock = state.get("clock") or {}
        check("clock.time format HH:MM", bool(re.match(r"^\d{2}:\d{2}$", str(clock.get("time", "")))))
        check("clock.date format YYYY-MM-DD", bool(re.match(r"^\d{4}-\d{2}-\d{2}$", str(clock.get("date", "")))))
        check("clock.weekday is 3-letter uppercase", str(clock.get("weekday", "")) in
              ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"])

        sysd = state.get("system") or {}
        check("system.net_up/down ints >= 0", isinstance(sysd.get("net_up"), int) and isinstance(sysd.get("net_down"), int)
              and sysd.get("net_up", -1) >= 0 and sysd.get("net_down", -1) >= 0)
        cpu = sysd.get("cpu") or {}
        check("system.cpu pct 0-100 & freq>0", isinstance(cpu.get("pct"), int) and 0 <= cpu.get("pct", -1) <= 100
              and isinstance(cpu.get("temp"), int) and float(cpu.get("freq_ghz", 0)) > 0, cpu)
        gpu = sysd.get("gpu") or {}
        check("system.gpu fields (nvidia-smi)", all(k in gpu for k in ("pct", "temp", "vram_used_gb", "vram_total_gb"))
              and float(gpu.get("vram_total_gb", 0)) > 0, gpu)
        ram = sysd.get("ram") or {}
        check("system.ram pct/total sane", 0 <= ram.get("pct", -1) <= 100 and float(ram.get("total_gb", 0)) > 0, ram)
        fps = state.get("fps") or {}
        check("fps fields present", all(k in fps for k in ("value", "low1", "avg", "app", "gpu_pct")), fps)
        ctrl = state.get("ctrl") or {}
        check("ctrl volume/muted/brightness sane", 0 <= ctrl.get("volume", -1) <= 100 and isinstance(ctrl.get("muted"), bool)
              and 0 <= ctrl.get("brightness", -1) <= 100, ctrl)
        check("apps_rev == 0 initially", state.get("apps_rev") == 0, state.get("apps_rev"))
        msg = state.get("msg") or {}
        check("msg has unread int + items list", isinstance(msg.get("unread"), int) and isinstance(msg.get("items"), list))
        check("popup/call null initially", state.get("popup") is None and state.get("call") is None,
              (state.get("popup"), state.get("call")))

        # weather (initial locate+fetch can take a few seconds)
        w = wait_for(port, "/state", lambda s: (s.get("weather") or {}).get("text"), timeout=25)
        w = (w or {}).get("weather") or {}
        check("weather fetched (temp int / text / city)", isinstance(w.get("temp"), int) and bool(w.get("text"))
              and bool(w.get("city")), w)

        # ---------------------------------------------------------- /apps defaults
        st, apps, _ = req(port, "GET", "/apps")
        check("/apps HTTP 200 & rev 0", st == 200 and apps.get("rev") == 0, apps)
        pages = apps.get("pages") or []
        check("/apps 1 page x 8 null slots", len(pages) == 1 and len(pages[0]) == 8 and all(x is None for x in pages[0]))

        # config hot-reload (simulates configapp saving)
        icon_path = os.path.join(tmp, "icon_test.png")
        with open(icon_path, "wb") as f:
            f.write(TINY_PNG)
        page = [None] * 8
        page[2] = {"name": "Notepad", "path": r"C:\Windows\System32\notepad.exe", "icon": icon_path}
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"rev": 1, "pages": [page]}, f, ensure_ascii=False)
        st, apps2, _ = req(port, "GET", "/apps")
        check("/apps detects config change rev=1", apps2.get("rev") == 1)
        s2 = apps2["pages"][0]
        check("/apps slot2 name & base64 PNG icon", s2[1] is None and s2[2] and s2[2].get("name") == "Notepad"
              and base64.b64decode(s2[2].get("icon") or "") == TINY_PNG and s2[3] is None)
        st, state2, _ = req(port, "GET", "/state")
        check("/state apps_rev updates to 1", state2.get("apps_rev") == 1, state2.get("apps_rev"))

        # ---------------------------------------------------------- /cmd
        st, r, _ = req(port, "POST", "/cmd", {"type": "launch_app", "page": 0, "slot": 2})
        check("cmd launch_app dry_run ok", st == 200 and r.get("ok") is True, r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "launch_app", "page": 0, "slot": 0})
        check("cmd launch_app empty slot -> ok:false", st == 200 and r.get("ok") is False and r.get("msg"), r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "launch_app", "page": 5, "slot": 0})
        check("cmd launch_app bad page -> ok:false", st == 200 and r.get("ok") is False, r)
        for cmd in ({"type": "set_volume", "value": 50}, {"type": "set_brightness", "value": 80},
                    {"type": "mute_toggle"}, {"type": "lock"}, {"type": "screen_off"},
                    {"type": "restart"}, {"type": "shutdown"}):
            st, r, _ = req(port, "POST", "/cmd", cmd)
            check("cmd %s dry_run ok" % cmd["type"], st == 200 and r.get("ok") is True, r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "msg_read_all"})
        check("cmd msg_read_all ok", st == 200 and r.get("ok") is True, r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "no_such_cmd"})
        check("cmd unknown -> ok:false with msg", st == 200 and r.get("ok") is False and r.get("msg"), r)
        st, r, _ = req(port, "POST", "/cmd", raw=b"{bad json", headers={"Content-Type": "application/json"})
        check("POST /cmd bad JSON -> 400 ok:false", st == 400 and r is not None and r.get("ok") is False, r)

        # ---------------------------------------------------------- timers / lyrics / spectrum
        st, r, _ = req(port, "POST", "/cmd", {"type": "alarm_add", "hour": 7, "minute": 30, "repeat": "daily"})
        check("cmd alarm_add ok", st == 200 and r.get("ok") is True and bool(r.get("id")), r)
        aid = str(r.get("id") or "")
        st, s, _ = req(port, "GET", "/state")
        al = s.get("alarms") or []
        check("alarm appears in /state", len(al) == 1 and al[0].get("hour") == 7 and al[0].get("minute") == 30, al)
        st, r, _ = req(port, "POST", "/cmd", {"type": "alarm_toggle", "id": aid, "enabled": False})
        check("cmd alarm_toggle ok", st == 200 and r.get("ok") is True and r.get("enabled") is False, r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "alarm_delete", "id": aid})
        check("cmd alarm_delete ok", st == 200 and r.get("ok") is True, r)
        st, r, _ = req(port, "POST", "/cmd", {"type": "countdown_set", "seconds": 1, "start": True})
        check("cmd countdown_set+start ok", st == 200 and r.get("ok") is True, r)
        s = wait_for(port, "/state", lambda x: x.get("timer_popup") is not None, timeout=5)
        tp = (s or {}).get("timer_popup") or {}
        check("countdown fires timer_popup", tp.get("kind") == "countdown" and bool(tp.get("id")), tp)
        st, r, _ = req(port, "POST", "/cmd", {"type": "timer_dismiss", "id": tp.get("id")})
        check("cmd timer_dismiss ok", st == 200 and r.get("ok") is True, r)
        s = wait_for(port, "/state", lambda x: x.get("timer_popup") is None, timeout=3)
        check("timer_popup clears after dismiss", s is not None and s.get("timer_popup") is None)
        st, r, _ = req(port, "GET", "/spectrum")
        check("/spectrum returns 16 bands", st == 200 and isinstance(r.get("bands"), list) and len(r.get("bands") or []) == 16, r)
        st, r, _ = req(port, "GET", "/lyrics")
        check("/lyrics ok with lines list", st == 200 and r.get("ok") is True and isinstance(r.get("lines"), list), r)

        # power command construction (no execution!)
        import actions as actions_mod
        check("power_args restart == shutdown /r /t 0",
              actions_mod.Actions.power_args("restart") == ["shutdown", "/r", "/t", "0"])
        check("power_args shutdown == shutdown /s /t 0",
              actions_mod.Actions.power_args("shutdown") == ["shutdown", "/s", "/t", "0"])

        # ---------------------------------------------------------- media unit checks
        import media as media_mod
        lines = media_mod.parse_lrc("[ar:test]\n[00:12.50]hello\n[00:20.00][00:40.00]world\n[00:30.00]\n")
        check("parse_lrc timestamps/text", lines == [(12.5, "hello"), (20.0, "world"), (40.0, "world")], lines)
        rows = media_mod.parse_lyric_rows("[00:01.00]a\n[00:02.00]b\n", "[00:01.00]A\n[00:03.00]C\n")
        check("parse_lyric_rows merges translation", len(rows) == 2 and rows[0].get("tr") == "A"
              and rows[1].get("text") == "b" and rows[1].get("tr") == "", rows)
        import phone_shots as ps_mod
        stat_rows = ps_mod.parse_stat_lines("Screenshot_a.png|1234|1700000000\nbad-line\n")
        check("phone_shots parse_stat_lines", len(stat_rows) == 1 and stat_rows[0]["name"] == "Screenshot_a.png"
              and stat_rows[0]["size"] == 1234 and stat_rows[0]["mtime"] == 1700000000.0, stat_rows)
        check("phone_shots image filter", ps_mod._is_image("Screenshot_1.png") and ps_mod._is_image("a.JPG")
              and not ps_mod._is_image(".nomedia") and not ps_mod._is_image("note.txt"))
        sm = media_mod.MediaService()
        old_cmd_file = media_mod.CMD_FILE
        media_mod.CMD_FILE = os.path.join(tmp, "smtc_cmd.txt")
        try:
            r1 = sm.cmd_toggle()
            c1 = open(media_mod.CMD_FILE, encoding="utf-8").read() if os.path.exists(media_mod.CMD_FILE) else ""
            r2 = sm.cmd_next()
            c2 = open(media_mod.CMD_FILE, encoding="utf-8").read() if os.path.exists(media_mod.CMD_FILE) else ""
            r3 = sm.cmd_prev()
            c3 = open(media_mod.CMD_FILE, encoding="utf-8").read() if os.path.exists(media_mod.CMD_FILE) else ""
            check("media cmd files: toggle/next/prev", r1.get("ok") and c1 == "toggle" and r2.get("ok") and c2 == "next"
                  and r3.get("ok") and c3 == "prev", (c1, c2, c3))
        finally:
            media_mod.CMD_FILE = old_cmd_file
        check("media.get_media() returns None without session", sm._smtc is None and sm.get_media() is None or sm._smtc is not None)
        sm2 = media_mod.MediaService()
        sm2._smtc = {"title": "夜に駆ける", "artist": "YOASOBI", "playing": True, "pos": 10.0,
                     "dur": 261.0, "source": "cloudmusic.exe", "app": "cloudmusic.exe"}
        sm2._smtc_recv = time.monotonic()
        sm2._lyric_lines = [(0.0, "first line"), (12.0, "second line")]
        m2 = sm2.get_media() or {}
        check("media get_media() shape + current lyric + source mapping",
              m2.get("title") == "夜に駆ける" and m2.get("artist") == "YOASOBI" and m2.get("playing") is True
              and m2.get("dur") == 261 and m2.get("source") == "cloudmusic" and m2.get("lyric") == "first line"
              and "liked" in m2 and "liked_known" in m2, m2)
        sm2._smtc["pos"] = 13.0
        sm2._smtc_recv = time.monotonic()
        check("media current lyric advances with pos", (sm2.get_media() or {}).get("lyric") == "second line")

        # ---------------------------------------------------------- upload
        fake = b"\xff\xd8\xff\xe0" + b"selftest-jpeg-bytes" * 20
        st, r, _ = req(port, "POST", "/upload", raw=fake, headers={"Content-Type": "image/jpeg", "X-Filename": "x.jpg"})
        p1 = (r or {}).get("path", "")
        ok_upload = (st == 200 and r and r.get("ok") and os.path.isfile(p1)
                     and os.path.dirname(p1) == inbox
                     and re.match(r"^snap_\d{8}_\d{6}(_\d+)?\.jpg$", os.path.basename(p1)) is not None
                     and open(p1, "rb").read() == fake)
        check("/upload saves snap_*.jpg in inbox", bool(ok_upload), (st, r))
        st, r2, _ = req(port, "POST", "/upload", raw=fake, headers={"Content-Type": "image/jpeg"})
        p2 = (r2 or {}).get("path", "")
        check("/upload same-second collision gets new path", st == 200 and r2.get("ok") and p2 and p2 != p1 and os.path.isfile(p2), (p1, p2))
        st, r, _ = req(port, "POST", "/upload", raw=b"", headers={"Content-Type": "image/jpeg"})
        check("/upload empty body -> 400", st == 400 and r.get("ok") is False, r)

        # ---------------------------------------------------------- /event DSH popup -> expiry -> msg
        ev = {"type": "dsh", "event": "waiting", "sessionId": "selftest-s1", "sessionTitle": "selftest",
              "text": "DSH 正在等待你的回应/确认"}
        st, r, _ = req(port, "POST", "/event", ev)
        check("/event dsh waiting ok", st == 200 and r.get("ok") is True, r)
        s = wait_for(port, "/state", lambda x: x.get("popup") is not None, timeout=3)
        pop = (s or {}).get("popup") or {}
        check("dsh popup appears with contract fields", pop.get("source") == "DSH" and pop.get("tag") == "DSH"
              and pop.get("text") == ev["text"] and isinstance(pop.get("created_ms"), int)
              and pop.get("expires_ms", 0) > pop.get("created_ms", 0) and 0 <= pop.get("bar_pct", -1) <= 100, pop)
        pid = str(pop.get("id") or "")
        s = wait_for(port, "/state", lambda x: x.get("popup") is None and any(i.get("id") == pid for i in (x.get("msg") or {}).get("items", [])), timeout=5)
        items = {i.get("id"): i for i in ((s or {}).get("msg") or {}).get("items", [])}
        it = items.get(pid) or {}
        check("popup expiry adds unread msg item with same id", it.get("source") == "DSH" and it.get("read") is False
              and it.get("text") == ev["text"] and isinstance(it.get("ts"), int) and bool(re.match(r"^\d{2}:\d{2}$", str(it.get("time", "")))),
              it)
        check("msg unread >= 1 after expiry", ((s or {}).get("msg") or {}).get("unread", 0) >= 1)

        st, r, _ = req(port, "POST", "/cmd", {"type": "msg_read_all"})
        _st, s3, _o = req(port, "GET", "/state")
        m3 = s3.get("msg") or {}
        it3 = {i.get("id"): i for i in m3.get("items", [])}.get(pid) or {}
        check("msg_read_all clears unread but keeps item read=true", r.get("ok") is True and m3.get("unread") == 0
              and it3.get("read") is True, (m3.get("unread"), it3.get("read")))

        st, r, _ = req(port, "POST", "/event", {"type": "dsh_resolve", "sessionId": "selftest-s1"})
        _st, s4, _o = req(port, "GET", "/state")
        ids4 = [i.get("id") for i in (s4.get("msg") or {}).get("items", [])]
        check("/event dsh_resolve removes that session's msg item", r.get("ok") is True and pid not in ids4, (r, ids4))

        # popup click: no msg item afterwards
        ev2 = {"type": "dsh", "event": "completed", "sessionId": "selftest-s2", "text": "对话请求已完成 · 点击查看"}
        st, r, _ = req(port, "POST", "/event", ev2)
        s = wait_for(port, "/state", lambda x: x.get("popup") is not None, timeout=3)
        pop2 = (s or {}).get("popup") or {}
        pid2 = str(pop2.get("id") or "")
        st, r, _ = req(port, "POST", "/cmd", {"type": "popup_click", "id": pid2})
        check("cmd popup_click handled ok", st == 200 and r.get("ok") is True, r)
        _st, s5, _o = req(port, "GET", "/state")
        check("popup_click closes popup immediately", s5.get("popup") is None, s5.get("popup"))
        time.sleep(1.8)
        _st, s6, _o = req(port, "GET", "/state")
        ids6 = [i.get("id") for i in (s6.get("msg") or {}).get("items", [])]
        check("clicked popup does NOT enter msg list", pid2 not in ids6 and s6.get("popup") is None, ids6)

        st, r, _ = req(port, "POST", "/event", {"type": "dsh_photo", "path": os.path.join(inbox, "x.jpg")})
        check("/event dsh_photo receipt ok", st == 200 and r.get("ok") is True, r)

        # ---------------------------------------------------------- /state latency
        times = []
        for _ in range(10):
            t = time.time()
            req(port, "GET", "/state")
            times.append(time.time() - t)
        avg_ms = sum(times) / len(times) * 1000
        check("/state lightweight (avg %.1f ms, max %.1f ms)" % (avg_ms, max(times) * 1000),
              avg_ms < 100, times)

        # ---------------------------------------------------------- sample state
        st, sample, _ = req(port, "GET", "/state")
        print("\n---- /state sample (after config rev=1) ----")
        print(json.dumps(sample, ensure_ascii=False, indent=2))
        with open(os.path.join(tmp, "sample_state.json"), "w", encoding="utf-8") as f:
            json.dump(sample, f, ensure_ascii=False, indent=2)

    except SystemExit:
        pass
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("selftest completed without unexpected exception", False, repr(e))
    finally:
        # graceful stop so daemon can kill its PowerShell child workers
        try:
            if proc.poll() is None:
                try:
                    os.kill(proc.pid, signal.CTRL_BREAK_EVENT)
                except Exception:
                    proc.terminate()
                try:
                    proc.wait(timeout=6)
                except Exception:
                    proc.kill()
        except Exception:
            pass
        try:
            errf.close()
        except Exception:
            pass
        err_txt = ""
        try:
            with open(err_path, "rb") as f:
                err_txt = f.read().decode("utf-8", "replace")
        except Exception:
            pass
        failed = [x for x in RESULTS if not x[1]]
        print("\n== RESULT: %d passed, %d failed ==" % (len(RESULTS) - len(failed), len(failed)), flush=True)
        if failed:
            print("FAILED:", "; ".join(x[0] for x in failed))
        if err_txt.strip():
            print("---- daemon stderr (tail) ----")
            print("\n".join(err_txt.strip().splitlines()[-20:]))
        if keep:
            print("temp kept:", tmp)
        else:
            try:
                shutil.rmtree(tmp, ignore_errors=True)
            except Exception:
                pass
    return 0 if not [x for x in RESULTS if not x[1]] else 1


if __name__ == "__main__":
    sys.exit(main())
