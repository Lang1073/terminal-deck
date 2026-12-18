# -*- coding: utf-8 -*-
"""WASAPI loopback spectrum service.

Spawns spectrum_worker.ps1 (embedded C# WASAPI loopback capture + 16-band FFT)
and keeps the latest 16 normalized bands (0..1) for GET /spectrum.
"""
import json
import logging
import os
import subprocess
import threading
import time

log = logging.getLogger("spectrum")

ROOT = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(ROOT, "spectrum_worker.ps1")
BANDS = 16
CREATE_NO_WINDOW = 0x08000000
FRESH_SEC = 2.0
SILENT_RESTART_SEC = 15.0


class SpectrumService:
    def __init__(self, dry_run=False, playing_fn=None):
        self.dry_run = bool(dry_run)
        self._playing_fn = playing_fn
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc = None
        self._bands = [0.0] * BANDS
        self._recv = 0.0  # time.monotonic of last worker line
        self._started = 0.0  # time.monotonic when the current worker was spawned
        self._zero_since = 0.0  # time.monotonic when continuous all-zero output began
        self._thread = None

    def start(self):
        if self.dry_run:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="spectrum-reader")
        self._thread.start()
        threading.Thread(target=self._watchdog, daemon=True, name="spectrum-watchdog").start()

    def stop(self):
        self._stop.set()
        with self._lock:
            proc = self._proc
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
        except Exception:
            pass

    def _loop(self):
        backoff = 2.0
        while not self._stop.is_set():
            proc = None
            try:
                proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", WORKER],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW)
                with self._lock:
                    self._proc = proc
                    self._started = time.monotonic()
                log.info("spectrum worker started pid=%s", proc.pid)
                while not self._stop.is_set():
                    line = proc.stdout.readline()
                    if not line:
                        break
                    s = line.decode("utf-8", "replace").strip()
                    if not s.startswith("{"):
                        continue
                    try:
                        obj = json.loads(s)
                    except Exception:
                        continue
                    arr = obj.get("spectrum")
                    if isinstance(arr, list) and len(arr) == BANDS:
                        vals = []
                        for v in arr:
                            try:
                                vals.append(max(0.0, min(1.0, float(v))))
                            except Exception:
                                vals.append(0.0)
                        with self._lock:
                            self._bands = vals
                            self._recv = time.monotonic()
                            if max(vals) > 0.005:
                                self._zero_since = 0.0
                            elif self._zero_since <= 0.0:
                                self._zero_since = self._recv
            except Exception as e:
                log.warning("spectrum worker error: %s", e)
            finally:
                try:
                    if proc and proc.poll() is None:
                        proc.kill()
                except Exception:
                    pass
                with self._lock:
                    if self._proc is proc:
                        self._proc = None
            if self._stop.is_set():
                break
            time.sleep(backoff)

    def _watchdog(self):
        """Restart a hung/stale worker (e.g. after an audio endpoint change)."""
        while not self._stop.is_set():
            self._stop.wait(2.0)
            if self._stop.is_set():
                break
            proc = None
            with self._lock:
                proc = self._proc
                last = max(self._recv, self._started)
                zero_since = self._zero_since
            if proc is not None and proc.poll() is None and last > 0:
                stale = time.monotonic() - last
                if stale > 12.0:
                    log.warning("spectrum worker pid=%s stale for %.0fs, restarting", proc.pid, stale)
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    continue
                # A worker bound to an old (no longer default) audio endpoint keeps
                # emitting valid JSON with all zeros, so it never looks stale.
                # If media is playing and we still see pure silence, rebind the worker.
                if zero_since > 0.0 and (time.monotonic() - zero_since) > SILENT_RESTART_SEC:
                    playing = False
                    try:
                        if self._playing_fn is not None:
                            playing = bool(self._playing_fn())
                    except Exception:
                        playing = False
                    if playing:
                        log.warning("spectrum worker pid=%s silent for %.0fs while playing, restarting",
                                    proc.pid, time.monotonic() - zero_since)
                        try:
                            proc.kill()
                        except Exception:
                            pass

    def get(self):
        with self._lock:
            fresh = (time.monotonic() - self._recv) < FRESH_SEC if self._recv > 0 else False
            bands = list(self._bands) if fresh else [0.0] * BANDS
        return {"ok": True, "ts": int(time.time() * 1000), "bands": bands}
