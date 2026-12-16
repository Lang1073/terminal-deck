# -*- coding: utf-8 -*-
"""Media service.

- Windows SMTC (System Media Transport Controls) via a persistent PowerShell WinRT worker
  (smtc_worker.ps1) -> current title/artist/playing/pos/dur/source; commands toggle/next/prev
  are sent through runtime/smtc_cmd.txt (the worker polls it; no stdin pipe).
- NetEase enrichment via tools/ncm.js: search song by title+artist,
  lyrics (LRC, current line follows playback position), liked state via likelist cache,
  and like/unlike sync for cmd media_like.
"""
import json
import logging
import os
import re
import subprocess
import threading
import time
import unicodedata
import urllib.request

import paths

log = logging.getLogger("media")

ROOT = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(ROOT, "runtime")
SMTC_WORKER = os.path.join(ROOT, "smtc_worker.ps1")
CMD_FILE = os.path.join(RUNTIME, "smtc_cmd.txt")
SMTC_PID = os.path.join(RUNTIME, "smtc_worker.pid")
COVERS_DIR = os.path.join(RUNTIME, "covers")

NODE_DEFAULT = paths.find_node()
NCM_JS_DEFAULT = paths.find_ncm_js()
RADIO_URL_DEFAULT = "http://127.0.0.1:8767"
SETTINGS_PATH = os.path.join(ROOT, "settings.json")
CREATE_NO_WINDOW = 0x08000000

