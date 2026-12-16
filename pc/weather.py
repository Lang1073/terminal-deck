# -*- coding: utf-8 -*-
"""Weather + location service.

- Windows WinRT Geolocator (locate.ps1) for lat/lon, refreshed every ~20 min.
- QWeather JWT (qweather.js, Node crypto Ed25519) is the preferred provider when the
  user supplies a QWeather key (see pc/settings.json or QWEATHER_KEY env / keys dir).
- Free fallback without any key: Open-Meteo current weather (WMO weather codes) using
  the Windows location coordinates, or IP city -> Open-Meteo geocoding when Windows
  location fails.
- Everything is cached in memory (and runtime/weather_cache.json) for /state.
"""
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import paths

log = logging.getLogger("weather")

ROOT = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(ROOT)
RUNTIME = os.path.join(ROOT, "runtime")
CACHE_PATH = os.path.join(RUNTIME, "weather_cache.json")
LOCATE_PS1 = os.path.join(ROOT, "locate.ps1")
QWEATHER_JS = os.path.join(ROOT, "qweather.js")
NODE_DEFAULT = paths.find_node()
CREATE_NO_WINDOW = 0x08000000
SETTINGS_PATH = os.path.join(ROOT, "settings.json")

WEATHER_TTL = 3600.0      # 1 hour
LOCATION_TTL = 1200.0     # 20 minutes

WMO_TEXT = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "雷阵雨伴冰雹",
}


def kind_from_text(text):
    """Map Chinese weather text to a coarse icon kind used by the phone UI."""
    t = str(text or "")
    if "雪" in t or "冰雹" in t:
        return "snow"
    if "雨" in t or "雷" in t:
        return "rain"
    if "雾" in t or "霾" in t or "沙" in t or "尘" in t:
        return "fog"
    if "晴" in t and "云" not in t:
        return "sun"
    if "晴" in t and "云" in t:
        return "suncloud"
    if "云" in t or "阴" in t:
        return "cloud"
    return "cloud"


def kind_from_code(code):
    try:
        c = int(code)
    except Exception:
        return "cloud"
    if c in (0, 1):
        return "sun" if c == 0 else "suncloud"
    if c in (2, 3):
        return "cloud"
    if c in (45, 48):
        return "fog"
    if 51 <= c <= 67 or 80 <= c <= 82 or 95 <= c <= 99:
        return "rain"
    if 71 <= c <= 77 or 85 <= c <= 86:
        return "snow"
    return "cloud"


