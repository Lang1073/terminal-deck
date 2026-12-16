# -*- coding: utf-8 -*-
"""Quick-launch apps: reads pc/config.json (shared with configapp), serves /apps, launches or activates apps."""
import base64
import json
import logging
import os
import subprocess
import threading
import time

import winutil

log = logging.getLogger("apps")

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008


def _resolve_path(p):
    if not p:
        return ""
    p = os.path.expandvars(os.path.expanduser(str(p)))
    if not os.path.isabs(p):
        p = os.path.join(ROOT, p)
    return os.path.normpath(p)


class AppsService:
    def __init__(self, config_path=CONFIG_PATH):
        self.config_path = config_path
        self._lock = threading.Lock()
        self._cache = None  # (mtime, size, config_dict)
        self._icon_cache = {}  # path -> (mtime, size, b64)
        self._lnk_targets = {}  # lnk path -> target path
        self._dry_run = False

    def set_dry_run(self, v):
        self._dry_run = bool(v)

    def _load_config(self, force=False):
        try:
            st = os.stat(self.config_path)
        except OSError:
            return self._default_config(), 0
        sig = (st.st_mtime, st.st_size)
        with self._lock:
            if not force and self._cache and self._cache[0] == sig:
                return self._cache[1], self._cache[2]
        cfg = None
        try:
            with open(self.config_path, "r", encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except Exception as e:
            log.warning("config.json read failed: %s", e)
            with self._lock:
                if self._cache:
                    return self._cache[1], self._cache[2]
            cfg = self._default_config()
        if not isinstance(cfg, dict):
            cfg = self._default_config()
        rev = cfg.get("rev", 0)
        try:
            rev = int(rev)
        except Exception:
            rev = 0
        cfg["rev"] = rev
        if not isinstance(cfg.get("pages"), list) or not cfg.get("pages"):
            cfg["pages"] = [[]]
        with self._lock:
            self._cache = (sig, cfg, rev)
        return cfg, rev

    @staticmethod
    def _default_config():
        return {"rev": 0, "pages": [[]]}

    def get_rev(self):
        _cfg, rev = self._load_config()
        return rev

    def _icon_b64(self, rel):
        if not rel:
            return ""
        p = _resolve_path(rel)
        try:
            st = os.stat(p)
        except OSError:
            return ""
        key = p
        with self._lock:
            hit = self._icon_cache.get(key)
            if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
                return hit[2]
        try:
            with open(p, "rb") as f:
                data = f.read()
            b64 = base64.b64encode(data).decode("ascii")
        except Exception:
            return ""
        with self._lock:
            if len(self._icon_cache) > 512:
                self._icon_cache.clear()
            self._icon_cache[key] = (st.st_mtime, st.st_size, b64)
        return b64

    def get_apps(self):
        cfg, rev = self._load_config()
        pages_out = []
        for page in cfg.get("pages") or []:
            slots = list(page) if isinstance(page, list) else []
            if len(slots) < 8:
                slots += [None] * (8 - len(slots))
            out_slots = []
            for i in range(8):
                ent = slots[i]
                if not isinstance(ent, dict) or not ent.get("path"):
                    out_slots.append(None)
                    continue
                name = str(ent.get("name") or os.path.splitext(os.path.basename(str(ent.get("path"))))[0])
                icon = self._icon_b64(ent.get("icon"))
                out_slots.append({"name": name, "icon": icon})
            pages_out.append(out_slots)
        if not pages_out:
            pages_out = [[None] * 8]
        return {"rev": rev, "pages": pages_out}

    # ------------------------------------------------------------ launching
    def _resolve_lnk(self, lnk_path):
        with self._lock:
            if lnk_path in self._lnk_targets:
                return self._lnk_targets[lnk_path]
        target = ""
        try:
            ps = (
                "$s = New-Object -ComObject WScript.Shell; "
                "$c = $s.CreateShortcut('" + lnk_path.replace("'", "''") + "'); "
                "$c.TargetPath"
            )
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                               capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                target = (r.stdout or b"").decode("utf-8", "replace").strip()
        except Exception as e:
            log.warning("resolve lnk failed: %s", e)
        with self._lock:
            self._lnk_targets[lnk_path] = target
        return target

    def _launch_path(self, path):
        ext = os.path.splitext(path)[1].lower()
        exe_target = ""
        if ext == ".lnk":
            exe_target = self._resolve_lnk(path)
        elif ext == ".exe":
            exe_target = path
        elif ext in (".bat", ".cmd"):
            exe_target = ""
        exe_name = os.path.basename(exe_target) if exe_target else ""

        # Already running? Try to bring its window to front first.
        if exe_name:
            try:
                n = winutil.activate_windows_by_exe(exe_name)
                if n > 0:
                    return {"ok": True, "action": "activated", "exe": exe_name}
                n = winutil.activate_related_window(exe_name)
                if n > 0:
                    return {"ok": True, "action": "activated", "exe": exe_name}
                if winutil.process_running(exe_name):
                    return {"ok": True, "action": "running", "exe": exe_name,
                            "note": "process running but no visible window"}
            except Exception as e:
                log.debug("activate check failed: %s", e)

        if self._dry_run:
            log.info("[dry-run] launch %s", path)
            return {"ok": True, "action": "dry_run", "path": path}

        try:
            if ext == ".lnk":
                os.startfile(path)  # shell execute shortcut
            elif ext in (".bat", ".cmd"):
                subprocess.Popen(["cmd", "/c", "start", "", path], cwd=os.path.dirname(path),
                                 creationflags=DETACHED_PROCESS, close_fds=True)
            else:
                subprocess.Popen([path], cwd=os.path.dirname(path) or None, close_fds=True,
                                 creationflags=DETACHED_PROCESS,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "action": "launched", "exe": exe_name or os.path.basename(path)}
        except Exception as e:
            # WinError 740: target manifest requires elevation (e.g. UU加速器).
            # CreateProcess cannot elevate, but ShellExecute (os.startfile) can
            # show the UAC prompt and launch it after the user confirms.
            if getattr(e, "winerror", None) == 740 or getattr(e, "errno", None) == 740:
                try:
                    os.startfile(path)
                    return {"ok": True, "action": "launched_uac",
                            "exe": exe_name or os.path.basename(path),
                            "note": "UAC confirmation shown on PC"}
                except Exception as e2:
                    log.warning("UAC launch failed for %s: %s", path, e2)
                    return {"ok": False, "msg": "UAC launch failed: %s" % e2}
            log.warning("launch failed for %s: %s", path, e)
            return {"ok": False, "msg": "launch failed: %s" % e}

    def launch(self, page, slot):
        try:
            page_i = int(page)
            slot_i = int(slot)
        except Exception:
            return {"ok": False, "msg": "bad page/slot"}
        if slot_i < 0 or slot_i >= 8:
            return {"ok": False, "msg": "slot out of range (0-7)"}
        cfg, _rev = self._load_config()
        pages = cfg.get("pages") or []
        if page_i < 0 or page_i >= len(pages):
            return {"ok": False, "msg": "page out of range"}
        slots = pages[page_i] if isinstance(pages[page_i], list) else []
        if slot_i >= len(slots) or not isinstance(slots[slot_i], dict):
            return {"ok": False, "msg": "slot is empty"}
        path = _resolve_path(slots[slot_i].get("path"))
        if not path:
            return {"ok": False, "msg": "empty path"}
        if not os.path.exists(path):
            return {"ok": False, "msg": "path not found: %s" % path}
        return self._launch_path(path)