LIKELIST_TTL = 300.0
SEARCH_RETRY = 30.0
LRC_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def _load_overrides():
    try:
        with open(os.path.join(ROOT, "config.json"), "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        cfg = c if isinstance(c, dict) else {}
    except Exception:
        cfg = {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
            s = json.load(f)
        if isinstance(s, dict):
            merged = dict(cfg)
            merged.update(s)
            cfg = merged
    except Exception:
        pass
    return cfg


def parse_lrc(text):
    """Return sorted list of (time_seconds, text)."""
    lines = []
    for raw in (text or "").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        stamps = list(LRC_RE.finditer(raw))
        if not stamps:
            continue
        content = LRC_RE.sub("", raw).strip()
        if not content:
            continue
        if content in ("暂无歌词", "纯音乐，请欣赏"):
            continue
        for m in stamps:
            mm = int(m.group(1))
            ss = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 3:
                ms = int(frac)
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac) * 100
            lines.append((mm * 60 + ss + ms / 1000.0, content))
    lines.sort(key=lambda x: x[0])
    return lines


def parse_lyric_rows(lrc, tlyric=""):
    """Full lyric lines merged with optional translation: [{t,text,tr}]."""
    base = parse_lrc(lrc)
    tr_lines = parse_lrc(tlyric) if tlyric else []
    rows = []
    for t, text in base:
        tr = ""
        if tr_lines:
            best_dt = 0.6
            for tt, txt in tr_lines:
                d = abs(tt - t)
                if d <= best_dt:
                    best_dt = d
                    tr = txt
        rows.append({"t": round(float(t), 2), "text": text, "tr": tr})
    return rows


def _norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\s\(\)\[\]（）【】\-_'\"·,.!?~—–/&:]+", "", s)
    return s


def _map_source(source, app):
    raw = (source or app or "").strip()
    low = raw.lower()
    if "cloudmusic" in low or "netease" in low or "网易云" in raw:
        return "cloudmusic"
    if "mineradio" in low:
        return "mineradio"
    if "terminal" in low or "电台" in raw:
        return "terminal_radio"
    base = raw.replace("\\", "/").split("/")[-1]
    if "." in base:
        base = base.rsplit(".", 1)[0]
    return base.lower() or "unknown"


class MediaService:
    def __init__(self):
        cfg = _load_overrides()
        self.node = cfg.get("node_path") or NODE_DEFAULT
        self.ncm = cfg.get("ncm_js") or NCM_JS_DEFAULT
        self.radio_url = (cfg.get("radio_url") or os.environ.get("TERMINAL_DECK_RADIO_URL")
                          or RADIO_URL_DEFAULT).rstrip("/")
        self.uid = str(cfg.get("netease_uid") or os.environ.get("NETEASE_UID") or "").strip()
        self._lock = threading.Lock()
        self._stop = threading.Event()

        # SMTC snapshot
        self._smtc = None
        self._smtc_recv = 0.0  # time.monotonic()
        self._proc = None
        self._proc_lock = threading.Lock()
        # terminal radio (local HTTP bridge, 127.0.0.1:8767)
        self._radio = None
        self._radio_recv = 0.0

        # NetEase enrichment state
        self._net_key = None
        self._song_id = None
        self._lyric_lines = []
        self._lyric_rows = []
        self._lyrics_rev = 0
        self._lyric_fetched = False
        self._song_meta = {}       # sid -> {"album": str, "cover": url}
        self._like_ok = False
        self._liked = False
        self._liked_known = False
        self._likelist = set()
        self._likelist_ts = 0.0
        self._resolve_ts = 0.0
        self._resolve_failed = False
        self._search_cache = {}
        self._dur_cache = {}
        self._song_dur = 0
        # estimated playback position for players (NetEase) whose SMTC timeline is 0
        self._est = None

    # ------------------------------------------------------------ lifecycle
    def start(self):
        os.makedirs(RUNTIME, exist_ok=True)
        # Remove any leftover smtc_worker.ps1 processes from earlier daemon runs
        # (forced stops leave the child PowerShell orphaned).
        try:
            ps = ('$pat = "smtc_" + "worker.ps1"; '
                  'Get-CimInstance Win32_Process -Filter "Name=\'powershell.exe\'" | '
                  'Where-Object { $_.CommandLine -like "*$pat*" -and $_.ProcessId -ne $PID } | '
                  'ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }')
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           timeout=6, capture_output=True, creationflags=CREATE_NO_WINDOW)
        except Exception:
            pass
        # A previous forced shutdown can leave the PowerShell worker orphaned;
        # terminate it by recorded PID before launching a fresh one.
        try:
            if os.path.isfile(SMTC_PID):
                old = int(open(SMTC_PID, encoding="utf-8").read().strip() or "0")
                if old > 0:
                    try:
                        os.kill(old, 15)
                    except Exception:
                        pass
                os.remove(SMTC_PID)
        except Exception:
            pass
        threading.Thread(target=self._smtc_loop, daemon=True, name="smtc-reader").start()
        threading.Thread(target=self._radio_loop, daemon=True, name="radio-reader").start()
        threading.Thread(target=self._netease_loop, daemon=True, name="netease-enrich").start()

    def stop(self):
        self._stop.set()
        # kill the PowerShell worker immediately so it cannot outlive the daemon
        with self._proc_lock:
            proc = self._proc
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
        except Exception:
            pass

    # ------------------------------------------------------------ smtc reader
    def _smtc_loop(self):
        backoff = 2.0
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SMTC_WORKER],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW)
                with self._proc_lock:
                    self._proc = proc
                try:
                    with open(SMTC_PID, "w", encoding="utf-8") as f:
                        f.write(str(proc.pid))
                except Exception:
                    pass
                while not self._stop.is_set():
                    line = proc.stdout.readline()
                    if not line:
                        break
                    try:
                        obj = json.loads(line.decode("utf-8", "replace").strip())
                    except Exception:
                        continue
                    if "media" in obj:
                        now = time.monotonic()
                        with self._lock:
                            if obj.get("ok"):
                                m = obj.get("media")
                                if m:
                                    self._smtc = m
                                    self._smtc_recv = now
                                else:
                                    self._smtc = None
                                    self._smtc_recv = now
            except Exception as e:
                log.warning("smtc worker error: %s", e)
            finally:
                try:
                    if proc and proc.poll() is None:
                        proc.kill()
                except Exception:
                    pass
                with self._proc_lock:
                    if self._proc is proc:
                        self._proc = None
                try:
                    if proc is not None and os.path.isfile(SMTC_PID):
                        cur = open(SMTC_PID, encoding="utf-8").read().strip()
                        if cur == str(proc.pid):
                            os.remove(SMTC_PID)
                except Exception:
                    pass
            if self._stop.is_set():
                break
            time.sleep(backoff)

    # ------------------------------------------------------------ helpers
    def _smtc_state(self):
        with self._lock:
            m = dict(self._smtc) if self._smtc else None
            recv = self._smtc_recv
        if not m:
            return None
        pos = float(m.get("pos") or 0)
        dur = float(m.get("dur") or 0)
        # Only extrapolate when the player actually reports a timeline; NetEase
        # reports dur=0 and pos=0, so manufacturing "pos since last heartbeat"
        # would make progress bounce back every second.
        if m.get("playing") and dur > 0:
            pos += max(0.0, time.monotonic() - recv)
        if dur > 0:
            pos = max(0.0, min(dur, pos))
        m["pos"] = pos
        return m

    # ------------------------------------------------------------ terminal radio
    def _radio_loop(self):
        while not self._stop.is_set():
            try:
                with urllib.request.urlopen(self.radio_url + "/status", timeout=0.6) as resp:
                    obj = json.loads(resp.read().decode("utf-8", "replace"))
                now = time.monotonic()
                with self._lock:
                    self._radio = obj if isinstance(obj, dict) else None
                    self._radio_recv = now
            except Exception:
                with self._lock:
                    if self._radio is not None and time.monotonic() - self._radio_recv > 3.0:
                        self._radio = None
            self._stop.wait(0.5)

    def _radio_state(self):
        with self._lock:
            r = dict(self._radio) if self._radio else None
            recv = self._radio_recv
        if not r or not r.get("ok") or not r.get("has_song"):
            return None
        pos = float(r.get("position") or 0)
        dur = float(r.get("duration") or 0)
        if r.get("playing"):
            pos += max(0.0, time.monotonic() - recv)
        if dur > 0:
            pos = max(0.0, min(dur, pos))
        r["position"] = pos
        return r

    def _pick(self):
        """Choose active media source: terminal radio (when playing / SMTC absent) or SMTC."""
        radio = self._radio_state()
        smtc = self._smtc_state()
        smtc_ok = bool(smtc and str(smtc.get("title") or "").strip())
        if radio and (radio.get("playing") or not smtc_ok):
            return "radio", radio
        if smtc_ok:
            return "smtc", smtc
        if radio:
            return "radio", radio
        return (None, None)

    def _radio_cmd(self, action):
        try:
            data = json.dumps({"action": action}).encode("utf-8")
            rq = urllib.request.Request(self.radio_url + "/ctl", data=data, method="POST",
                                        headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(rq, timeout=1.5) as resp:
                obj = json.loads(resp.read().decode("utf-8", "replace"))
            return obj if isinstance(obj, dict) else {"ok": False, "msg": "bad radio response"}
        except Exception as e:
            return {"ok": False, "msg": "terminal radio ctl failed: %s" % e}

    def _call_node(self, args, timeout=15):
        try:
            r = subprocess.run([self.node, self.ncm] + [str(a) for a in args],
                               capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
            out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            for line in reversed(out):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        return json.loads(line)
                    except Exception:
                        continue
            log.warning("ncm.js %s: no JSON (%s)", args[:1], ((r.stderr or b"")[:160]))
            return None
        except Exception as e:
            log.warning("ncm.js %s failed: %s", args[:1], e)
            return None

    def _resolve_song(self, title, artist):
        """Find NetEase song id for (title, artist). Returns id or None."""
        key = _norm(title) + "|" + _norm(artist)
        if key in self._search_cache:
            self._song_dur = int(self._dur_cache.get(key, 0) or 0)
            return self._search_cache[key]
        query = (title + " " + artist).strip()
        res = self._call_node(["search", query, 8], timeout=20)
        if not res or not res.get("ok"):
            return None
        songs = res.get("songs") or []
        if not songs:
            self._search_cache[key] = None
            return None
        nt = _norm(title)
        na = _norm(artist)
        best = None
        best_score = -1
        for s in songs:
            score = 0
            sn = _norm(s.get("name", ""))
            if sn == nt:
                score += 4
            elif nt and (nt in sn or sn in nt):
                score += 1
            sa = _norm(s.get("artist", ""))
            if na and (na in sa or sa in na or any(_norm(x) and _norm(x) in na for x in str(s.get("artist", "")).split(","))):
                score += 3
            if score > best_score:
                best_score = score
                best = s
        if best is None:
            return None
        sid = best.get("id")
        self._search_cache[key] = sid
        self._dur_cache[key] = int(best.get("dur") or 0)
        self._song_dur = int(best.get("dur") or 0)
        self._song_meta[sid] = {
            "album": str(best.get("album") or ""),
            "cover": str(best.get("cover") or ""),
        }
        log.info("resolved NetEase song: %s - %s -> id=%s (%s) score=%s",
                 title, artist, sid, best.get("name"), best_score)
        return sid

    # ------------------------------------------------------------ cover cache
    def _cover_path(self, sid):
        return os.path.join(COVERS_DIR, "%s.jpg" % str(sid))

    def _ensure_cover(self, sid):
        """Download the album cover once into runtime/covers/<sid>.jpg (best effort)."""
        if not sid:
            return False
        path = self._cover_path(sid)
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 200:
                return True
        except Exception:
            pass
        meta = self._song_meta.get(sid) or {}
        url = str(meta.get("cover") or "")
        if not url:
            return False
        urls = [url]
        if url.startswith("http://"):
            urls.append("https://" + url[len("http://"):])
        data = None
        for u in urls:
            try:
                rq = urllib.request.Request(u, headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://music.163.com/",
                })
                with urllib.request.urlopen(rq, timeout=8) as resp:
                    d = resp.read(4 * 1024 * 1024 + 1)
                if d and len(d) <= 4 * 1024 * 1024:
                    data = d
                    break
            except Exception as e:
                log.debug("cover download failed %s: %s", u, e)
        if not data:
            log.warning("cover download gave up for sid=%s url=%s", sid, url)
            return False
        try:
            os.makedirs(COVERS_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            log.info("cover saved sid=%s (%d bytes)", sid, len(data))
            return True
        except Exception as e:
            log.warning("cover save failed sid=%s: %s", sid, e)
            return False

    def get_cover(self, cid):
        """Return cover bytes for id, or None."""
        cid = str(cid or "").strip()
        if not cid or not cid.isdigit():
            return None
        path = self._cover_path(cid)
        try:
            if os.path.isfile(path) and os.path.getsize(path) > 200:
                with open(path, "rb") as f:
                    return f.read()
        except Exception:
            pass
        try:
            if self._ensure_cover(cid) and os.path.isfile(path) and os.path.getsize(path) > 200:
                with open(path, "rb") as f:
                    return f.read()
        except Exception:
            pass
        return None

    def _fetch_liked(self):
        if not self.uid:
            # UID is optional in settings: ask the logged-in NetEase account directly.
            st = self._call_node(["status"], timeout=15)
            if st and st.get("ok") and st.get("loggedIn") and st.get("userId"):
                self.uid = str(st.get("userId"))
                log.info("netease account detected: uid=%s", self.uid)
        if not self.uid:
            return False
        res = self._call_node(["likelist", self.uid], timeout=15)
        if res and res.get("ok"):
            ids = set(int(x) for x in (res.get("ids") or []) if str(x).isdigit())
            self._likelist = ids
            self._likelist_ts = time.time()
            return True
        return False

    # ------------------------------------------------------------ NetEase loop
    def _netease_loop(self):
        while not self._stop.is_set():
            try:
                kind, st = self._pick()
                title = ""
                artist = ""
                if kind == "radio" and st:
                    song = st.get("song") or {}
                    title = str(song.get("name") or "").strip()
                    artist = str(song.get("artist") or "").strip()
                elif kind == "smtc" and st:
                    title = str(st.get("title") or "").strip()
                    artist = str(st.get("artist") or "").strip()
                now = time.time()
                if not title:
                    with self._lock:
                        self._net_key = None
                        self._song_id = None
                        self._song_dur = 0
                        self._lyric_lines = []
                        self._lyric_rows = []
                        self._lyric_fetched = False
                        self._liked = False
                        self._liked_known = False
                    self._stop.wait(1.0)
                    continue
                key = _norm(title) + "|" + _norm(artist)
                if key != self._net_key:
                    self._net_key = key
                    self._song_id = None
                    self._song_dur = 0
                    with self._lock:
                        self._lyric_lines = []
                        self._lyric_rows = []
                        self._lyric_fetched = False
                        self._liked = False
                        self._liked_known = False
                    self._resolve_ts = 0.0
                    self._resolve_failed = False

                if self._song_id is None:
                    if self._resolve_failed and now - self._resolve_ts < SEARCH_RETRY:
                        self._stop.wait(1.0)
                        continue
                    sid = self._resolve_song(title, artist)
                    self._resolve_ts = time.time()
                    if sid is None:
                        self._resolve_failed = True
                        self._liked_known = False
                        self._stop.wait(1.0)
                        continue
                    self._song_id = sid
                    self._resolve_failed = False
                    threading.Thread(target=self._ensure_cover, args=(sid,), daemon=True,
                                     name="cover-dl").start()

                if not self._lyric_fetched:
                    res = self._call_node(["lyric", self._song_id], timeout=15) or {}
                    lrc = res.get("lrc") or ""
                    tlyric = res.get("tlyric") or ""
                    rows = parse_lyric_rows(lrc, tlyric)
                    lines = [(r["t"], r["text"]) for r in rows]
                    with self._lock:
                        self._lyric_lines = lines
                        self._lyric_rows = rows
                        self._lyrics_rev += 1
                        self._lyric_fetched = True
                    log.info("lyrics for %s - %s: %d lines (rev=%d)",
                             title, artist, len(lines), self._lyrics_rev)

                if kind == "smtc":
                    if now - self._likelist_ts > LIKELIST_TTL:
                        ok = self._fetch_liked()
                        with self._lock:
                            self._like_ok = ok
                    with self._lock:
                        self._liked = self._song_id in self._likelist
                        self._liked_known = bool(self._like_ok and self._song_id)
                else:
                    with self._lock:
                        self._liked = bool(st.get("liked")) if st else False
                        self._liked_known = bool(st.get("liked_known")) if st else False
            except Exception as e:
                log.exception("netease loop error: %s", e)
            self._stop.wait(0.6)

    def _current_lyric(self, pos):
        with self._lock:
            lines = self._lyric_lines
        if not lines:
            return ""
        cur = lines[0][1]
        for t, text in lines:
            if t <= pos + 0.3:
                cur = text
            else:
                break
        return cur

    # ------------------------------------------------------------ public API
    def get_media(self):
        kind, st = self._pick()
        if not kind or not st:
            return None
        if kind == "radio":
            song = st.get("song") or {}
            pos = float(st.get("position") or 0)
            title = str(song.get("name") or "")
            artist = str(song.get("artist") or "")
            album = str(song.get("album") or "")
            key = _norm(title) + "|" + _norm(artist)
            cover_id = ""
            lyric_id = ""
            rev = 0
            with self._lock:
                sid = self._song_id if key == self._net_key else None
                if sid is not None:
                    if self._lyric_fetched:
                        lyric_id = str(sid)
                    if os.path.isfile(self._cover_path(sid)):
                        cover_id = str(sid)
                    rev = self._lyrics_rev
                    if not album:
                        album = str((self._song_meta.get(sid) or {}).get("album") or "")
            return {
                "title": title,
                "artist": artist,
                "album": album,
                "pos": int(round(pos)),
                "dur": int(round(float(st.get("duration") or song.get("dur") or 0))),
                "playing": bool(st.get("playing")),
                "liked": bool(st.get("liked")),
                "liked_known": bool(st.get("liked_known")),
                "source": "terminal_radio",
                "lyric": str(st.get("lyric") or ""),
                "cover_id": cover_id,
                "lyric_id": lyric_id,
                "lyrics_rev": rev,
            }
        smtc = st
        title = str(smtc.get("title") or "")
        artist = str(smtc.get("artist") or "")
        key = _norm(title) + "|" + _norm(artist)
        playing = bool(smtc.get("playing"))
        pos_raw = float(smtc.get("pos") or 0)
        dur = float(smtc.get("dur") or 0)
        now = time.monotonic()
        with self._lock:
            liked = self._liked
            liked_known = self._liked_known
            likelist_current = self._song_id is not None and bool(self._like_ok)
            # if likelist was refreshed after our snapshot, recompute cheaply
            if likelist_current:
                liked = self._song_id in self._likelist
            if self._song_id and key == self._net_key and dur <= 0:
                dur = float(self._song_dur or 0)
            # Some players (NetEase PC) report an empty SMTC timeline (pos=0,dur=0).
            # Estimate position from playback state; resync if a real timeline exists.
            est = self._est
            if est is None or est.get("key") != key:
                est = {"key": key, "pos": max(0.0, pos_raw), "ts": now, "playing": playing}
                self._est = est
            else:
                dt = max(0.0, now - float(est.get("ts") or now))
                if est.get("playing"):
                    est["pos"] = float(est.get("pos") or 0.0) + dt
                est["ts"] = now
                est["playing"] = playing
                if pos_raw > 0:
                    est["pos"] = pos_raw
            pos = pos_raw if pos_raw > 0 else float(est.get("pos") or 0.0)
            if dur > 0:
                pos = max(0.0, min(dur, pos))
            else:
                pos = max(0.0, pos)
            album = ""
            cover_id = ""
            lyric_id = ""
            rev = 0
            sid = self._song_id if key == self._net_key else None
            if sid is not None:
                if self._lyric_fetched:
                    lyric_id = str(sid)
                if os.path.isfile(self._cover_path(sid)):
                    cover_id = str(sid)
                rev = self._lyrics_rev
                album = str((self._song_meta.get(sid) or {}).get("album") or "")
        return {
            "title": title,
            "artist": artist,
            "album": album,
            "pos": int(round(pos)),
            "dur": int(round(dur)),
            "playing": playing,
            "liked": bool(liked),
            "liked_known": bool(liked_known),
            "source": _map_source(smtc.get("source"), smtc.get("app")),
            "lyric": self._current_lyric(pos),
            "cover_id": cover_id,
            "lyric_id": lyric_id,
            "lyrics_rev": rev,
        }

    def get_lyrics(self):
        """Full lyric lines for the currently active track (with optional translations)."""
        kind, st = self._pick()
        title = artist = ""
        if kind == "radio" and st:
            song = st.get("song") or {}
            title = str(song.get("name") or "")
            artist = str(song.get("artist") or "")
        elif kind == "smtc" and st:
            title = str(st.get("title") or "")
            artist = str(st.get("artist") or "")
        key = _norm(title) + "|" + _norm(artist)
        with self._lock:
            sid = self._song_id if key == self._net_key else None
            rows = [dict(r) for r in self._lyric_rows] if sid is not None else []
            rev = self._lyrics_rev
        return {
            "ok": True,
            "id": str(sid or ""),
            "title": title,
            "artist": artist,
            "rev": rev,
            "lines": rows,
        }

    def _send_worker_cmd(self, cmd):
        try:
            os.makedirs(RUNTIME, exist_ok=True)
            tmp = CMD_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(cmd)
            os.replace(tmp, CMD_FILE)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "msg": "failed to send media command: %s" % e}

    def cmd_toggle(self):
        kind, _ = self._pick()
        if kind == "radio":
            return self._radio_cmd("toggle")
        return self._send_worker_cmd("toggle")

    def cmd_next(self):
        kind, _ = self._pick()
        if kind == "radio":
            return self._radio_cmd("next")
        return self._send_worker_cmd("next")

    def cmd_prev(self):
        kind, _ = self._pick()
        if kind == "radio":
            return self._radio_cmd("prev")
        return self._send_worker_cmd("prev")

    def cmd_like(self):
        """Toggle NetEase 'liked' for the current song (synchronous)."""
        kind, st = self._pick()
        if not kind or not st:
            return {"ok": False, "msg": "no current media"}
        if kind == "radio":
            res = self._radio_cmd("like")
            if not res.get("ok"):
                return {"ok": False, "msg": res.get("msg") or "终端电台收藏失败"}
            song = st.get("song") or {}
            return {"ok": True, "liked": not bool(st.get("liked")),
                    "songId": song.get("id")}
        smtc = st
        title = str(smtc.get("title") or "").strip()
        artist = str(smtc.get("artist") or "").strip()
        key = _norm(title) + "|" + _norm(artist)
        with self._lock:
            same = (key == self._net_key)
            sid = self._song_id if same else None
        if sid is None:
            sid = self._resolve_song(title, artist)
            if sid is None:
                return {"ok": False, "msg": "无法匹配到网易云歌曲"}
            with self._lock:
                self._net_key = key
                self._song_id = sid
                self._lyric_fetched = False
            threading.Thread(target=self._ensure_cover, args=(sid,), daemon=True,
                             name="cover-dl").start()
        # refresh likelist if stale so we toggle from the correct state
        if time.time() - self._likelist_ts > LIKELIST_TTL:
            self._fetch_liked()
        with self._lock:
            currently_liked = sid in self._likelist
        target = not currently_liked
        res = self._call_node(["like", sid, 1 if target else 0], timeout=15)
        if not res or not res.get("ok"):
            return {"ok": False, "msg": "网易云收藏操作失败: %s" % ((res or {}).get("code") or "no response")}
        with self._lock:
            if target:
                self._likelist.add(sid)
            else:
                self._likelist.discard(sid)
            self._like_ok = True
            if self._song_id == sid:
                self._liked = target
                self._liked_known = True
            # NetEase updates the liked playlist after a short delay; resync from
            # server ~6s later instead of waiting for the 5-minute TTL.
            self._likelist_ts = time.time() - (LIKELIST_TTL - 6.0)
        log.info("media_like %s -> %s (id=%s)", title, "liked" if target else "unliked", sid)
        return {"ok": True, "liked": target, "songId": sid}