def compass(deg):
    names = ["北", "东北", "东", "东南", "南", "西南", "西", "西北"]
    try:
        d = float(deg) % 360.0
    except Exception:
        return ""
    return names[int((d + 22.5) % 360 // 45) % 8]


def _load_overrides():
    try:
        with open(os.path.join(ROOT, "config.json"), "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def _load_settings():
    """config.json (app-managed) + optional pc/settings.json (daemon settings)."""
    cfg = _load_overrides()
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
            s = json.load(f)
        if isinstance(s, dict):
            cfg = dict(cfg)
            cfg.update(s)
    except Exception:
        pass
    return cfg


def _find_qweather_key(cfg):
    cands = [
        cfg.get("qweather_key"),
        os.environ.get("QWEATHER_KEY"),
        os.path.join(BASE, "qweather_keys", "ed25519-private.pem"),
    ]
    for c in cands:
        if c:
            p = os.path.expandvars(os.path.expanduser(str(c)))
            if os.path.isfile(p):
                return os.path.abspath(p)
    return None


def _http_json(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": "terminal-deck/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads((resp.read() or b"{}").decode("utf-8", "replace"))


class WeatherService(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="weather")
        cfg = _load_settings()
        self.node = cfg.get("node_path") or NODE_DEFAULT
        self.qweather_key = _find_qweather_key(cfg)
        self.qweather_ok = bool(self.qweather_key)
        self._qenv = os.environ.copy()
        if self.qweather_key:
            self._qenv["QWEATHER_KEY"] = self.qweather_key
        for env_name, cfg_key in (("QWEATHER_HOST", "qweather_host"), ("QWEATHER_ISS", "qweather_iss"),
                                  ("QWEATHER_SUB", "qweather_sub"), ("QWEATHER_KID", "qweather_kid")):
            v = cfg.get(cfg_key) or os.environ.get(env_name)
            if v:
                self._qenv[env_name] = str(v)
        self._lock = threading.Lock()
        self._weather = {"temp": 0, "text": "", "city": ""}
        self._weather_ts = 0.0
        self._loc = None  # {"lat","lon","acc","source","ts"}
        self._override = None  # manual location override {"name","lat","lon"}
        ov = cfg.get("weather_location")
        if isinstance(ov, dict) and ov.get("lat") is not None and ov.get("lon") is not None:
            try:
                lat, lon = float(ov["lat"]), float(ov["lon"])
                nm = str(ov.get("name") or "").strip() or ("%.4f, %.4f" % (lat, lon))
                self._override = {"name": nm, "lat": lat, "lon": lon}
            except Exception:
                self._override = None
        self._stop = threading.Event()
        self._load_cache()
        if self._override and str(self._weather.get("city") or "") != self._override["name"]:
            self._weather_ts = 0.0
        if not self.qweather_ok:
            log.info("QWeather key not configured; using free Open-Meteo weather fallback")

    # ------------------------------------------------------------ cache
    def _load_cache(self):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                c = json.load(f)
            if isinstance(c, dict):
                w = c.get("weather")
                stale = False
                if isinstance(w, dict):
                    stale = ("updated" not in w) or ("hourly" not in w) or ("daily" not in w) or ("humidity" not in w)
                    d = dict(w)
                    d["temp"] = int(d.get("temp", 0) or 0)
                    d["text"] = str(d.get("text", "") or "")
                    d["city"] = str(d.get("city", "") or "")
                    if not isinstance(d.get("hourly"), list):
                        d["hourly"] = []
                    if not isinstance(d.get("daily"), list):
                        d["daily"] = []
                    self._weather = d
                self._weather_ts = 0.0 if stale else float(c.get("weather_ts", 0) or 0)
                loc = c.get("loc")
                if isinstance(loc, dict) and "lat" in loc and "lon" in loc:
                    self._loc = loc
        except Exception:
            pass

    def _save_cache(self):
        try:
            os.makedirs(RUNTIME, exist_ok=True)
            with self._lock:
                data = {"weather": dict(self._weather), "weather_ts": self._weather_ts, "loc": self._loc}
            tmp = CACHE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, CACHE_PATH)
        except Exception as e:
            log.debug("save weather cache failed: %s", e)

    def get(self):
        with self._lock:
            w = dict(self._weather)
            w["hourly"] = [dict(x) for x in (w.get("hourly") or [])]
            w["daily"] = [dict(x) for x in (w.get("daily") or [])]
            return w

    # ------------------------------------------------------------ location override / search
    def _save_override(self, ov):
        try:
            data = {}
            try:
                with open(SETTINGS_PATH, "r", encoding="utf-8-sig") as f:
                    j = json.load(f)
                if isinstance(j, dict):
                    data = j
            except Exception:
                data = {}
            if ov:
                data["weather_location"] = {"name": ov["name"], "lat": ov["lat"], "lon": ov["lon"]}
            else:
                data.pop("weather_location", None)
            tmp = SETTINGS_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, SETTINGS_PATH)
            return True
        except Exception as e:
            log.warning("save weather location failed: %s", e)
            return False

    def _refresh_now(self):
        try:
            self._refresh_weather()
        except Exception as e:
            log.exception("weather refresh failed: %s", e)

    def set_location_override(self, name, lat, lon):
        try:
            lat, lon = float(lat), float(lon)
        except Exception:
            return {"ok": False, "msg": "无效的经纬度"}
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return {"ok": False, "msg": "经纬度超出范围"}
        nm = str(name or "").strip() or ("%.4f, %.4f" % (lat, lon))
        self._override = {"name": nm, "lat": lat, "lon": lon}
        self._save_override(self._override)
        with self._lock:
            self._weather_ts = 0.0
        threading.Thread(target=self._refresh_now, daemon=True, name="weather-refresh").start()
        log.info("weather location override -> %s (%.5f, %.5f)", nm, lat, lon)
        return {"ok": True}

    def clear_location_override(self):
        self._override = None
        self._save_override(None)
        with self._lock:
            self._weather_ts = 0.0
        threading.Thread(target=self._refresh_now, daemon=True, name="weather-refresh").start()
        log.info("weather location override cleared (auto location)")
        return {"ok": True}

    def search(self, q):
        q = str(q or "").strip()
        if not q:
            return []
        out = []
        if self.qweather_ok:
            try:
                r = subprocess.run([self.node, QWEATHER_JS, "search", q],
                                   capture_output=True, timeout=15,
                                   creationflags=CREATE_NO_WINDOW, env=self._qenv)
                lines = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
                if lines:
                    data = json.loads(lines[-1])
                    if data.get("ok"):
                        for l in (data.get("locations") or [])[:10]:
                            name = str(l.get("name") or "").strip()
                            adm2 = str(l.get("adm2") or "").strip()
                            adm1 = str(l.get("adm1") or "").strip()
                            city = ("%s %s" % (adm2, name)).strip() if (adm2 and adm2 != name) else (name or adm2 or adm1)
                            label = " · ".join([x for x in (
                                [name] if name else []) + ([adm2] if adm2 and adm2 != name else []) + (
                                [adm1] if adm1 and adm1 not in (adm2, name) else [])])
                            out.append({
                                "name": name, "adm1": adm1, "adm2": adm2,
                                "lat": float(l.get("lat") or 0), "lon": float(l.get("lon") or 0),
                                "city": city, "label": label or city, "source": "qweather",
                            })
            except Exception as e:
                log.warning("QWeather search failed: %s", e)
        if not out:
            try:
                url = ("https://geocoding-api.open-meteo.com/v1/search?name=%s&count=8&language=zh&format=json"
                       % urllib.parse.quote(q))
                j = _http_json(url, timeout=10)
                for r0 in (j.get("results") or [])[:8]:
                    name = str(r0.get("name") or "").strip()
                    adm1 = str(r0.get("admin1") or "").strip()
                    adm2 = str(r0.get("admin2") or "").strip()
                    city = ("%s %s" % (adm2, name)).strip() if (adm2 and adm2 != name) else (
                        ("%s %s" % (adm1, name)).strip() if adm1 else name)
                    label = " · ".join([x for x in (
                        [name] if name else []) + ([adm2] if adm2 and adm2 != name else []) + (
                        [adm1] if adm1 and adm1 not in (adm2, name) else [])])
                    out.append({
                        "name": name, "adm1": adm1, "adm2": adm2,
                        "lat": float(r0.get("latitude") or 0), "lon": float(r0.get("longitude") or 0),
                        "city": city, "label": label or city, "source": "open-meteo",
                    })
            except Exception as e:
                log.debug("Open-Meteo search failed: %s", e)
        return out

    # ------------------------------------------------------------ external calls
    def _locate_winrt(self):
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", LOCATE_PS1],
                capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
            out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            if not out:
                raise RuntimeError("locate.ps1 no output; err=%s" % (r.stderr or b"")[:120])
            data = json.loads(out[-1])
            if data.get("ok"):
                return data
            raise RuntimeError(data.get("error") or "locate failed")
        except Exception as e:
            log.warning("Windows location failed: %s", e)
            return None

    def _qweather(self, mode, arg=None):
        try:
            args = [self.node, QWEATHER_JS, mode]
            if arg is not None:
                args.append(arg)
            r = subprocess.run(args, capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW, env=self._qenv)
            out = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            if not out:
                raise RuntimeError("no output; err=%s" % ((r.stderr or b"")[:160]))
            data = json.loads(out[-1])
            if not data.get("ok"):
                raise RuntimeError(data.get("error") or "qweather failed")
            return data
        except Exception as e:
            log.warning("QWeather %s failed: %s", mode, e)
            return None

    # ------------------------------------------------------------ free fallback (Open-Meteo)
    def _ip_geo(self):
        """Free IP geolocation (ip-api.com) -> {lat, lon, city}."""
        try:
            j = _http_json("http://ip-api.com/json/?lang=zh-CN", timeout=8)
            if j.get("status") == "success" and j.get("lat") is not None and j.get("lon") is not None:
                city = str(j.get("city") or j.get("regionName") or "").strip()
                return {"lat": float(j["lat"]), "lon": float(j["lon"]), "city": city}
        except Exception as e:
            log.debug("ip-api geolocation failed: %s", e)
        # Fallback: pconline (HTTPS, GBK) city name only
        city = self._ip_city()
        if city:
            geo = self._geocode_openmeteo(city)
            if geo:
                return geo
        return None

    def _ip_city(self):
        try:
            req = urllib.request.Request("https://whois.pconline.com.cn/ipJson.jsp?json=true",
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read() or b""
            text = raw.decode("gbk", "replace")
            m = re.search(r"\{[\s\S]*\}", text)
            if not m:
                return ""
            j = json.loads(m.group(0))
            return str(j.get("city") or j.get("pro") or "").strip()
        except Exception as e:
            log.debug("IP city failed: %s", e)
            return ""

    def _reverse_city(self, lat, lon):
        try:
            url = ("https://api.bigdatacloud.net/data/reverse-geocode-client?latitude=%.5f&longitude=%.5f&localityLanguage=zh"
                   % (lat, lon))
            j = _http_json(url, timeout=8)
            return str(j.get("city") or j.get("locality") or j.get("principalSubdivision") or "").strip()
        except Exception:
            return ""

    def _geocode_openmeteo(self, city):
        try:
            url = ("https://geocoding-api.open-meteo.com/v1/search?name=%s&count=1&language=zh&format=json"
                   % urllib.parse.quote(city))
            j = _http_json(url, timeout=10)
            res = j.get("results") or []
            if not res:
                return None
            r = res[0]
            return {"lat": float(r["latitude"]), "lon": float(r["longitude"]),
                    "city": str(r.get("name") or city)}
        except Exception as e:
            log.debug("Open-Meteo geocode failed: %s", e)
            return None

    def _openmeteo(self, lat=None, lon=None, city=None):
        """Free no-key weather: Open-Meteo current + hourly + daily forecast."""
        try:
            if lat is None or lon is None:
                lat = lon = None
                city = ""
                if self._loc:
                    lat, lon = float(self._loc["lat"]), float(self._loc["lon"])
                    city = self._reverse_city(lat, lon) or self._ip_city()
                else:
                    geo = self._ip_geo()
                    if not geo:
                        raise RuntimeError("IP geolocation failed")
                    lat, lon, city = geo["lat"], geo["lon"], geo["city"] or ""
            else:
                city = city or ""
            url = ("https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f"
                   "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,"
                   "wind_speed_10m,wind_direction_10m"
                   "&hourly=temperature_2m,weather_code,precipitation_probability"
                   "&daily=weather_code,temperature_2m_max,temperature_2m_min"
                   "&timezone=auto&forecast_days=4" % (lat, lon))
            j = _http_json(url, timeout=10)
            cur = j.get("current") or {}
            if "temperature_2m" not in cur:
                raise RuntimeError("Open-Meteo response missing current temperature")
            temp = int(round(float(cur.get("temperature_2m") or 0)))
            code = int(cur.get("weather_code") or 0)
            humidity = int(round(float(cur.get("relative_humidity_2m") or 0)))
            feels_v = cur.get("apparent_temperature")
            feels = int(round(float(feels_v))) if feels_v is not None else temp
            wind_speed = float(cur.get("wind_speed_10m") or 0) / 3.6
            wind_dir = compass(cur.get("wind_direction_10m"))

            hourly = []
            hr = j.get("hourly") or {}
            htimes = hr.get("time") or []
            cur_hour = str(cur.get("time") or "")[:13]
            start = 0
            for i, t in enumerate(htimes):
                if str(t)[:13] >= cur_hour:
                    start = i
                    break
            htemp = hr.get("temperature_2m") or []
            hcode = hr.get("weather_code") or []
            hpop = hr.get("precipitation_probability") or []
            for i in range(start, min(start + 12, len(htimes))):
                c = int(hcode[i] or 0) if i < len(hcode) else 0
                hourly.append({
                    "time": str(htimes[i])[11:13],
                    "temp": int(round(float(htemp[i] or 0))) if i < len(htemp) else 0,
                    "kind": kind_from_code(c),
                    "text": WMO_TEXT.get(c, "天气"),
                    "pop": int(hpop[i] or 0) if i < len(hpop) else 0,
                })

            daily = []
            dd = j.get("daily") or {}
            dtimes = dd.get("time") or []
            dcode = dd.get("weather_code") or []
            dmax = dd.get("temperature_2m_max") or []
            dmin = dd.get("temperature_2m_min") or []
            for i in range(min(3, len(dtimes))):
                c = int(dcode[i] or 0) if i < len(dcode) else 0
                daily.append({
                    "date": str(dtimes[i])[5:10],
                    "kind": kind_from_code(c),
                    "text": WMO_TEXT.get(c, "天气"),
                    "temp_max": int(round(float(dmax[i] or 0))) if i < len(dmax) else 0,
                    "temp_min": int(round(float(dmin[i] or 0))) if i < len(dmin) else 0,
                })
            return {
                "temp": temp, "text": WMO_TEXT.get(code, "天气"), "city": city, "via": "open-meteo",
                "humidity": humidity, "feels": feels, "wind_dir": wind_dir,
                "wind_speed": round(wind_speed, 1), "hourly": hourly, "daily": daily,
            }
        except Exception as e:
            log.warning("Open-Meteo weather failed: %s", e)
            return None

    def _refresh_location(self):
        loc = self._locate_winrt()
        now = time.time()
        if not loc:
            return False
        old = self._loc
        self._loc = {
            "lat": float(loc["lat"]), "lon": float(loc["lon"]),
            "acc": float(loc.get("acc") or 0), "source": str(loc.get("source") or "unknown"),
            "ts": now,
        }
        moved = False
        if old:
            try:
                if abs(float(old.get("lat", 0)) - self._loc["lat"]) > 0.01 or \
                   abs(float(old.get("lon", 0)) - self._loc["lon"]) > 0.01:
                    moved = True
            except Exception:
                moved = True
        log.info("location updated: %.5f,%.5f acc=%.0fm source=%s moved=%s",
                 self._loc["lat"], self._loc["lon"], self._loc["acc"], self._loc["source"], moved)
        return moved

    def _refresh_weather(self):
        now = time.time()
        data = None
        ov = self._override
        if self.qweather_ok:
            if ov:
                data = self._qweather("weather", "%.5f,%.5f" % (ov["lon"], ov["lat"]))
            else:
                if self._loc:
                    data = self._qweather("weather", "%.5f,%.5f" % (self._loc["lon"], self._loc["lat"]))
                if not data:
                    data = self._qweather("ip")
        if not data:
            if ov:
                data = self._openmeteo(lat=ov["lat"], lon=ov["lon"], city=ov["name"])
            else:
                data = self._openmeteo()
        if not data:
            return False
        hourly = data.get("hourly") if isinstance(data, dict) else None
        daily = data.get("daily") if isinstance(data, dict) else None
        if isinstance(data.get("hourly"), list) and data.get("via") in ("coord", "gps", "ip"):
            # QWeather shape
            hourly = []
            for h in (data.get("hourly") or [])[:12]:
                try:
                    hourly.append({
                        "time": str(h.get("time") or ""),
                        "temp": int(h.get("temp") or 0),
                        "kind": kind_from_text(h.get("text")),
                        "text": str(h.get("text") or ""),
                        "pop": int(h.get("pop") or 0),
                    })
                except Exception:
                    pass
        if isinstance(data.get("daily"), list) and data.get("via") in ("coord", "gps", "ip"):
            daily = []
            for d in (data.get("daily") or [])[:3]:
                try:
                    daily.append({
                        "date": str(d.get("date") or ""),
                        "kind": kind_from_text(d.get("text")),
                        "text": str(d.get("text") or ""),
                        "temp_max": int(d.get("tempMax") or 0),
                        "temp_min": int(d.get("tempMin") or 0),
                    })
                except Exception:
                    pass
        try:
            wind_speed = float(data.get("wind_speed") if data.get("wind_speed") is not None
                               else data.get("windSpeed") or 0)
        except Exception:
            wind_speed = 0.0
        if data.get("via") in ("coord", "gps", "ip"):
            wind_speed = wind_speed / 3.6  # QWeather reports km/h
        with self._lock:
            self._weather = {
                "temp": int(data.get("temp") or 0),
                "text": str(data.get("text") or ""),
                "city": str(ov["name"] if ov and ov.get("name") else (data.get("city") or "")),
                "via": str(data.get("via") or ""),
                "humidity": int(data.get("humidity") or 0),
                "feels": int(data.get("feels") if data.get("feels") is not None else data.get("temp") or 0),
                "wind_dir": str(data.get("windDir") or data.get("wind_dir") or ""),
                "wind_speed": round(wind_speed, 1),
                "updated": time.strftime("%H:%M", time.localtime(now)),
                "hourly": hourly if isinstance(hourly, list) else [],
                "daily": daily if isinstance(daily, list) else [],
            }
            self._weather_ts = now
        log.info("weather updated: %s %dC %s (via %s)", self._weather["city"],
                 self._weather["temp"], self._weather["text"], data.get("via"))
        self._save_cache()
        return True

    # ------------------------------------------------------------ main loop
    def run(self):
        last_loc_attempt = 0.0
        while not self._stop.is_set():
            try:
                now = time.time()
                need_weather = now - self._weather_ts >= WEATHER_TTL
                loc_stale = (self._loc is None) or (now - float(self._loc.get("ts") or 0) >= LOCATION_TTL)
                moved = False
                if (not self._override) and loc_stale and now - last_loc_attempt >= 60:
                    last_loc_attempt = now
                    moved = self._refresh_location()
                if need_weather or moved:
                    self._refresh_weather()
            except Exception as e:
                log.exception("weather loop error: %s", e)
            self._stop.wait(15.0)

    def stop(self):
        self._stop.set()
