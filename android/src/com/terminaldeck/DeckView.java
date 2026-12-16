package com.terminaldeck;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.os.Vibrator;
import android.util.Base64;
import android.view.MotionEvent;
import android.view.View;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * 终端面板全部界面（启动动画 / 信息仪表 / 快捷应用 / 调节弹窗 / 消息浮层 /
 * 通知弹窗 / 通话弹窗 / 拍照确认）自绘于单个 Canvas，逻辑坐标 480x800 或 800x480，
 * 按实际像素等比缩放居中。布局/文案/配色严格对照 mockups。
 */
public class DeckView extends View {

    public interface Callback {
        void onRequestCamera();
        void onToast(String msg);
        void onLocationInputShow(String text, int left, int top, int width, int height);
        void onLocationInputHide();
    }

    // ---------- palette (mockups/ui_preview.py) ----------
    static final int BG      = 0xFF040B07;
    static final int GREEN   = 0xFF56FF8A;
    static final int BRIGHT  = 0xFFB0FFC8;
    static final int MID     = 0xFF2EA85C;
    static final int DIM     = 0xFF16482A;
    static final int LINE    = 0xFF1A5630;
    static final int AMBER   = 0xFFFFB45A;

    static final long BOOT_MS = 1500;
    static final long HOLD_MS = 5000;

    static class Msg {
        String id = "", source = "", time = "", text = "";
        boolean read = false;
        long ts = 0;
    }

    static class HourItem {
        String time = "", kind = "cloud", text = "";
        int temp = 0, pop = 0;
    }

    static class DayItem {
        String date = "", kind = "cloud", text = "";
        int max = 0, min = 0;
    }

    static class Alrm {
        String id = "", repeat = "daily", label = "", next = "";
        int hour = 0, minute = 0;
        boolean enabled = true;
    }

    static class LyricLine {
        float t = 0f;
        String text = "", tr = "";
    }

    // ---------- basics ----------
    private Callback cb;
    private TerminalClient client;

    private final Paint tp = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint lp = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fp = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bp = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
    private final Typeface MONO = Typeface.create("monospace", Typeface.NORMAL);
    private final Typeface MONOB = Typeface.create("monospace", Typeface.BOLD);

    private int vw = 480, vh = 800;
    private boolean land = false;
    private float LW = 480f, LH = 800f;
    private boolean tall = false;          // 长屏(>=18:9)：虚拟长轴延伸铺满 + 放大排版
    private static final float BIG_K = 1.2f;
    private float scale = 1f, ox = 0f, oy = 0f;

    // ---------- mode / navigation ----------
    private boolean booting = false;
    private boolean bootPlayed = false;
    private long bootStart = 0;
    private int page = 0;              // 0 = 信息, 1 = 快捷
    private boolean ctrlOpen = false;
    private boolean msgsOpen = false;
    private boolean confirmOpen = false;

    // ---------- state from /state ----------
    private boolean haveState = false;
    private boolean online = false;
    private long lastStateAt = 0;

    private String clockTime = null, clockDate = null, clockWeekday = null;

    private boolean haveWeather = false;
    private String weatherText = "";

    private boolean haveSys = false;
    private long netUp = 0, netDown = 0;
    private int cpuPct = 0, cpuTemp = 0;
    private float cpuFreq = 0f;
    private int gpuPct = 0, gpuTemp = 0;
    private float vramUsed = 0f, vramTotal = 0f;
    private int ramPct = 0;
    private float ramUsed = 0f, ramTotal = 0f;

    private boolean haveFps = false;
    private int fpsValue = -1, fpsLow = -1, fpsAvg = -1, fpsGpu = -1;
    private String fpsApp = "";

    private boolean haveMedia = false;
    private String mTitle = "", mArtist = "", mLyric = "";
    private long mPos = 0, mDur = 0;
    private boolean mPlaying = false, mLiked = false, mLikedKnown = false;
    private String mAlbum = "", mSource = "", mCoverId = "", mLyricId = "";
    private long mLyricRev = -1;

    // ---------- detail pages ----------
    static final int DT_NONE = 0, DT_SYSTEM = 1, DT_FPS = 2, DT_MUSIC = 3, DT_TIME = 4;
    private int detail = DT_NONE;
    private int timeTab = 0;               // 0 = 时钟·天气, 1 = 闹钟, 2 = 倒计时
    private String detailTarget = null;    // pressed target inside detail pages

    // weather detail (from /state.weather)
    private String wCity = "", wText = "", wVia = "", wWindDir = "", wUpdated = "";
    private int wHumidity = 0, wFeels = 0, wTemp = 0;
    private float wWindSpeed = 0f;
    private List<HourItem> wHours = new ArrayList<>();
    private List<DayItem> wDays = new ArrayList<>();

    // ---------- weather location picker ----------
    static class LocItem {
        String label = "", name = "", adm1 = "", adm2 = "", city = "";
        double lat = 0, lon = 0;
    }
    private boolean locOpen = false;
    private String locQuery = "", locLastQuery = "", locError = "";
    private List<LocItem> locResults = new ArrayList<>();
    private boolean locLoading = false;
    private long locSeq = 0;
    private Runnable locSearchRunnable = null;

    // pc timers state (from /state)
    private List<Alrm> alarms = new ArrayList<>();
    private int cdTotal = 0, cdRemain = 0;
    private boolean cdRunning = false;
    private boolean haveTimerPop = false;
    private String tpId = "", tpKind = "", tpTime = "", tpText = "";
    private boolean tpSnooze = false;
    private String tpClosedId = "";
    private long tpClosedAt = 0;
    private int lastServerCdTotal = -1;

    // alarm/countdown editor state (local, phone-side)
    private boolean alarmEditing = false;
    private String alarmEditId = "";
    private int aeHour = 7, aeMin = 30;
    private boolean aeDaily = true;
    private int customSec = 300;           // countdown set value on the page

    // music detail extras
    private List<LyricLine> lyricLines = new ArrayList<>();
    private String lyricLoadedKey = "";
    private String lyricWantKey = "";
    private Bitmap coverBmp = null;
    private String coverLoadedId = "", coverWantId = "";
    private long lastCoverTry = 0, lastLyricTry = 0;
    private boolean abSide = false;
    private float[] specBands = new float[16];
    private long specAt = 0;
    private final Paint coverPaint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);

    // 60s local history (one sample per /state poll)
    private final List<Float> hCpu = new ArrayList<>(), hGpu = new ArrayList<>(), hRam = new ArrayList<>();
    private final List<Float> hUp = new ArrayList<>(), hDown = new ArrayList<>(), hFps = new ArrayList<>();
    private long lastHistAt = 0;

    private int unread = 0;
    private List<Msg> msgs = new ArrayList<>();

    private boolean havePopup = false;
    private String pId = null, pTag = "", pText = "";
    private long pTotalMs = 20000, pSeenAt = 0;
    private boolean pLocalClosed = false;

    private boolean haveCall = false;
    private String cId = "", cTag = "", cName = "", cSub = "", cState = "";
    private String lastCallId = "";
    private long callBusyUntil = 0;

    private int volume = 0, brightness = 0;
    private boolean muted = false;
    private boolean haveCtrl = false;
    private long ctrlOverrideUntil = 0;

    private int appsRev = -1;
    private ArrayList<ArrayList<Bitmap>> appIcons = new ArrayList<>();
    private ArrayList<ArrayList<String>> appNames = new ArrayList<>();
    private int appsPageCount = 1;
    private int appsCurPage = 0;
    private float appsOffset = 0f;
    private boolean appsDragging = false;
    private int appPressSlot = -1;
    private int appFlashPage = -1, appFlashSlot = -1;
    private long appFlashUntil = 0;

    // ---------- photo confirm ----------
    private File photoFile;
    private Bitmap photoBmp;
    private String photoInfo = "";
    private String uploadError = null;
    private boolean uploading = false;

    // ---------- touch state ----------
    private String target = null;
    private String pressedTarget = null;
    private float downX = 0, downY = 0;
    private int activeSlider = 0;
    private long lastSliderSendAt = 0;
    private float scrollStartY = 0, scrollStartScroll = 0;
    private boolean scrollMoved = false;
    private float msgScroll = 0f;
    private float swipeStartX = 0, swipeStartY = 0;
    private String holdBtn = null;
    private long holdStart = 0;
    private boolean holdFired = false;

    // ---------- ticker ----------
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean tickerOn = false;
    private final Runnable ticker = new Runnable() {
        @Override public void run() {
            tickerOn = false;
            long now = SystemClock.uptimeMillis();
            if (holdBtn != null && !holdFired && now - holdStart >= HOLD_MS) {
                holdFired = true;
                haptic();
                if ("restart".equals(holdBtn)) sendCmdType("restart");
                else if ("shutdown".equals(holdBtn)) sendCmdType("shutdown");
                invalidate();
            }
            if (appFlashUntil > 0) {
                if (now < appFlashUntil) {
                    invalidate();
                    ensureTicker();
                } else {
                    appFlashUntil = 0;
                    invalidate();
                }
            }
            if (online && now - lastStateAt > 3000) {
                online = false;
                invalidate();
            }
            if (needsTicker()) {
                invalidate();
                ensureTicker();
            }
        }
    };

    private final TerminalClient.Listener netListener = new TerminalClient.Listener() {
        @Override public void onState(JSONObject state) { applyState(state); }
        @Override public void onOffline() {
            online = false;
            specBands = new float[16];
            if (client != null) client.setSpectrumWanted(false);
            invalidate();
        }
        @Override public void onApps(int rev, JSONArray pages) { applyApps(rev, pages); }
        @Override public void onCmdResult(boolean ok, String msg) {
            if (!ok && cb != null) cb.onToast(msg == null || msg.isEmpty() ? "指令发送失败" : msg);
        }
        @Override public void onUploadResult(boolean ok, String msg) { handleUploadResult(ok, msg); }
        @Override public void onLyrics(JSONObject resp) {
            if (resp == null) return;
            String id = TerminalClient.str(resp, "id", "");
            long rev = (long) resp.optDouble("rev", 0);
            String key = id + "#" + rev;
            if (!key.equals(lyricLoadedKey)) {
                lyricLoadedKey = key;
                ArrayList<LyricLine> list = new ArrayList<>();
                JSONArray arr = resp.optJSONArray("lines");
                if (arr != null) {
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject o = arr.optJSONObject(i);
                        if (o == null) continue;
                        LyricLine l = new LyricLine();
                        l.t = (float) o.optDouble("t", 0);
                        l.text = TerminalClient.str(o, "text", "");
                        l.tr = TerminalClient.str(o, "tr", "");
                        list.add(l);
                    }
                }
                lyricLines = list;
                invalidate();
            }
        }
        @Override public void onCover(Bitmap bmp, String coverId) {
            if (bmp == null) return;
            if (coverId == null || !coverId.equals(coverWantId)) return;
            if (coverBmp != null && coverBmp != bmp) {
                try { coverBmp.recycle(); } catch (Exception ignored) { }
            }
            coverBmp = bmp;
            coverLoadedId = coverId;
            invalidate();
        }
        @Override public void onSpectrum(float[] bands) {
            if (bands == null) return;
            float[] b = new float[16];
            for (int i = 0; i < 16 && i < bands.length; i++) b[i] = clampF(bands[i], 0f, 1f);
            specBands = b;
            specAt = SystemClock.uptimeMillis();
            if (detail == DT_MUSIC) invalidate();
        }
        @Override public void onWeatherSearch(long seq, JSONObject resp) {
            if (seq != locSeq || !locOpen || resp == null) return;
            locLoading = false;
            ArrayList<LocItem> list = new ArrayList<>();
            JSONArray arr = resp.optJSONArray("results");
            if (arr != null) {
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o == null) continue;
                    LocItem it = new LocItem();
                    it.label = TerminalClient.str(o, "label", "");
                    it.name = TerminalClient.str(o, "name", "");
                    it.adm1 = TerminalClient.str(o, "adm1", "");
                    it.adm2 = TerminalClient.str(o, "adm2", "");
                    it.city = TerminalClient.str(o, "city", "");
                    it.lat = o.optDouble("lat", 0);
                    it.lon = o.optDouble("lon", 0);
                    if (it.label.isEmpty()) it.label = it.city.isEmpty() ? it.name : it.city;
                    list.add(it);
                }
            }
            locResults = list;
            locError = list.isEmpty() ? "未找到匹配的位置" : "";
            invalidate();
        }
    };

    public DeckView(Context context) {
        super(context);
        setFocusable(true);
        setKeepScreenOn(true);
        client = new TerminalClient(netListener);
    }

    public void setCallback(Callback c) { this.cb = c; }

    public void startClient() { if (client != null) client.start(); }

    public void stopClient() { if (client != null) client.stop(); }

    public void destroyView() {
        handler.removeCallbacksAndMessages(null);
        tickerOn = false;
        if (client != null) client.stop();
    }

    public boolean isConfirmOpen() { return confirmOpen; }

    public boolean isBootShowing() { return booting; }

    public void replayBoot() {
        booting = true;
        bootPlayed = true;
        bootStart = SystemClock.uptimeMillis();
        page = 0;
        ctrlOpen = false;
        msgsOpen = false;
        detailChanged(DT_NONE);
        if (confirmOpen) hideConfirm();
        appsOffset = 0f; appsDragging = false;
        target = null; pressedTarget = null; activeSlider = 0;
        holdBtn = null; holdFired = false;
        invalidate();
        postInvalidateOnAnimation();
    }

    public void hideConfirmDirect() { if (confirmOpen || uploading) hideConfirm(); }

    public boolean handleBack() {
        if (confirmOpen) return true;
        if (haveCall) return true;
        if (haveTimerPop && !tpId.equals(tpClosedId)) return true;
        if (locOpen) { closeLocationDialog(); return true; }
        if (msgsOpen) { msgsOpen = false; invalidate(); return true; }
        if (ctrlOpen) { ctrlOpen = false; invalidate(); return true; }
        if (detail != DT_NONE) {
            detailChanged(DT_NONE);
            invalidate();
            return true;
        }
        if (page == 1) { page = 0; appsOffset = 0f; invalidate(); return true; }
        return true;
    }

    @Override protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        if (!bootPlayed) {
            bootPlayed = true;
            booting = true;
            bootStart = SystemClock.uptimeMillis();
        }
        setKeepScreenOn(true);
    }

    @Override protected void onDetachedFromWindow() {
        handler.removeCallbacksAndMessages(null);
        tickerOn = false;
        super.onDetachedFromWindow();
    }

    @Override protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        vw = Math.max(1, w);
        vh = Math.max(1, h);
        land = vw > vh;
        if (land) {
            float want = 480f * vw / (float) vh;
            tall = want >= 880f;                 // 约 18:9 及以上
            LH = 480f;
            LW = tall ? want : 800f;
        } else {
            float want = 480f * vh / (float) vw;
            tall = want >= 880f;
            LW = 480f;
            LH = tall ? want : 800f;
        }
        scale = Math.min(vw / LW, vh / LH);
        ox = (vw - LW * scale) / 2f;
        oy = (vh - LH * scale) / 2f;
        appsOffset = 0f; appsDragging = false; activeSlider = 0;
        holdBtn = null; holdFired = false;
        target = null; pressedTarget = null;
        invalidate();
        if (locOpen) pushLocInputRect();
    }

    // ======================================================================
    // networking -> model
    // ======================================================================

    private void applyState(JSONObject s) {
        if (s == null) return;
        long now = SystemClock.uptimeMillis();
        haveState = true;
        online = true;
        lastStateAt = now;

        JSONObject clock = s.optJSONObject("clock");
        if (clock != null) {
            String t = TerminalClient.str(clock, "time", "");
            if (!t.isEmpty()) clockTime = t;
            String d = TerminalClient.str(clock, "date", "");
            if (!d.isEmpty()) clockDate = d;
            String wd = TerminalClient.str(clock, "weekday", "");
            if (!wd.isEmpty()) clockWeekday = wd;
        }

        JSONObject w = s.optJSONObject("weather");
        if (w != null) {
            haveWeather = true;
            String wt = TerminalClient.str(w, "text", "");
            double temp = w.optDouble("temp", Double.NaN);
            wTemp = Double.isNaN(temp) ? 0 : (int) Math.round(temp);
            String tempStr = Double.isNaN(temp) ? "--" : String.valueOf((int) Math.round(temp));
            weatherText = (wt.isEmpty() ? "" : wt + " ") + tempStr + "°C";
            wCity = TerminalClient.str(w, "city", "");
            wText = wt;
            wVia = TerminalClient.str(w, "via", "");
            wWindDir = TerminalClient.str(w, "wind_dir", "");
            wUpdated = TerminalClient.str(w, "updated", "");
            wHumidity = w.optInt("humidity", 0);
            wFeels = w.optInt("feels", (int) Math.round(Double.isNaN(temp) ? 0 : temp));
            wWindSpeed = (float) w.optDouble("wind_speed", 0);
            ArrayList<HourItem> nh = new ArrayList<>();
            JSONArray ha = w.optJSONArray("hourly");
            if (ha != null) {
                for (int i = 0; i < ha.length(); i++) {
                    JSONObject o = ha.optJSONObject(i);
                    if (o == null) continue;
                    HourItem it = new HourItem();
                    it.time = TerminalClient.str(o, "time", "");
                    it.kind = TerminalClient.str(o, "kind", "cloud");
                    it.text = TerminalClient.str(o, "text", "");
                    it.temp = o.optInt("temp", 0);
                    it.pop = o.optInt("pop", 0);
                    nh.add(it);
                }
            }
            wHours = nh;
            ArrayList<DayItem> nd = new ArrayList<>();
            JSONArray da = w.optJSONArray("daily");
            if (da != null) {
                for (int i = 0; i < da.length(); i++) {
                    JSONObject o = da.optJSONObject(i);
                    if (o == null) continue;
                    DayItem it = new DayItem();
                    it.date = TerminalClient.str(o, "date", "");
                    it.kind = TerminalClient.str(o, "kind", "cloud");
                    it.text = TerminalClient.str(o, "text", "");
                    it.max = o.optInt("temp_max", 0);
                    it.min = o.optInt("temp_min", 0);
                    nd.add(it);
                }
            }
            wDays = nd;
        } else {
            haveWeather = false;
            weatherText = "";
            wHours = new ArrayList<>();
            wDays = new ArrayList<>();
        }

        JSONObject sys = s.optJSONObject("system");
        if (sys != null) {
            haveSys = true;
            netUp = (long) sys.optDouble("net_up", 0);
            netDown = (long) sys.optDouble("net_down", 0);
            JSONObject cpu = sys.optJSONObject("cpu");
            if (cpu != null) {
                cpuPct = cpu.optInt("pct", 0);
                cpuTemp = (int) Math.round(cpu.optDouble("temp", 0));
                cpuFreq = (float) cpu.optDouble("freq_ghz", 0);
            }
            JSONObject gpu = sys.optJSONObject("gpu");
            if (gpu != null) {
                gpuPct = gpu.optInt("pct", 0);
                gpuTemp = (int) Math.round(gpu.optDouble("temp", 0));
                vramUsed = (float) gpu.optDouble("vram_used_gb", 0);
                vramTotal = (float) gpu.optDouble("vram_total_gb", 0);
            }
            JSONObject ram = sys.optJSONObject("ram");
            if (ram != null) {
                ramPct = ram.optInt("pct", 0);
                ramUsed = (float) ram.optDouble("used_gb", 0);
                ramTotal = (float) ram.optDouble("total_gb", 0);
            }
        } else {
            haveSys = false;
        }

        JSONObject fps = s.optJSONObject("fps");
        if (fps != null) {
            haveFps = true;
            fpsValue = fps.optInt("value", -1);
            fpsLow = fps.optInt("low1", -1);
            fpsAvg = fps.optInt("avg", -1);
            fpsGpu = fps.optInt("gpu_pct", -1);
            fpsApp = TerminalClient.str(fps, "app", "");
        } else {
            haveFps = false;
        }

        JSONObject media = s.optJSONObject("media");
        if (media != null) {
            haveMedia = true;
            mTitle = TerminalClient.str(media, "title", "");
            mArtist = TerminalClient.str(media, "artist", "");
            mPos = (long) media.optDouble("pos", 0);
            mDur = (long) media.optDouble("dur", 0);
            mPlaying = media.optBoolean("playing", false);
            mLiked = media.optBoolean("liked", false);
            mLikedKnown = media.optBoolean("liked_known", false);
            mLyric = TerminalClient.str(media, "lyric", "");
            mAlbum = TerminalClient.str(media, "album", "");
            mSource = TerminalClient.str(media, "source", "");
            String cid = TerminalClient.str(media, "cover_id", "");
            String lid = TerminalClient.str(media, "lyric_id", "");
            long lrev = (long) media.optDouble("lyrics_rev", 0);
            mCoverId = cid;
            mLyricId = lid;
            mLyricRev = lrev;
            if (!cid.isEmpty() && !cid.equals(coverWantId)) {
                coverWantId = cid;
                coverLoadedId = "";
                lastCoverTry = now;
                if (coverBmp != null) {
                    try { coverBmp.recycle(); } catch (Exception ignored) { }
                    coverBmp = null;
                }
                client.fetchCover(cid);
            } else if (!cid.isEmpty() && coverBmp == null && !cid.equals(coverLoadedId)
                    && now - lastCoverTry > 5000) {
                lastCoverTry = now;
                client.fetchCover(cid);
            } else if (cid.isEmpty()) {
                coverWantId = "";
                coverLoadedId = "";
                if (coverBmp != null) {
                    try { coverBmp.recycle(); } catch (Exception ignored) { }
                    coverBmp = null;
                }
            }
            if (!lid.isEmpty()) {
                String lkey = lid + "#" + lrev;
                if (!lkey.equals(lyricWantKey)) {
                    lyricWantKey = lkey;
                    lastLyricTry = now;
                    client.fetchLyrics(lid);
                } else if (!lkey.equals(lyricLoadedKey) && lyricLines.isEmpty() && now - lastLyricTry > 5000) {
                    lastLyricTry = now;
                    client.fetchLyrics(lid);
                }
            } else {
                lyricWantKey = "";
                lyricLoadedKey = "";
                lyricLines = new ArrayList<>();
            }
        } else {
            haveMedia = false;
            mLyric = "";
            mTitle = "";
            mArtist = "";
            mAlbum = "";
            mSource = "";
            mCoverId = "";
            mLyricId = "";
            lyricWantKey = "";
            lyricLoadedKey = "";
            lyricLines = new ArrayList<>();
            if (coverBmp != null) {
                try { coverBmp.recycle(); } catch (Exception ignored) { }
                coverBmp = null;
            }
            coverWantId = "";
            coverLoadedId = "";
        }

        JSONObject msg = s.optJSONObject("msg");
        if (msg != null) {
            JSONArray arr = msg.optJSONArray("items");
            ArrayList<Msg> list = new ArrayList<>();
            if (arr != null) {
                for (int i = 0; i < arr.length(); i++) {
                    JSONObject o = arr.optJSONObject(i);
                    if (o == null) continue;
                    Msg m = new Msg();
                    m.id = TerminalClient.str(o, "id", "");
                    m.source = TerminalClient.str(o, "source", "");
                    m.time = TerminalClient.str(o, "time", "");
                    m.text = TerminalClient.str(o, "text", "");
                    m.read = o.optBoolean("read", false);
                    m.ts = (long) o.optDouble("ts", 0);
                    list.add(m);
                }
            }
            Collections.sort(list, new Comparator<Msg>() {
                @Override public int compare(Msg a, Msg b) {
                    if (a.ts == b.ts) return 0;
                    return a.ts > b.ts ? -1 : 1;
                }
            });
            msgs = list;
            int cnt = 0;
            for (Msg m : list) if (!m.read) cnt++;
            unread = msg.has("unread") && !msg.isNull("unread") ? msg.optInt("unread", cnt) : cnt;
        } else {
            msgs = new ArrayList<>();
            unread = 0;
        }

        JSONObject pop = s.optJSONObject("popup");
        if (pop == null) {
            havePopup = false;
            pId = null;
            pLocalClosed = false;
        } else {
            String id = TerminalClient.str(pop, "id", "");
            if (pId == null || !pId.equals(id)) {
                pId = id;
                pLocalClosed = false;
                long created = (long) pop.optDouble("created_ms", 0);
                long expires = (long) pop.optDouble("expires_ms", 0);
                long total = expires - created;
                if (total < 2000 || total > 120000) total = 20000;
                pTotalMs = total;
                pSeenAt = now;
            }
            pTag = TerminalClient.str(pop, "tag", "");
            if (pTag.isEmpty()) pTag = TerminalClient.str(pop, "source", "");
            pText = TerminalClient.str(pop, "text", "");
            if (pText.isEmpty()) pText = TerminalClient.str(pop, "title", "");
            havePopup = true;
        }

        JSONObject call = s.optJSONObject("call");
        if (call == null) {
            haveCall = false;
        } else {
            haveCall = true;
            cId = TerminalClient.str(call, "id", "");
            cTag = TerminalClient.str(call, "tag", "");
            if (cTag.isEmpty()) {
                String src = TerminalClient.str(call, "source", "");
                String kind = TerminalClient.str(call, "kind", "");
                String kindTxt = "video".equals(kind) ? "视频通话" : "语音通话";
                cTag = src.isEmpty() ? kindTxt : src + " · " + kindTxt;
            }
            cName = TerminalClient.str(call, "name", "未知来电");
            if (cName.isEmpty()) cName = "未知来电";
            cSub = TerminalClient.str(call, "sub", "");
            cState = TerminalClient.str(call, "state", "ringing");
            if (!cId.equals(lastCallId)) {
                lastCallId = cId;
                callBusyUntil = 0;
            }
        }

        JSONObject ctrl = s.optJSONObject("ctrl");
        if (ctrl != null) {
            haveCtrl = true;
            if (activeSlider == 0 && now >= ctrlOverrideUntil) {
                volume = clamp(ctrl.optInt("volume", volume), 0, 100);
                brightness = clamp(ctrl.optInt("brightness", brightness), 0, 100);
            }
            muted = ctrl.optBoolean("muted", muted);
        }

        JSONArray al = s.optJSONArray("alarms");
        ArrayList<Alrm> nal = new ArrayList<>();
        if (al != null) {
            for (int i = 0; i < al.length(); i++) {
                JSONObject o = al.optJSONObject(i);
                if (o == null) continue;
                Alrm a = new Alrm();
                a.id = TerminalClient.str(o, "id", "");
                a.hour = o.optInt("hour", 0);
                a.minute = o.optInt("minute", 0);
                a.repeat = TerminalClient.str(o, "repeat", "daily");
                a.enabled = o.optBoolean("enabled", true);
                a.label = TerminalClient.str(o, "label", "");
                a.next = TerminalClient.str(o, "next", "");
                nal.add(a);
            }
        }
        alarms = nal;

        JSONObject cd = s.optJSONObject("countdown");
        if (cd != null) {
            cdTotal = cd.optInt("total", 0);
            cdRemain = cd.optInt("remain", 0);
            cdRunning = cd.optBoolean("running", false);
            if (cdTotal != lastServerCdTotal) {
                lastServerCdTotal = cdTotal;
                if (cdTotal > 0) customSec = cdTotal;
            }
        } else {
            cdTotal = 0; cdRemain = 0; cdRunning = false;
        }

        JSONObject tpop = s.optJSONObject("timer_popup");
        if (tpop == null) {
            haveTimerPop = false;
            tpId = "";
            tpClosedId = "";
        } else {
            String tid = TerminalClient.str(tpop, "id", "");
            if (!tid.equals(tpId)) tpClosedId = "";
            tpId = tid;
            tpKind = TerminalClient.str(tpop, "kind", "alarm");
            tpTime = TerminalClient.str(tpop, "time", "");
            tpText = TerminalClient.str(tpop, "text", "");
            tpSnooze = tpop.optBoolean("snooze", false);
            haveTimerPop = true;
            if (tpId.equals(tpClosedId) && now - tpClosedAt > 2500) {
                tpClosedId = "";
            }
        }

        if (lastHistAt == 0 || now - lastHistAt >= 800) {
            lastHistAt = now;
            pushHist(hCpu, haveSys ? (float) cpuPct : 0f);
            pushHist(hGpu, haveSys ? (float) gpuPct : 0f);
            pushHist(hRam, haveSys ? (float) ramPct : 0f);
            pushHist(hUp, haveSys ? (float) (netUp / 1048576.0) : 0f);
            pushHist(hDown, haveSys ? (float) (netDown / 1048576.0) : 0f);
            pushHist(hFps, haveFps && fpsValue >= 0 ? (float) fpsValue : 0f);
        }
        updateSpectrumWant();

        invalidate();
        ensureTicker();
    }

    private static void pushHist(List<Float> list, float v) {
        list.add(v);
        while (list.size() > 60) list.remove(0);
    }

    private void updateSpectrumWant() {
        if (client == null) return;
        client.setSpectrumWanted(detail == DT_MUSIC && haveMedia && mPlaying);
    }

    private void applyApps(int rev, JSONArray pages) {
        ArrayList<ArrayList<Bitmap>> ic = new ArrayList<>();
        ArrayList<ArrayList<String>> nm = new ArrayList<>();
        int n = pages == null ? 0 : pages.length();
        for (int pi = 0; pi < n; pi++) {
            JSONArray pageArr = pages.optJSONArray(pi);
            ArrayList<Bitmap> pIcons = new ArrayList<>();
            ArrayList<String> pNames = new ArrayList<>();
            for (int s = 0; s < 8; s++) {
                JSONObject slot = pageArr != null ? pageArr.optJSONObject(s) : null;
                Bitmap bmp = null;
                String name = "";
                if (slot != null) {
                    name = TerminalClient.str(slot, "name", "");
                    String icon = TerminalClient.str(slot, "icon", "");
                    bmp = decodeIcon(icon);
                }
                pIcons.add(bmp);
                pNames.add(name);
            }
            ic.add(pIcons);
            nm.add(pNames);
        }
        if (ic.isEmpty()) {
            ArrayList<Bitmap> pIcons = new ArrayList<>();
            ArrayList<String> pNames = new ArrayList<>();
            for (int s = 0; s < 8; s++) { pIcons.add(null); pNames.add(""); }
            ic.add(pIcons);
            nm.add(pNames);
        }
        appIcons = ic;
        appNames = nm;
        appsRev = rev;
        appsPageCount = ic.size();
        if (appsCurPage >= appsPageCount) appsCurPage = appsPageCount - 1;
        if (appsCurPage < 0) appsCurPage = 0;
        appsOffset = 0f;
        appsDragging = false;
        invalidate();
    }

    private Bitmap decodeIcon(String data) {
        if (data == null) return null;
        data = data.trim();
        if (data.isEmpty()) return null;
        int comma = data.indexOf(',');
        if (data.startsWith("data:") && comma > 0) data = data.substring(comma + 1);
        try {
            byte[] raw = Base64.decode(data, Base64.DEFAULT);
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inPreferredConfig = Bitmap.Config.ARGB_8888;
            return BitmapFactory.decodeByteArray(raw, 0, raw.length, o);
        } catch (Exception e) {
            return null;
        }
    }

    // ======================================================================
    // photo confirm / upload
    // ======================================================================

    public void showPhotoConfirm(File f) {
        if (f == null || !f.exists() || f.length() == 0) {
            if (cb != null) cb.onToast("拍照文件无效");
            return;
        }
        photoFile = f;
        uploadError = null;
        uploading = false;
        photoBmp = decodeSampled(f, 640);
        BitmapFactory.Options ob = new BitmapFactory.Options();
        ob.inJustDecodeBounds = true;
        BitmapFactory.decodeFile(f.getAbsolutePath(), ob);
        String dim = (ob.outWidth > 0 && ob.outHeight > 0) ? (ob.outWidth + "×" + ob.outHeight) : "?";
        long kb = Math.max(1, f.length() / 1024);
        photoInfo = "原图 " + dim + " · " + kb + " KB";
        confirmOpen = true;
        target = null;
        pressedTarget = null;
        holdBtn = null;
        holdFired = false;
        invalidate();
    }

    private Bitmap decodeSampled(File f, int maxDim) {
        try {
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(f.getAbsolutePath(), o);
            int sample = 1;
            int w = o.outWidth, h = o.outHeight;
            if (w <= 0 || h <= 0) return null;
            while (w / sample > maxDim * 2 || h / sample > maxDim * 2) sample *= 2;
            BitmapFactory.Options o2 = new BitmapFactory.Options();
            o2.inSampleSize = sample;
            o2.inPreferredConfig = Bitmap.Config.ARGB_8888;
            return BitmapFactory.decodeFile(f.getAbsolutePath(), o2);
        } catch (Exception e) {
            return null;
        }
    }

    private void hideConfirm() {
        confirmOpen = false;
        uploading = false;
        uploadError = null;
        photoFile = null;
        photoInfo = "";
        if (photoBmp != null) {
            try { photoBmp.recycle(); } catch (Exception ignored) { }
            photoBmp = null;
        }
        target = null;
        pressedTarget = null;
        invalidate();
    }

    private void startUpload() {
        if (uploading) return;
        if (photoFile == null || !photoFile.exists()) {
            uploadError = "照片文件不存在";
            if (cb != null) cb.onToast("照片文件不存在");
            invalidate();
            return;
        }
        uploading = true;
        uploadError = null;
        invalidate();
        ensureTicker();
        client.upload(photoFile);
    }

    private void cancelConfirm() {
        if (uploading) return;
        if (photoFile != null) photoFile.delete();
        hideConfirm();
    }

    private void handleUploadResult(boolean ok, String msg) {
        if (!uploading) return;
        uploading = false;
        if (ok) {
            if (photoFile != null) photoFile.delete();
            if (cb != null) cb.onToast("已上传");
            hideConfirm();
            page = 0;
        } else {
            uploadError = (msg == null || msg.isEmpty()) ? "上传失败" : msg;
            if (cb != null) cb.onToast("上传失败：" + uploadError);
            invalidate();
        }
    }

    // ======================================================================
    // ticker
    // ======================================================================

    private boolean popupActive() {
        return havePopup && !pLocalClosed && popupRemainMs() > 0;
    }

    private long popupRemainMs() {
        return pTotalMs - (SystemClock.uptimeMillis() - pSeenAt);
    }

    private boolean titleNeedsMarquee() {
        if (!haveMedia) return false;
        String t = "♪ " + mTitle;
        float w = measure(t, 20, true);
        return w > (land ? 260f : 290f);
    }

    private boolean needsTicker() {
        long now = SystemClock.uptimeMillis();
        if (now < appFlashUntil) return true;
        if (popupActive()) return true;
        if (holdBtn != null) return true;
        if (uploading) return true;
        if (online && now - lastStateAt >= 2500) return true;
        if (haveMedia && titleNeedsMarquee()) return true;
        if (detail == DT_MUSIC && haveMedia && mPlaying) return true;
        return false;
    }

    private void ensureTicker() {
        if (!tickerOn && needsTicker()) {
            tickerOn = true;
            handler.postDelayed(ticker, 100);
        }
    }

    /** Short haptic tick: used to confirm every button / tile click. */
    private void haptic() {
        try {
            Vibrator v = (Vibrator) getContext().getSystemService(Context.VIBRATOR_SERVICE);
            if (v != null && v.hasVibrator()) v.vibrate(35);
        } catch (Exception ignored) { }
    }

    // ======================================================================
    // basic drawing helpers
    // ======================================================================

    private static float clampF(float v, float lo, float hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    private static int clamp(int v, int lo, int hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    private void text(Canvas c, String s, float x, float y, float size, int color, boolean bold, int align) {
        if (s == null) s = "";
        tp.setTextSize(size);
        tp.setColor(color);
        tp.setTypeface(bold ? MONOB : MONO);
        tp.setTextAlign(Paint.Align.LEFT);
        float w = tp.measureText(s);
        float dx = align == 1 ? x - w / 2f : (align == 2 ? x - w : x);
        c.drawText(s, dx, y, tp);
    }

    private float measure(String s, float size, boolean bold) {
        if (s == null) return 0f;
        tp.setTextSize(size);
        tp.setTypeface(bold ? MONOB : MONO);
        return tp.measureText(s);
    }

    private String fit(String s, float maxW, float size, boolean bold) {
        if (s == null) return "";
        tp.setTextSize(size);
        tp.setTypeface(bold ? MONOB : MONO);
        if (tp.measureText(s) <= maxW) return s;
        String ell = "…";
        int n = s.length();
        while (n > 0 && tp.measureText(s.substring(0, n) + ell) > maxW) n--;
        return s.substring(0, n) + ell;
    }

    private void marquee(Canvas c, String s, float x, float y, float size, int color, boolean bold, float maxW) {
        if (s == null) s = "";
        tp.setTextSize(size);
        tp.setTypeface(bold ? MONOB : MONO);
        tp.setTextAlign(Paint.Align.LEFT);
        float w = tp.measureText(s);
        if (w <= maxW) {
            tp.setColor(color);
            c.drawText(s, x, y, tp);
            return;
        }
        float gap = 48f;
        float total = w + gap;
        long periodMs = (long) (total / 45f * 1000f);
        if (periodMs < 1000) periodMs = 1000;
        float offset = (SystemClock.uptimeMillis() % periodMs) / 1000f * 45f;
        c.save();
        c.clipRect(x, y - size * 1.25f, x + maxW, y + size * 0.45f);
        tp.setColor(color);
        c.drawText(s, x - offset, y, tp);
        c.drawText(s, x - offset + total, y, tp);
        c.restore();
    }

    private void line(Canvas c, float x0, float y0, float x1, float y1, int color, float width) {
        lp.setStyle(Paint.Style.STROKE);
        lp.setStrokeCap(Paint.Cap.BUTT);
        lp.setStrokeWidth(width);
        lp.setColor(color);
        c.drawLine(x0, y0, x1, y1, lp);
    }

    private void rectFill(Canvas c, float x, float y, float w, float h, int color) {
        fp.setStyle(Paint.Style.FILL);
        fp.setColor(color);
        c.drawRect(x, y, x + w, y + h, fp);
    }

    private void rectStroke(Canvas c, float x, float y, float w, float h, int color, float width) {
        lp.setStyle(Paint.Style.STROKE);
        lp.setStrokeCap(Paint.Cap.BUTT);
        lp.setStrokeWidth(width);
        lp.setColor(color);
        c.drawRect(x, y, x + w, y + h, lp);
    }

    private void dot(Canvas c, float cx, float cy, float r, int color, boolean filled) {
        if (filled) {
            fp.setStyle(Paint.Style.FILL);
            fp.setColor(color);
            c.drawCircle(cx, cy, r, fp);
        } else {
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(1.5f);
            lp.setColor(color);
            c.drawCircle(cx, cy, r, lp);
        }
    }

    private void dim(Canvas c, float alpha) {
        fp.setStyle(Paint.Style.FILL);
        fp.setColor(((int) (alpha * 255)) << 24);
        c.drawRect(0, 0, LW, LH, fp);
    }

    /** 在 (px,py) 处画一个 L 形角标，向内延伸 len。 */
    private void corner(Canvas c, float px, float py, int dx, int dy, float len, int color, float width) {
        line(c, px, py, px + dx * len, py, color, width);
        line(c, px, py, px, py + dy * len, color, width);
    }

    private void windowBase(Canvas c, float x, float y, float w, float h) {
        rectFill(c, x, y, w, h, BG);
        rectStroke(c, x, y, w, h, MID, 2);
        corner(c, x, y, 1, 1, 18, BRIGHT, 3);
        corner(c, x + w, y + h, -1, -1, 18, BRIGHT, 3);
    }

    private void closeBox(Canvas c, RectF r) {
        rectStroke(c, r.left, r.top, r.width(), r.height(), MID, 2);
        float cx = r.centerX(), cy = r.centerY();
        float rr = Math.min(r.width(), r.height()) * 0.22f;
        line(c, cx - rr, cy - rr, cx + rr, cy + rr, BRIGHT, 3);
        line(c, cx - rr, cy + rr, cx + rr, cy - rr, BRIGHT, 3);
    }

    private void drawBlocks(Canvas c, float x, float y, float size, int total, int filled) {
        tp.setTextSize(size);
        tp.setTypeface(MONO);
        float cw = tp.measureText("M");
        float bw = cw * 0.86f;
        float bh = size * 0.80f;
        for (int i = 0; i < total; i++) {
            rectFill(c, x + i * cw, y - bh + 1f, bw, bh, i < filled ? GREEN : DIM);
        }
    }

    /** 长屏放大版电量条：pitch 间距、bw 方块宽、bh 方块高。 */
    private void drawBlocksEx(Canvas c, float x, float y, float pitch, float bw, float bh, int total, int filled) {
        for (int i = 0; i < total; i++) {
            rectFill(c, x + i * pitch, y - bh + 1f, bw, bh, i < filled ? GREEN : DIM);
        }
    }

    // ======================================================================
    // icons (vectors)
    // ======================================================================

    private void tri(Canvas c, float x0, float y0, float x1, float y1, float x2, float y2, int color) {
        Path p = new Path();
        p.moveTo(x0, y0);
        p.lineTo(x1, y1);
        p.lineTo(x2, y2);
        p.close();
        fp.setStyle(Paint.Style.FILL);
        fp.setColor(color);
        c.drawPath(p, fp);
    }

    private void iconPrev(Canvas c, float cx, float cy, int color) {
        tri(c, cx - 8, cy, cx + 5, cy - 8, cx + 5, cy + 8, color);
        rectFill(c, cx + 6, cy - 8, 3, 16, color);
    }

    private void iconNext(Canvas c, float cx, float cy, int color) {
        tri(c, cx + 8, cy, cx - 5, cy - 8, cx - 5, cy + 8, color);
        rectFill(c, cx - 9, cy - 8, 3, 16, color);
    }

    private void iconPause(Canvas c, float cx, float cy, int color) {
        rectFill(c, cx - 7, cy - 7, 5, 14, color);
        rectFill(c, cx + 2, cy - 7, 5, 14, color);
    }

    private void iconPlay(Canvas c, float cx, float cy, int color) {
        tri(c, cx - 6, cy - 8, cx + 8, cy, cx - 6, cy + 8, color);
    }

    private void iconHeart(Canvas c, float cx, float cy, float r, int color, boolean filled) {
        Path p = new Path();
        p.moveTo(cx, cy + r * 0.9f);
        p.cubicTo(cx - r * 1.55f, cy - r * 0.15f, cx - r * 0.95f, cy - r * 1.05f, cx, cy - r * 0.35f);
        p.cubicTo(cx + r * 0.95f, cy - r * 1.05f, cx + r * 1.55f, cy - r * 0.15f, cx, cy + r * 0.9f);
        p.close();
        if (filled) {
            fp.setStyle(Paint.Style.FILL);
            fp.setColor(color);
            c.drawPath(p, fp);
        } else {
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(2f);
            lp.setColor(color);
            c.drawPath(p, lp);
        }
    }

    private void iconCamera(Canvas c, float cx, float cy, float u, int color) {
        float w = 2f;
        rectStroke(c, cx - 0.9f * u, cy - 0.42f * u, 1.8f * u, 1.15f * u, color, w);
        line(c, cx - 0.38f * u, cy - 0.62f * u, cx - 0.25f * u, cy - 0.85f * u, color, w);
        line(c, cx - 0.25f * u, cy - 0.85f * u, cx + 0.25f * u, cy - 0.85f * u, color, w);
        line(c, cx + 0.25f * u, cy - 0.85f * u, cx + 0.38f * u, cy - 0.62f * u, color, w);
        float r = 0.33f * u;
        lp.setStyle(Paint.Style.STROKE);
        lp.setStrokeWidth(w);
        lp.setColor(color);
        c.drawCircle(cx, cy + 0.15f * u, r, lp);
        dot(c, cx + 0.6f * u, cy - 0.15f * u, 0.07f * u, color, true);
    }

    // ======================================================================
    // app grid icons (vector placeholders when /apps has no bitmap)
    // ======================================================================

    private void drawGenericAppIcon(Canvas c, float cx, float cy, int color) {
        rectStroke(c, cx - 24, cy - 22, 48, 44, color, 2);
        line(c, cx - 24, cy - 10, cx + 24, cy - 10, color, 1.5f);
        text(c, ">", cx - 15, cy + 13, 16, color, true, 0);
        rectFill(c, cx + 2, cy + 8, 12, 3, color);
    }

    // ======================================================================
    // boot animation
    // ======================================================================

    private void drawLogo(Canvas c, String s, float cx, float baseline, float size, float gap) {
        int n = s.length();
        float[] w = new float[n];
        float total = 0f;
        for (int i = 0; i < n; i++) {
            w[i] = measure(s.substring(i, i + 1), size, true);
            total += w[i];
            if (i > 0) total += gap;
        }
        float x = cx - total / 2f;
        float top = baseline - size * 1.02f;
        float bottom = baseline + size * 0.16f;
        // shadow
        float cx0 = x;
        for (int i = 0; i < n; i++) {
            c.save();
            c.translate(cx0 + 6f, baseline + 6f);
            c.skew(-0.20f, 0f);
            text(c, s.substring(i, i + 1), 0, 0, size, 0x992EA85C, true, 0);
            c.restore();
            cx0 += w[i] + gap;
        }
        // main glyphs
        cx0 = x;
        for (int i = 0; i < n; i++) {
            c.save();
            c.translate(cx0, baseline);
            c.skew(-0.20f, 0f);
            text(c, s.substring(i, i + 1), 0, 0, size, 0xFF3CFF7E, true, 0);
            c.restore();
            cx0 += w[i] + gap;
        }
        // speed lines on lower part
        c.save();
        c.clipRect(x - size * 0.3f, top, x + total + size * 0.3f, bottom);
        float yb = baseline + size * 0.02f;
        float yt = baseline - size * 0.26f;
        for (float d = x - size; d < x + total + size; d += 13f) {
            float xa = (d - yt) / 0.6f;
            float xb = (d - yb) / 0.6f;
            line(c, xa, yt, xb, yb, BG, 4f);
        }
        c.restore();
    }

    private void drawBootBar(Canvas c, float cx, float y, int total, float prog, float size) {
        tp.setTextSize(size);
        tp.setTypeface(MONO);
        float cw = tp.measureText("M");
        float width = total * cw;
        float x0 = cx - width / 2f - 18f;
        int filled = (int) Math.round(prog * total);
        drawBlocks(c, x0, y, size, total, filled);
        String pct = String.format(Locale.US, "%3d%%", (int) Math.round(prog * 100));
        text(c, pct, x0 + width + 8f, y, size, BRIGHT, false, 0);
    }

    private void drawBoot(Canvas c) {
        long elapsed = SystemClock.uptimeMillis() - bootStart;
        float prog = clampF(elapsed / (float) BOOT_MS, 0f, 1f);
        if (tall) {
            c.save();
            c.translate(LW / 2f, LH / 2f);
            c.scale(BIG_K, BIG_K);
            c.translate(-(land ? 400f : 240f), -(land ? 284f : 524f));
        }
        if (!land) {
            float cx = 240f;
            drawLogo(c, "终端面板", cx, 332f, 74f, 14f);
            float subY = 369f;
            text(c, "T E R M I N A L   P A N E L", cx, subY, 10, BRIGHT, false, 1);
            line(c, cx - 130, subY + 26, cx + 130, subY + 26, MID, 1);
            drawBootBar(c, cx, subY + 70, 24, prog, 15);
            text(c, "正在连接电脑 . . .", cx, subY + 106, 12, MID, false, 1);
            text(c, "v1.8 · 构建 2026-12-16", cx, 774, 9, DIM, false, 1);
        } else {
            float cx = 400f;
            drawLogo(c, "终端面板", cx, 180f, 92f, 17f);
            float subY = 205f;
            text(c, "T E R M I N A L   P A N E L", cx, subY, 11, BRIGHT, false, 1);
            line(c, cx - 150, subY + 26, cx + 150, subY + 26, MID, 1);
            drawBootBar(c, cx, subY + 66, 30, prog, 15);
            text(c, "正在连接电脑 . . .", cx, subY + 102, 12, MID, false, 1);
            text(c, "v1.8 · 构建 2026-12-16", cx, 458, 9, DIM, false, 1);
        }
        if (tall) c.restore();
    }

    // ======================================================================
    // formatting
    // ======================================================================

    private String clockStr() {
        if (clockTime != null && !clockTime.isEmpty()) return clockTime;
        return new SimpleDateFormat("HH:mm", Locale.US).format(new Date());
    }

    private String dateLineStr() {
        String wd = clockWeekday, dt = clockDate;
        if (wd == null || wd.isEmpty()) wd = new SimpleDateFormat("EEE", Locale.US).format(new Date()).toUpperCase(Locale.US);
        if (dt == null || dt.isEmpty()) dt = new SimpleDateFormat("yyyy-MM-dd", Locale.US).format(new Date());
        return wd + " · " + dt;
    }

    private String usbText() {
        return online ? "USB ● ONLINE" : "USB ○ OFFLINE";
    }

    private String speedStr(long v) {
        if (v < 0) v = 0;
        if (v >= 1000000000L) return String.format(Locale.US, "%.1fG/s", v / 1e9);
        if (v >= 1000000L) return String.format(Locale.US, "%.1fM/s", v / 1e6);
        if (v >= 1000L) return String.format(Locale.US, "%.0fK/s", v / 1e3);
        return v + "B/s";
    }

    private String netText() {
        if (!haveSys) return "↑-- ↓--";
        return "↑" + speedStr(netUp) + " ↓" + speedStr(netDown);
    }

    private String cpuVal() {
        return String.format(Locale.US, "%d%%  %d°C  %.1fG", cpuPct, cpuTemp, cpuFreq);
    }

    private String gpuVal() {
        return String.format(Locale.US, "%d%%  %d°C %.1f/%.1fG", gpuPct, gpuTemp, vramUsed, vramTotal);
    }

    private String ramVal() {
        return String.format(Locale.US, "%d%%  %.1f/%.0fG", ramPct, ramUsed, ramTotal);
    }

    private String fpsValStr() {
        return (haveFps && fpsValue >= 0) ? String.valueOf(fpsValue) : "--";
    }

    private String fpsAppStr() {
        return "前台 · " + ((haveFps && fpsApp != null && !fpsApp.isEmpty()) ? fpsApp : "--");
    }

    private String fpsLowAvgStr() {
        if (!haveFps) return "1%LOW --  AVG --";
        return "1%LOW " + (fpsLow >= 0 ? fpsLow : "--") + "  AVG " + (fpsAvg >= 0 ? fpsAvg : "--");
    }

    private String fpsGpuStr() {
        int g = (haveFps && fpsGpu >= 0) ? fpsGpu : (haveSys ? gpuPct : -1);
        return "GPU 占用 " + (g >= 0 ? g + "%" : "--");
    }

    private String fmtDur(long sec) {
        if (sec < 0) sec = 0;
        return (sec / 60) + ":" + String.format(Locale.US, "%02d", sec % 60);
    }

    private String mediaTimeStr() {
        if (!haveMedia) return "0:00 / 0:00";
        return fmtDur(mPos) + " / " + fmtDur(mDur);
    }

    private float mediaFrac() {
        if (!haveMedia || mDur <= 0) return 0f;
        return clampF(mPos / (float) mDur, 0f, 1f);
    }

    /** FPS 区块的前台应用名：短则居中，长则省略并右对齐，避免超出屏幕右缘。 */
    private void drawFpsApp(Canvas c, float cx, float rightX, float maxW, float y, int color) {
        drawFpsApp(c, cx, rightX, maxW, y, color, 15f);
    }

    private void drawFpsApp(Canvas c, float cx, float rightX, float maxW, float y, int color, float size) {
        String s = fpsAppStr();
        tp.setTextSize(size);
        tp.setTypeface(MONO);
        float w = tp.measureText(s);
        if (w <= maxW && cx + w / 2f <= rightX + 1f) {
            text(c, s, cx, y, size, color, false, 1);
        } else {
            text(c, fit(s, maxW, size, false), rightX, y, size, color, false, 2);
        }
    }

    // ======================================================================
    // dashboard
    // ======================================================================

    private void drawMsgBox(Canvas c, float x, float y, float w, float h, int count) {
        drawMsgBoxScaled(c, x, y, w, h, count, 1f);
    }

    private void drawMsgBoxScaled(Canvas c, float x, float y, float w, float h, int count, float k) {
        rectStroke(c, x, y, w, h, LINE, 1);
        corner(c, x, y, 1, 1, 12 * k, MID, 2);
        text(c, "MSG", x + 8 * k, y + 16 * k, 8 * k, DIM, false, 0);
        float cx = x + w / 2f, cy = y + h / 2f - 8f * k;
        float ex0 = cx - 14 * k, ex1 = cx + 14 * k, ey0 = cy - 8 * k;
        rectStroke(c, ex0, ey0, 28 * k, 14 * k, GREEN, 1);
        line(c, ex0, ey0, cx, cy, GREEN, 1);
        line(c, ex1, ey0, cx, cy, GREEN, 1);
        text(c, "信息", cx, y + h - 10 * k, 10 * k, MID, false, 1);
        if (count > 0) {
            float bx = x + w - 10 * k, by = y + 10 * k, r = 8 * k;
            dot(c, bx, by, r, GREEN, true);
            String s = count > 99 ? "99+" : String.valueOf(count);
            text(c, s, bx, by + (s.length() > 2 ? 3 * k : 4 * k),
                    (s.length() > 2 ? 7 : (s.length() > 1 ? 9 : 11)) * k, BG, true, 1);
        }
    }

    private void drawCamButton(Canvas c, float x, float y, float w, float h, boolean pressed, boolean withLabel) {
        drawCamButtonEx(c, x, y, w, h, pressed, withLabel, 1f);
    }

    private void drawCamButtonEx(Canvas c, float x, float y, float w, float h, boolean pressed, boolean withLabel, float k) {
        if (pressed) rectFill(c, x, y, w, h, 0x1F56FF8A);
        rectStroke(c, x, y, w, h, pressed ? BRIGHT : LINE, 1);
        corner(c, x, y, 1, 1, 10 * k, MID, 2);
        float cx = x + w / 2f;
        float cy = y + h / 2f - (withLabel ? 6f * k : 0f);
        iconCamera(c, cx, cy, (withLabel ? 15f : 11f) * k, GREEN);
        if (withLabel) text(c, "CAM", cx, y + h - 8 * k, 8 * k, MID, false, 1);
    }

    private void drawCtlBox(Canvas c, float x, float y, float w, float h, int color, boolean pressed) {
        if (pressed) rectFill(c, x, y, w, h, 0x1F56FF8A);
        rectStroke(c, x, y, w, h, pressed ? BRIGHT : color, 1);
    }

    private void drawSwitch(Canvas c, float x, float y, float w, float h, boolean leftActive, float labelSize, boolean pressed) {
        rectStroke(c, x, y, w, h, MID, 1);
        corner(c, x, y, 1, 1, 12, BRIGHT, 2);
        corner(c, x + w, y + h, -1, -1, 12, BRIGHT, 2);
        corner(c, x + w, y, -1, 1, 12, BRIGHT, 2);
        corner(c, x, y + h, 1, -1, 12, BRIGHT, 2);
        float pad = 4, gap = 2;
        float segW = (w - pad * 2 - gap) / 2f;
        float sh = h - pad * 2;
        String[] names = {"信息", "快捷"};
        for (int i = 0; i < 2; i++) {
            float sx = x + pad + i * (segW + gap);
            boolean active = (i == 0) == leftActive;
            if (active) {
                rectFill(c, sx, y + pad, segW, sh, pressed ? BRIGHT : GREEN);
                text(c, names[i], sx + segW / 2f, y + pad + sh / 2f + labelSize * 0.36f, labelSize, BG, true, 1);
            } else {
                text(c, names[i], sx + segW / 2f, y + pad + sh / 2f + labelSize * 0.36f, labelSize, MID, false, 1);
            }
        }
    }

    private void drawCtrlButton(Canvas c, float x, float y, float w, float h, float labelSize, boolean pressed) {
        if (pressed) rectFill(c, x, y, w, h, 0x1F56FF8A);
        rectStroke(c, x, y, w, h, pressed ? BRIGHT : MID, 1);
        corner(c, x, y, 1, 1, 12, BRIGHT, 2);
        corner(c, x + w, y + h, -1, -1, 12, BRIGHT, 2);
        corner(c, x + w, y, -1, 1, 12, BRIGHT, 2);
        corner(c, x, y + h, 1, -1, 12, BRIGHT, 2);
        text(c, "调节", x + w / 2f, y + h / 2f + 4, labelSize, BRIGHT, true, 1);
        text(c, "CTRL", x + w / 2f, y + h - 8, 8, MID, false, 1);
    }

    private void drawSysRows(Canvas c, float labelX, float blocksX, float valX, float y0, float step) {
        String[] names = {"CPU", "GPU", "RAM"};
        int[] pcts = {cpuPct, gpuPct, ramPct};
        String[] vals = {cpuVal(), gpuVal(), ramVal()};
        for (int i = 0; i < 3; i++) {
            float y = y0 + i * step;
            text(c, names[i], labelX, y, 15, BRIGHT, true, 0);
            int filled = haveSys ? (int) Math.round(pcts[i] * 16 / 100.0) : 0;
            drawBlocks(c, blocksX, y, 13, 16, filled);
            text(c, haveSys ? vals[i] : "--", valX, y, 12, GREEN, false, 1);
        }
    }

    private void drawDashboard(Canvas c) {
        if (land) {
            if (tall) drawDashLandBig(c);
            else drawDashLand(c);
        } else {
            if (tall) drawDashPortBig(c);
            else drawDashPort(c);
        }
    }

    // ---------------- 长屏(tall)布局几何：绘制与触摸共用 ----------------
    private float pBigG() { return (LH - 814f) / 5f; }
    private float pBigY1() { return 207f + pBigG(); }
    private float pBigY2() { return 392f + 2f * pBigG(); }
    private float pBigY3() { return 492f + 3f * pBigG(); }
    private float pBigY4() { return 570f + 4f * pBigG(); }
    private float pBigCy() { return pBigY4() + 64f; }
    private float pBigBtnY() { return LH - 120f; }

    private float lBigR() { return LW - 24f; }
    private float lBigSplit() { return LW / 2f; }
    private float lBigLC() { return LW / 2f - 24f; }
    private float lBigRX0() { return LW / 2f + 24f; }
    private float lBigCamX() { return lBigR() - 190f; }

    /** 长屏竖屏主仪表：整体放大排版，多出的高度均分到 5 个分区间隔。 */
    private void drawDashPortBig(Canvas c) {
        float L = 14f, R = 466f;
        float y1 = pBigY1(), y2 = pBigY2(), y3 = pBigY3(), y4 = pBigY4(), cy = pBigCy();
        String pt = pressedTarget;

        // 顶部贴顶
        text(c, "▸ 终端面板", L, 32f, 16f, BRIGHT, true, 0);
        text(c, usbText(), R, 32f, 13f, online ? MID : DIM, false, 2);
        line(c, L, 46f, R, 46f, LINE, 1);
        text(c, clockStr(), L, 136f, 80f, GREEN, true, 0);
        text(c, dateLineStr(), L, 170f, 17f, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", R, 170f, 17f, BRIGHT, false, 2);
        drawCamButtonEx(c, 252f, 52f, 100f, 78f, "db_cam".equals(pt), true, 1.2f);
        drawMsgBoxScaled(c, 356f, 49f, 110f, 81f, unread, 1.2f);
        line(c, L, 194f, R, 194f, LINE, 1);

        // SYSTEM
        text(c, netText(), 398f, y1 + 8f, 14f, GREEN, false, 1);
        text(c, "// SYSTEM ▸", L, y1, 13f, MID, false, 0);
        String[] names = {"CPU", "GPU", "RAM"};
        int[] pcts = {cpuPct, gpuPct, ramPct};
        String[] vals = {cpuVal(), gpuVal(), ramVal()};
        for (int i = 0; i < 3; i++) {
            float y = y1 + 42f + i * 42f;
            text(c, names[i], L, y, 18f, BRIGHT, true, 0);
            int filled = haveSys ? (int) Math.round(pcts[i] * 16 / 100.0) : 0;
            drawBlocksEx(c, L + 58f, y, 11f, 9f, 13.5f, 16, filled);
            text(c, haveSys ? vals[i] : "--", 386f, y, 14f, GREEN, false, 1);
        }
        line(c, L, y1 + 170f, R, y1 + 170f, LINE, 1);

        // FPS
        text(c, "FPS ▸", L, y2, 15.5f, MID, false, 0);
        text(c, fpsValStr(), L, y2 + 62f, 55f, GREEN, true, 0);
        text(c, "fps", L + 136f, y2 + 62f, 15.5f, MID, false, 0);
        drawFpsApp(c, 386f, R, 180f, y2 + 22f, BRIGHT, 18f);
        text(c, fpsLowAvgStr(), 386f, y2 + 46f, 13f, MID, false, 1);
        text(c, fpsGpuStr(), 386f, y2 + 68f, 13f, MID, false, 1);
        line(c, L, y2 + 88f, R, y2 + 88f, LINE, 1);

        // NOW PLAYING
        text(c, "// NOW PLAYING ▸", L, y3, 13f, MID, false, 0);
        String lyric = haveMedia ? mLyric : "";
        float lyricW = 0;
        if (!lyric.isEmpty()) {
            String lf = fit(lyric, 250f, 14f, false);
            lyricW = measure(lf, 14f, false);
            text(c, lf, R, y3 + 34f, 14.4f, MID, false, 2);
        }
        float titleMaxW = (R - L) - (lyricW > 0 ? lyricW + 14f : 0f);
        String title = "♪ " + (haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放");
        marquee(c, title, L, y3 + 36f, 24f, BRIGHT, true, titleMaxW);
        text(c, haveMedia && !mArtist.isEmpty() ? mArtist : "--", L, y3 + 66f, 16f, MID, false, 0);
        text(c, mediaTimeStr(), R, y3 + 66f, 14.4f, MID, false, 2);

        // 进度条 + 播放控制
        float px0 = L + 60f, px1 = R - 60f, py = y4;
        line(c, px0, py, px1, py, DIM, 2);
        float frac = mediaFrac();
        float kx = px0 + frac * (px1 - px0);
        line(c, px0, py, kx, py, GREEN, 2);
        dot(c, kx, py, 4.5f, GREEN, true);

        drawCtlBox(c, 136f, cy - 24f, 62f, 48f, LINE, "db_prev".equals(pt));
        iconPrev(c, 167f, cy, BRIGHT);
        drawCtlBox(c, 206f, cy - 24f, 62f, 48f, LINE, "db_toggle".equals(pt));
        if (haveMedia && mPlaying) iconPause(c, 237f, cy, GREEN);
        else iconPlay(c, 237f, cy, GREEN);
        drawCtlBox(c, 276f, cy - 24f, 62f, 48f, LINE, "db_next".equals(pt));
        iconNext(c, 307f, cy, BRIGHT);
        drawCtlBox(c, 388f, cy - 24f, 66f, 48f, MID, "db_like".equals(pt));
        iconHeart(c, 421f, cy, 13f, GREEN, haveMedia && mLiked);
        text(c, "FAV", 421f, cy + 46f, 11f, MID, false, 1);

        // 底部按钮贴底
        float by = pBigBtnY();
        drawCtrlButton(c, 14f, by, 170f, 64f, 17f, "db_ctrl".equals(pt));
        drawSwitch(c, 296f, by, 170f, 64f, true, 16f, "db_switch".equals(pt));
    }

    /** 长屏横屏主仪表：整体放大排版，左右两栏向两侧展开。 */
    private void drawDashLandBig(Canvas c) {
        float L = 24f, R = lBigR(), split = lBigSplit(), LC = lBigLC(), RX0 = lBigRX0();
        float valX = R - 76f;
        String pt = pressedTarget;

        text(c, "▸ 终端面板", L, 32f, 16f, BRIGHT, true, 0);
        text(c, usbText(), R, 32f, 13f, online ? MID : DIM, false, 2);
        line(c, L, 46f, R, 46f, LINE, 1);
        text(c, clockStr(), L, 150f, 96f, GREEN, true, 0);
        text(c, dateLineStr(), L, 182f, 16.5f, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", LC, 182f, 16.5f, BRIGHT, false, 2);
        drawCamButtonEx(c, lBigCamX(), 2f, 86f, 42f, "db_cam".equals(pt), false, 1.2f);
        drawMsgBoxScaled(c, LC - 110f, 48f, 110f, 81f, unread, 1.2f);

        // 左栏：正在播放
        line(c, L, 200f, LC, 200f, LINE, 1);
        text(c, "// NOW PLAYING ▸", L, 224f, 13f, MID, false, 0);
        String lyric = haveMedia ? mLyric : "";
        float lyricW = 0;
        if (!lyric.isEmpty()) {
            String lf = fit(lyric, 220f, 14f, false);
            lyricW = measure(lf, 14f, false);
            text(c, lf, LC, 258f, 14.4f, MID, false, 2);
        }
        float titleMaxW = (LC - L) - (lyricW > 0 ? lyricW + 14f : 0f);
        String title = "♪ " + (haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放");
        marquee(c, title, L, 260f, 24f, BRIGHT, true, titleMaxW);
        text(c, haveMedia && !mArtist.isEmpty() ? mArtist : "--", L, 290f, 16f, MID, false, 0);
        text(c, mediaTimeStr(), LC, 290f, 14.4f, MID, false, 2);

        float px0 = L + 40f, px1 = LC - 40f, py = 322f;
        line(c, px0, py, px1, py, DIM, 2);
        float frac = mediaFrac();
        float kx = px0 + frac * (px1 - px0);
        line(c, px0, py, kx, py, GREEN, 2);
        dot(c, kx, py, 4.5f, GREEN, true);

        float cy = 374f;
        drawCtlBox(c, 24f, cy - 24f, 62f, 48f, LINE, "db_prev".equals(pt));
        iconPrev(c, 55f, cy, BRIGHT);
        drawCtlBox(c, 94f, cy - 24f, 62f, 48f, LINE, "db_toggle".equals(pt));
        if (haveMedia && mPlaying) iconPause(c, 125f, cy, GREEN);
        else iconPlay(c, 125f, cy, GREEN);
        drawCtlBox(c, 164f, cy - 24f, 62f, 48f, LINE, "db_next".equals(pt));
        iconNext(c, 195f, cy, BRIGHT);
        drawCtlBox(c, 446f, cy - 24f, 66f, 48f, MID, "db_like".equals(pt));
        iconHeart(c, 479f, cy, 13f, GREEN, haveMedia && mLiked);
        text(c, "FAV", 479f, cy + 46f, 11f, MID, false, 1);

        // 分隔线 + 右栏：系统 + FPS
        line(c, split, 58f, split, 396f, LINE, 1);
        text(c, "// SYSTEM ▸", RX0, 80f, 13.5f, MID, false, 0);
        text(c, netText(), valX, 88f, 14f, GREEN, false, 1);
        String[] names = {"CPU", "GPU", "RAM"};
        int[] pcts = {cpuPct, gpuPct, ramPct};
        String[] vals = {cpuVal(), gpuVal(), ramVal()};
        for (int i = 0; i < 3; i++) {
            float y = 116f + i * 42f;
            text(c, names[i], RX0, y, 18f, BRIGHT, true, 0);
            int filled = haveSys ? (int) Math.round(pcts[i] * 16 / 100.0) : 0;
            drawBlocksEx(c, RX0 + 62f, y, 11f, 9f, 13.5f, 16, filled);
            text(c, haveSys ? vals[i] : "--", valX, y, 14f, GREEN, false, 1);
        }
        line(c, RX0, 226f, R, 226f, LINE, 1);

        text(c, "FPS ▸", RX0, 252f, 15.5f, MID, false, 0);
        text(c, fpsValStr(), RX0, 314f, 55f, GREEN, true, 0);
        text(c, "fps", RX0 + 136f, 314f, 15.5f, MID, false, 0);
        drawFpsApp(c, valX, R, 236f, 274f, BRIGHT, 18f);
        text(c, fpsLowAvgStr(), valX, 298f, 13f, MID, false, 1);
        text(c, fpsGpuStr(), valX, 320f, 13f, MID, false, 1);

        // 底部按钮：左右贴边
        drawCtrlButton(c, 24f, 406f, 170f, 52f, 15f, "db_ctrl".equals(pt));
        drawSwitch(c, R - 170f, 406f, 170f, 52f, true, 14f, "db_switch".equals(pt));
    }

    private void drawDashPort(Canvas c) {
        float L = 20, R = 460;
        String pt = pressedTarget;
        text(c, "▸ 终端面板", L, 30, 13, BRIGHT, true, 0);
        text(c, usbText(), R, 30, 11, online ? MID : DIM, false, 2);
        line(c, L, 42, R, 42, LINE, 1);

        text(c, clockStr(), L, 128, 78, GREEN, true, 0);
        text(c, dateLineStr(), L, 158, 14, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", R, 158, 14, BRIGHT, false, 2);

        drawMsgBox(c, 360, 54, 100, 72, unread);
        drawCamButton(c, 264, 56, 92, 68, "db_cam".equals(pt), true);

        text(c, netText(), 400, 214, 12, GREEN, false, 1);
        line(c, L, 184, R, 184, LINE, 1);

        text(c, "// SYSTEM ▸", L, 206, 11, MID, false, 0);
        drawSysRows(c, L, L + 46, 400, 243, 36);
        line(c, L, 336, R, 336, LINE, 1);

        text(c, "FPS ▸", L, 362, 13, MID, false, 0);
        text(c, fpsValStr(), L, 418, 46, GREEN, true, 0);
        text(c, "fps", L + 118, 418, 13, MID, false, 0);
        drawFpsApp(c, 400, R, 150, 384, BRIGHT);
        text(c, fpsLowAvgStr(), 400, 408, 11, MID, false, 1);
        text(c, fpsGpuStr(), 400, 428, 11, MID, false, 1);
        line(c, L, 448, R, 448, LINE, 1);

        text(c, "// NOW PLAYING ▸", L, 474, 11, MID, false, 0);
        String lyric = haveMedia ? mLyric : "";
        float lyricW = 0;
        if (!lyric.isEmpty()) {
            String lf = fit(lyric, 220f, 12, false);
            lyricW = measure(lf, 12, false);
            text(c, lf, R, 503, 12, MID, false, 2);
        }
        float titleMaxW = (R - L) - (lyricW > 0 ? lyricW + 16f : 0f);
        String title = "♪ " + (haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放");
        marquee(c, title, L, 504, 20, BRIGHT, true, titleMaxW);
        text(c, haveMedia && !mArtist.isEmpty() ? mArtist : "--", L, 530, 13, MID, false, 0);
        text(c, mediaTimeStr(), R, 530, 12, MID, false, 2);

        float px0 = L + 52, px1 = R - 52, py = 560;
        line(c, px0, py, px1, py, DIM, 2);
        float frac = mediaFrac();
        float kx = px0 + frac * (px1 - px0);
        line(c, px0, py, kx, py, GREEN, 2);
        dot(c, kx, py, 4, GREEN, true);

        float cy = 616;
        drawCtlBox(c, 152, cy - 20, 52, 40, LINE, "db_prev".equals(pt));
        iconPrev(c, 178, cy, BRIGHT);
        drawCtlBox(c, 214, cy - 20, 52, 40, LINE, "db_toggle".equals(pt));
        if (haveMedia && mPlaying) iconPause(c, 240, cy, GREEN);
        else iconPlay(c, 240, cy, GREEN);
        drawCtlBox(c, 276, cy - 20, 52, 40, LINE, "db_next".equals(pt));
        iconNext(c, 302, cy, BRIGHT);
        drawCtlBox(c, 398, cy - 20, 52, 40, MID, "db_like".equals(pt));
        iconHeart(c, 424, cy, 11, GREEN, haveMedia && mLiked);
        text(c, "FAV", 424, cy + 38, 9, MID, false, 1);

        drawCtrlButton(c, 20, 676, 150, 54, 14, "db_ctrl".equals(pt));
        drawSwitch(c, 310, 676, 150, 54, true, 13, "db_switch".equals(pt));
    }

    private void drawDashLand(Canvas c) {
        float L = 24, R = 776;
        String pt = pressedTarget;
        text(c, "▸ 终端面板", L, 30, 14, BRIGHT, true, 0);
        text(c, usbText(), R, 30, 11, online ? MID : DIM, false, 2);
        line(c, L, 42, R, 42, LINE, 1);

        text(c, clockStr(), 24, 152, 88, GREEN, true, 0);
        text(c, dateLineStr(), 24, 184, 14, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", 376, 184, 14, BRIGHT, false, 2);
        drawMsgBox(c, 288, 50, 88, 72, unread);
        drawCamButton(c, 612, 4, 60, 40, "db_cam".equals(pt), false);

        line(c, 24, 206, 376, 206, LINE, 1);
        text(c, "// NOW PLAYING ▸", 24, 232, 11, MID, false, 0);
        String lyric = haveMedia ? mLyric : "";
        float lyricW = 0;
        if (!lyric.isEmpty()) {
            String lf = fit(lyric, 180f, 12, false);
            lyricW = measure(lf, 12, false);
            text(c, lf, 376, 265, 12, MID, false, 2);
        }
        float titleMaxW = (376 - 24) - (lyricW > 0 ? lyricW + 16f : 0f);
        String title = "♪ " + (haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放");
        marquee(c, title, 24, 266, 20, BRIGHT, true, titleMaxW);
        text(c, haveMedia && !mArtist.isEmpty() ? mArtist : "--", 24, 292, 13, MID, false, 0);
        text(c, mediaTimeStr(), 376, 292, 12, MID, false, 2);

        line(c, 24, 320, 376, 320, DIM, 2);
        float frac = mediaFrac();
        float kx = 24 + frac * 352;
        line(c, 24, 320, kx, 320, GREEN, 2);
        dot(c, kx, 320, 4, GREEN, true);

        float cy = 372;
        drawCtlBox(c, 24, cy - 19, 48, 38, LINE, "db_prev".equals(pt));
        iconPrev(c, 48, cy, BRIGHT);
        drawCtlBox(c, 80, cy - 19, 48, 38, LINE, "db_toggle".equals(pt));
        if (haveMedia && mPlaying) iconPause(c, 104, cy, GREEN);
        else iconPlay(c, 104, cy, GREEN);
        drawCtlBox(c, 136, cy - 19, 48, 38, LINE, "db_next".equals(pt));
        iconNext(c, 160, cy, BRIGHT);
        drawCtlBox(c, 328, cy - 19, 48, 38, MID, "db_like".equals(pt));
        iconHeart(c, 352, cy, 11, GREEN, haveMedia && mLiked);
        text(c, "FAV", 352, cy + 36, 9, MID, false, 1);

        line(c, 400, 58, 400, 420, LINE, 1);

        float RX0 = 420, RX1 = 776;
        text(c, "// SYSTEM ▸", RX0, 76, 11, MID, false, 0);
        text(c, netText(), 716, 84, 12, GREEN, false, 1);
        drawSysRows(c, RX0, RX0 + 50, 716, 110, 36);
        line(c, RX0, 220, RX1, 220, LINE, 1);

        text(c, "FPS ▸", RX0, 246, 13, MID, false, 0);
        text(c, fpsValStr(), RX0, 302, 46, GREEN, true, 0);
        text(c, "fps", RX0 + 118, 302, 13, MID, false, 0);
        drawFpsApp(c, 716, RX1, 210, 268, BRIGHT);
        text(c, fpsLowAvgStr(), 716, 292, 11, MID, false, 1);
        text(c, fpsGpuStr(), 716, 312, 11, MID, false, 1);

        drawCtrlButton(c, 24, 400, 146, 46, 12, "db_ctrl".equals(pt));
        drawSwitch(c, 630, 400, 146, 46, true, 12, "db_switch".equals(pt));
    }

    // ======================================================================
    // quick apps page
    // ======================================================================

    private RectF appCell(int slot) {
        float tw, th, gx, gy, x0, y0;
        int col, row;
        if (land && tall) {
            tw = (LW - 48f - 36f) / 4f;
            th = 135f;
            gx = 12f; gy = 14f; x0 = 24f; y0 = 96f;
            col = slot % 4; row = slot / 4;
        } else if (land) {
            tw = 178; th = 150; gx = 12; gy = 10; x0 = 24; y0 = 82;
            col = slot % 4; row = slot / 4;
        } else if (tall) {
            tw = (LW - 28f - 12f) / 2f;
            gx = 12f; gy = 14f; x0 = 14f; y0 = 96f;
            float bottom = LH - 124f;
            th = (bottom - y0 - 3f * gy) / 4f;
            col = slot % 2; row = slot / 2;
        } else {
            tw = 214; th = 132; gx = 12; gy = 14; x0 = 20; y0 = 96;
            col = slot % 2; row = slot / 2;
        }
        float x = x0 + col * (tw + gx);
        float y = y0 + row * (th + gy);
        return new RectF(x, y, x + tw, y + th);
    }

    private void drawAppDots(Canvas c, float R, float y) {
        int n = appsPageCount;
        for (int i = 0; i < n; i++) {
            float cx = R - (n - 1 - i) * 16f;
            if (cx < 100) break;
            dot(c, cx, y, 4, i == appsCurPage ? GREEN : MID, i == appsCurPage);
        }
    }

    private void drawAppGrid(Canvas c, int pageIdx) {
        ArrayList<Bitmap> icons = pageIdx < appIcons.size() ? appIcons.get(pageIdx) : null;
        ArrayList<String> names = pageIdx < appNames.size() ? appNames.get(pageIdx) : null;
        long now = SystemClock.uptimeMillis();
        for (int s = 0; s < 8; s++) {
            RectF r = appCell(s);
            float x = r.left, y = r.top, tw = r.width(), th = r.height();
            boolean pressed = (pageIdx == appsCurPage && s == appPressSlot);
            boolean flash = (pageIdx == appFlashPage && s == appFlashSlot && now < appFlashUntil);
            rectStroke(c, x, y, tw, th, LINE, 1);
            corner(c, x, y, 1, 1, 14, MID, 2);
            float numSize = tall ? 14.5f : 12f;
            text(c, "0" + (s + 1), x + 14 * (tall ? 1.2f : 1f), y + 28 * (tall ? 1.15f : 1f), numSize, DIM, true, 0);
            text(c, "▸", x + tw - 12 * (tall ? 1.2f : 1f), y + 28 * (tall ? 1.15f : 1f), numSize, MID, false, 2);
            Bitmap bmp = (icons != null && s < icons.size()) ? icons.get(s) : null;
            String name = (names != null && s < names.size()) ? names.get(s) : "";
            float cx = x + tw / 2f;
            float cy = y + th * 0.54f;
            if (bmp != null) {
                float sz = land ? 84f : 80f;
                if (tall) sz = land ? 88f : Math.min(110f, th * 0.52f);
                c.drawBitmap(bmp, null, new RectF(cx - sz / 2, cy - sz / 2, cx + sz / 2, cy + sz / 2), bp);
            } else if (name != null && !name.isEmpty()) {
                drawGenericAppIcon(c, cx, cy, GREEN);
            } else {
                text(c, "+", cx, cy + 8, tall ? 26f : 22f, DIM, false, 1);
            }
            // press / click feedback: CRT-like green glow around the tile
            if (pressed) {
                rectFill(c, x, y, tw, th, 0x2656FF8A);
                rectStroke(c, x, y, tw, th, GREEN, 2);
                corner(c, x, y, 1, 1, 14, BRIGHT, 3);
                corner(c, x + tw, y + th, -1, -1, 14, BRIGHT, 3);
            }
            if (flash) {
                float k = clampF((appFlashUntil - now) / 360f, 0f, 1f);
                int fill = ((int) (0x30 * k) << 24) | (GREEN & 0x00FFFFFF);
                rectFill(c, x, y, tw, th, fill);
                for (int g = 3; g >= 1; g--) {
                    int a = (int) (90 * k / g);
                    int col = (a << 24) | (GREEN & 0x00FFFFFF);
                    float pad = g * 2.5f;
                    rectStroke(c, x - pad, y - pad, tw + pad * 2, th + pad * 2, col, 2f);
                }
                rectStroke(c, x, y, tw, th, GREEN, 2);
            }
        }
    }

    private void drawApps(Canvas c) {
        String pt = pressedTarget;
        if (land && tall) {
            float R = LW - 24f;
            text(c, "▸ 终端面板", 24, 32, 16, BRIGHT, true, 0);
            text(c, clockStr(), R, 32, 13, MID, false, 2);
            line(c, 24, 46, R, 46, LINE, 1);
            text(c, "// QUICK LAUNCH", 24, 74, 13, MID, false, 0);
            drawCamButtonEx(c, lBigCamX(), 2f, 86f, 42f, "apps_cam".equals(pt), false, 1.2f);
            drawAppDots(c, R, 70);
            c.save();
            c.clipRect(0, 86, LW, 396);
            for (int p = appsCurPage - 1; p <= appsCurPage + 1; p++) {
                if (p < 0 || p >= appsPageCount) continue;
                c.save();
                c.translate(appsOffset + (p - appsCurPage) * LW, 0);
                drawAppGrid(c, p);
                c.restore();
            }
            c.restore();
            drawSwitch(c, R - 170f, 406f, 170f, 52f, false, 14f, "apps_switch".equals(pt));
        } else if (tall) {
            float R = 466f;
            text(c, "▸ 终端面板", 14, 32, 16, BRIGHT, true, 0);
            text(c, clockStr(), R, 32, 13, MID, false, 2);
            line(c, 14, 46, R, 46, LINE, 1);
            text(c, "// QUICK LAUNCH", 14, 74, 13, MID, false, 0);
            drawAppDots(c, R, 70);
            c.save();
            c.clipRect(0, 86, LW, LH - 124);
            for (int p = appsCurPage - 1; p <= appsCurPage + 1; p++) {
                if (p < 0 || p >= appsPageCount) continue;
                c.save();
                c.translate(appsOffset + (p - appsCurPage) * LW, 0);
                drawAppGrid(c, p);
                c.restore();
            }
            c.restore();
            drawSwitch(c, 296f, LH - 120f, 170f, 64f, false, 16f, "apps_switch".equals(pt));
        } else if (land) {
            text(c, "▸ 终端面板", 24, 30, 14, BRIGHT, true, 0);
            text(c, clockStr(), 776, 30, 12, MID, false, 2);
            line(c, 24, 42, 776, 42, LINE, 1);
            text(c, "// QUICK LAUNCH", 24, 66, 11, MID, false, 0);
            drawCamButton(c, 612, 4, 60, 40, "apps_cam".equals(pt), false);
            drawAppDots(c, 776, 62);
            c.save();
            c.clipRect(0, 74, LW, 396);
            for (int p = appsCurPage - 1; p <= appsCurPage + 1; p++) {
                if (p < 0 || p >= appsPageCount) continue;
                c.save();
                c.translate(appsOffset + (p - appsCurPage) * LW, 0);
                drawAppGrid(c, p);
                c.restore();
            }
            c.restore();
            drawSwitch(c, 630, 404, 146, 46, false, 12, "apps_switch".equals(pt));
        } else {
            text(c, "▸ 终端面板", 20, 30, 13, BRIGHT, true, 0);
            text(c, clockStr(), 460, 30, 12, MID, false, 2);
            line(c, 20, 42, 460, 42, LINE, 1);
            text(c, "// QUICK LAUNCH", 20, 72, 11, MID, false, 0);
            drawAppDots(c, 460, 68);
            c.save();
            c.clipRect(0, 86, LW, 670);
            for (int p = appsCurPage - 1; p <= appsCurPage + 1; p++) {
                if (p < 0 || p >= appsPageCount) continue;
                c.save();
                c.translate(appsOffset + (p - appsCurPage) * LW, 0);
                drawAppGrid(c, p);
                c.restore();
            }
            c.restore();
            drawSwitch(c, 310, 676, 150, 54, false, 13, "apps_switch".equals(pt));
        }
    }

    // ======================================================================
    // geometry
    // ======================================================================

    private RectF winRect() {
        return land ? new RectF(55, 36, 745, 444) : new RectF(33, 61, 447, 739);
    }

    private RectF expand(RectF r, float pad) {
        return new RectF(r.left - pad, r.top - pad, r.right + pad, r.bottom + pad);
    }

    // ---- dashboard hit areas ----
    private RectF dbMsgRect() {
        if (!land && tall) return new RectF(354, 47, 468, 132);
        if (land && tall) return new RectF(lBigLC() - 114, 44, lBigLC() + 4, 133);
        return land ? new RectF(288, 50, 376, 122) : new RectF(360, 54, 460, 126);
    }
    private RectF dbCamRect() {
        if (!land && tall) return new RectF(250, 50, 356, 132);
        if (land && tall) return new RectF(lBigCamX() - 4, 0, lBigCamX() + 90, 46);
        return land ? new RectF(590, 0, 686, 72) : new RectF(262, 54, 358, 126);
    }
    private RectF dbPrevRect() {
        if (!land && tall) { float cy = pBigCy(); return new RectF(132, cy - 28, 202, cy + 28); }
        if (land && tall) return new RectF(20, 346, 90, 402);
        return land ? new RectF(20, 340, 76, 398) : new RectF(148, 580, 208, 652);
    }
    private RectF dbToggleRect() {
        if (!land && tall) { float cy = pBigCy(); return new RectF(202, cy - 28, 272, cy + 28); }
        if (land && tall) return new RectF(90, 346, 160, 402);
        return land ? new RectF(76, 340, 132, 398) : new RectF(210, 580, 270, 652);
    }
    private RectF dbNextRect() {
        if (!land && tall) { float cy = pBigCy(); return new RectF(272, cy - 28, 342, cy + 28); }
        if (land && tall) return new RectF(160, 346, 230, 402);
        return land ? new RectF(132, 340, 188, 398) : new RectF(272, 580, 332, 652);
    }
    private RectF dbFavRect() {
        if (!land && tall) { float cy = pBigCy(); return new RectF(384, cy - 28, 458, cy + 30); }
        if (land && tall) return new RectF(440, 346, 516, 402);
        return land ? new RectF(324, 340, 380, 398) : new RectF(394, 580, 454, 652);
    }
    private RectF dbCtrlRect() {
        if (!land && tall) return new RectF(10, LH - 124, 190, LH);
        if (land && tall) return new RectF(20, 400, 198, 462);
        return land ? new RectF(18, 398, 176, 478) : new RectF(16, 668, 180, 800);
    }
    private RectF dbSwitchRect() {
        if (!land && tall) return new RectF(292, LH - 124, 470, LH);
        if (land && tall) return new RectF(LW - 194, 400, LW - 20, 462);
        return land ? new RectF(624, 398, 782, 478) : new RectF(306, 668, 464, 800);
    }
    // ---- dashboard detail-page entry regions (whole section is clickable) ----
    private RectF dbTimeRect() {
        if (!land && tall) return new RectF(0, 46, LW, 194);
        if (land && tall) return new RectF(0, 46, lBigSplit(), 200);
        if (!land) return new RectF(0, 42, 480, 184);
        return new RectF(0, 42, 400, 206);
    }
    private RectF dbSystemRect() {
        if (!land && tall) { float y1 = pBigY1(); return new RectF(0, 194, LW, y1 + 170f); }
        if (land && tall) return new RectF(lBigSplit(), 46, LW, 226);
        if (!land) return new RectF(0, 184, 480, 336);
        return new RectF(400, 42, LW, 220);
    }
    private RectF dbFpsRect() {
        if (!land && tall) {
            float y1 = pBigY1(), y2 = pBigY2();
            return new RectF(0, y1 + 170f, LW, y2 + 88f);
        }
        if (land && tall) return new RectF(lBigSplit(), 226, LW, 400);
        if (!land) return new RectF(0, 336, 480, 448);
        return new RectF(400, 220, LW, 400);
    }
    private RectF dbMusicRect() {
        if (!land && tall) {
            float y2 = pBigY2();
            return new RectF(0, y2 + 88f, LW, pBigBtnY());
        }
        if (land && tall) return new RectF(0, 200, lBigSplit(), 400);
        if (!land) return new RectF(0, 448, 480, 668);
        return new RectF(0, 206, 400, 400);
    }
    private RectF swipeAreaRect() {
        if (!land && tall) return new RectF(0, 86, LW, LH - 124);
        if (land && tall) return new RectF(0, 74, LW, 398);
        return land ? new RectF(0, 74, 800, 398) : new RectF(0, 86, 480, 670);
    }

    private String hitDashboard(float lx, float ly) {
        if (dbMsgRect().contains(lx, ly)) return "db_msgbox";
        if (dbCamRect().contains(lx, ly)) return "db_cam";
        if (dbCtrlRect().contains(lx, ly)) return "db_ctrl";
        if (dbSwitchRect().contains(lx, ly)) return "db_switch";
        if (dbPrevRect().contains(lx, ly)) return "db_prev";
        if (dbToggleRect().contains(lx, ly)) return "db_toggle";
        if (dbNextRect().contains(lx, ly)) return "db_next";
        if (dbFavRect().contains(lx, ly)) return "db_like";
        if (dbTimeRect().contains(lx, ly)) return "db_time";
        if (dbSystemRect().contains(lx, ly)) return "db_system";
        if (dbFpsRect().contains(lx, ly)) return "db_fps";
        if (dbMusicRect().contains(lx, ly)) return "db_music";
        return null;
    }

    private String hitApps(float lx, float ly) {
        if (dbSwitchRect().contains(lx, ly)) return "apps_switch";
        if (land && dbCamRect().contains(lx, ly)) return "apps_cam";
        if (swipeAreaRect().contains(lx, ly)) return "apps_swipe";
        return null;
    }

    // ---- ctrl popup ----
    private RectF ctrlClose() {
        RectF w = winRect();
        return land ? new RectF(w.right - 78, w.top + 6, w.right - 12, w.top + 60)
                : new RectF(w.right - 78, w.top + 8, w.right - 12, w.top + 64);
    }

    private float ctrlSepY() {
        RectF w = winRect();
        return w.top + (land ? 66 : 88);
    }

    /** {x0, x1, y} */
    private float[] ctrlVolRange() {
        RectF w = winRect();
        return land ? new float[]{w.left + 30, w.right - 30, w.top + 150}
                : new float[]{w.left + 32, w.right - 32, w.top + 204};
    }

    private float[] ctrlBrightRange() {
        RectF w = winRect();
        return land ? new float[]{w.left + 30, w.right - 30, w.top + 236}
                : new float[]{w.left + 32, w.right - 32, w.top + 338};
    }

    /** i: 0 静音 1 锁屏 2 息屏 3 重启 4 关机 */
    private RectF ctrlBtnRect(int i) {
        RectF w = winRect();
        if (land) {
            float inner = w.width() - 52;
            float bw = (inner - 40) / 5f;
            float y = w.top + 286;
            float x = w.left + 26 + i * (bw + 10);
            return new RectF(x, y, x + bw, y + 72);
        }
        float inner = w.width() - 48;
        float bw, y, x;
        if (i < 3) {
            bw = (inner - 24) / 3f;
            y = w.top + 420;
            x = w.left + 24 + i * (bw + 12);
        } else {
            bw = (inner - 12) / 2f;
            y = w.top + 524;
            x = w.left + 24 + (i - 3) * (bw + 12);
        }
        return new RectF(x, y, x + bw, y + 88);
    }

    // ---- msgs overlay ----
    private RectF msgsReadAll() {
        RectF w = winRect();
        return land ? new RectF(w.right - 230, w.top + 6, w.right - 90, w.top + 60)
                : new RectF(w.right - 194, w.top + 8, w.right - 82, w.top + 60);
    }

    private RectF msgsClose() {
        RectF w = winRect();
        return land ? new RectF(w.right - 78, w.top + 6, w.right - 12, w.top + 60)
                : new RectF(w.right - 70, w.top + 8, w.right - 12, w.top + 60);
    }

    private RectF msgsListView() {
        RectF w = winRect();
        return land ? new RectF(w.left + 22, w.top + 86, w.right - 22, w.top + 366)
                : new RectF(w.left + 20, w.top + 104, w.right - 20, w.top + 604);
    }

    private float msgRowH() { return land ? 64f : 92f; }
    private float msgGap() { return land ? 8f : 10f; }
    private int msgVisibleRows() { return land ? 4 : 5; }

    private float maxMsgScroll() {
        float step = msgRowH() + msgGap();
        float content = msgs.size() * step - msgGap();
        float vis = msgVisibleRows() * step - msgGap();
        return Math.max(0f, content - vis);
    }

    private int msgIndexAt(float lx, float ly) {
        RectF lv = msgsListView();
        if (!lv.contains(lx, ly)) return -1;
        float relY = ly - lv.top + clampF(msgScroll, 0, maxMsgScroll());
        float step = msgRowH() + msgGap();
        int idx = (int) Math.floor(relY / step);
        if (idx < 0) return -1;
        float within = relY - idx * step;
        if (within > msgRowH()) return -1;
        if (idx >= msgs.size()) return -1;
        return idx;
    }

    // ---- notify / call ----
    private RectF notifyRect() {
        return land ? new RectF(180, 32, 620, 116) : new RectF(30, 44, 450, 140);
    }

    private RectF callCardRect() {
        return land ? new RectF(140, 120, 660, 360) : new RectF(40, 260, 440, 540);
    }

    private RectF callAnswerRect() {
        RectF r = callCardRect();
        boolean big = r.height() >= 260;
        float bh = big ? 84 : 72;
        float by = r.bottom - bh - 24;
        float bw = (r.width() - 48 - 14) / 2f;
        return new RectF(r.left + 24, by, r.left + 24 + bw, by + bh);
    }

    private RectF callHangupRect() {
        RectF a = callAnswerRect();
        return new RectF(a.right + 14, a.top, a.right + 14 + a.width(), a.bottom);
    }

    // ---- confirm overlay ----
    private RectF confirmWin() {
        return land ? new RectF(150, 50, 650, 430) : new RectF(40, 150, 440, 630);
    }

    private RectF confirmThumbRect() {
        RectF w = confirmWin();
        return land ? new RectF(w.left + 24, w.top + 66, w.right - 24, w.bottom - 128)
                : new RectF(w.left + 24, w.top + 72, w.right - 24, w.bottom - 140);
    }

    private float confirmBtnY() {
        RectF w = confirmWin();
        return land ? w.bottom - 86 : w.bottom - 96;
    }

    private RectF confirmUploadRect() {
        RectF w = confirmWin();
        float bw = (w.width() - 48 - 14) / 2f;
        float y = confirmBtnY();
        return new RectF(w.left + 24, y, w.left + 24 + bw, y + 72);
    }

    private RectF confirmCancelRect() {
        RectF u = confirmUploadRect();
        return new RectF(u.right + 14, u.top, u.right + 14 + u.width(), u.bottom);
    }

    // ======================================================================
    // overlays drawing
    // ======================================================================

    // ---- 长屏浮层放大：画布围绕设计中心缩放，触摸坐标做同一逆变换 ----
    private float ovK(float designW, float designH) {
        if (!tall) return 1f;
        // 长宽两个方向都留 12 的边距，避免放大后弹窗超出虚拟画布被裁掉边框（横屏受高度限制）
        return Math.min(BIG_K, Math.min((LW - 24f) / designW, (LH - 24f) / designH));
    }
    private float winOvK() { return ovK(land ? 690f : 414f, land ? 408f : 678f); }
    private float callOvK() { return ovK(land ? 520f : 400f, land ? 240f : 280f); }
    private float confOvK() { return ovK(land ? 500f : 400f, land ? 380f : 480f); }
    private void ovBegin(Canvas c, float k) {
        if (!tall) return;
        c.save();
        c.translate(LW / 2f, LH / 2f);
        c.scale(k, k);
        c.translate(-(land ? 400f : 240f), -(land ? 240f : 400f));
    }
    private void ovEnd(Canvas c) { if (tall) c.restore(); }
    private float ovX(float x, float k) {
        if (!tall) return x;
        return (land ? 400f : 240f) + (x - LW / 2f) / k;
    }
    private float ovY(float y, float k) {
        if (!tall) return y;
        return (land ? 240f : 400f) + (y - LH / 2f) / k;
    }
    private float notifyK() { return tall ? Math.min(BIG_K, (LW - 28f) / (land ? 440f : 420f)) : 1f; }
    private float notifyX0() {
        RectF r = notifyRect();
        return tall ? (LW - r.width() * notifyK()) / 2f : r.left;
    }
    private float notifyY0() {
        RectF r = notifyRect();
        return tall ? r.top * notifyK() : r.top;
    }
    private boolean notifyHit(float lx, float ly) {
        RectF r = notifyRect();
        float k = notifyK();
        float dx = r.left + (lx - notifyX0()) / k;
        float dy = r.top + (ly - notifyY0()) / k;
        return r.contains(dx, dy);
    }

    private void drawSlider(Canvas c, float x0, float y, float x1, int pct, float knobR) {
        pct = clamp(pct, 0, 100);
        line(c, x0, y, x1, y, DIM, 8);
        float kx = x0 + (pct / 100f) * (x1 - x0);
        line(c, x0, y, kx, y, GREEN, 8);
        dot(c, kx, y, knobR, BRIGHT, true);
    }

    private void drawCtrl(Canvas c) {
        dim(c, 0.62f);
        ovBegin(c, winOvK());
        RectF w = winRect();
        float x = w.left, y = w.top, ww = w.width(), hh = w.height();
        windowBase(c, x, y, ww, hh);
        if (land) {
            text(c, "▸ 调节", x + 28, y + 46, 20, BRIGHT, true, 0);
            text(c, "CTRL", x + 190, y + 46, 13, MID, false, 0);
        } else {
            text(c, "▸ 调节", x + 28, y + 58, 22, BRIGHT, true, 0);
        }
        closeBox(c, ctrlClose());

        float sepY = ctrlSepY();
        line(c, x + 20, sepY, x + ww - 20, sepY, DIM, 3);
        if (holdBtn != null) {
            float prog = holdFired ? 1f : Math.min(1f, (SystemClock.uptimeMillis() - holdStart) / (float) HOLD_MS);
            line(c, x + 20, sepY, x + 20 + prog * (ww - 40), sepY, AMBER, 5);
        }

        float[] vr = ctrlVolRange();
        float[] br = ctrlBrightRange();
        float labelSize = land ? 18 : 20;
        float y1 = land ? y + 108 : y + 150;
        float y2 = land ? y + 194 : y + 284;
        text(c, "音量", x + 28, y1, labelSize, MID, false, 0);
        text(c, volume + "%", x + ww - 28, y1, labelSize, GREEN, false, 2);
        drawSlider(c, vr[0], vr[2], vr[1], volume, land ? 10 : 12);
        text(c, "亮度", x + 28, y2, labelSize, MID, false, 0);
        text(c, brightness + "%", x + ww - 28, y2, labelSize, GREEN, false, 2);
        drawSlider(c, br[0], br[2], br[1], brightness, land ? 10 : 12);

        float divY = land ? y + 272 : y + 392;
        line(c, x + 20, divY, x + ww - 20, divY, LINE, 1);

        String[] labels = {"静音", "锁屏", "息屏", "重启", "关机"};
        float size = land ? 18 : 22;
        for (int i = 0; i < 5; i++) {
            RectF r = ctrlBtnRect(i);
            boolean isHold = i >= 3;
            int color;
            int textColor;
            if (isHold) {
                color = AMBER;
                textColor = AMBER;
            } else if (i == 0 && muted) {
                color = GREEN;
                textColor = GREEN;
            } else {
                color = MID;
                textColor = BRIGHT;
            }
            boolean pr = pressedTarget != null && pressedTarget.equals("ctrl_btn:" + i);
            if (pr) rectFill(c, r.left, r.top, r.width(), r.height(), 0x1A56FF8A);
            rectStroke(c, r.left, r.top, r.width(), r.height(), pr ? BRIGHT : color, 2);
            text(c, labels[i], r.centerX(), r.top + r.height() / 2f + size * 0.36f, size, textColor, isHold, 1);
        }
        if (land) text(c, "长按 5 秒确认 · 进度条走满才执行", x + ww / 2f, y + 378, 11, DIM, false, 1);
        else text(c, "长按 5 秒确认 · 进度条走满才执行", x + ww / 2f, y + 640, 12, DIM, false, 1);
        ovEnd(c);
    }

    private void drawMsgs(Canvas c) {
        dim(c, 0.62f);
        ovBegin(c, winOvK());
        RectF w = winRect();
        float x = w.left, y = w.top, ww = w.width(), hh = w.height();
        windowBase(c, x, y, ww, hh);
        if (land) {
            text(c, "▸ 信息", x + 28, y + 48, 20, BRIGHT, true, 0);
            text(c, "MSG", x + 116, y + 48, 12, MID, false, 0);
        } else {
            text(c, "▸ 信息", x + 26, y + 56, 22, BRIGHT, true, 0);
            text(c, "MSG", x + 112, y + 56, 12, MID, false, 0);
        }
        RectF ra = msgsReadAll();
        boolean prRead = "msgs_readall".equals(pressedTarget);
        if (prRead) rectFill(c, ra.left, ra.top, ra.width(), ra.height(), 0x1A56FF8A);
        rectStroke(c, ra.left, ra.top, ra.width(), ra.height(), prRead ? BRIGHT : MID, 2);
        text(c, "一键已读", ra.centerX(), ra.centerY() + (land ? 6 : 5), land ? 16 : 15, BRIGHT, false, 1);
        closeBox(c, msgsClose());
        float sepY = land ? y + 68 : y + 84;
        line(c, x + 20, sepY, x + ww - 20, sepY, LINE, 1);

        RectF lv = msgsListView();
        float rh = msgRowH(), gap = msgGap();
        float scroll = clampF(msgScroll, 0, maxMsgScroll());
        c.save();
        c.clipRect(lv.left, lv.top, lv.right, lv.bottom);
        if (msgs.isEmpty()) {
            text(c, "暂无消息", lv.centerX(), lv.top + 80, 14, MID, false, 1);
        } else {
            for (int i = 0; i < msgs.size(); i++) {
                float y0 = lv.top + i * (rh + gap) - scroll;
                if (y0 > lv.bottom || y0 + rh < lv.top) continue;
                Msg m = msgs.get(i);
                float rx = lv.left, rw = lv.width();
                rectStroke(c, rx, y0, rw, rh, LINE, 1);
                if (land) {
                    dot(c, rx + 20, y0 + 32, 5, m.read ? MID : GREEN, !m.read);
                    text(c, m.source, rx + 38, y0 + 24, 10, MID, true, 0);
                    text(c, m.time, rx + rw - 18, y0 + 24, 10, DIM, false, 2);
                    String t = fit(m.text, rw - 56, 15, false);
                    text(c, t, rx + 38, y0 + 50, 15, m.read ? MID : BRIGHT, false, 0);
                } else {
                    dot(c, rx + 20, y0 + 22, 5, m.read ? MID : GREEN, !m.read);
                    text(c, m.source, rx + 38, y0 + 28, 10, MID, true, 0);
                    text(c, m.time, rx + rw - 18, y0 + 28, 10, DIM, false, 2);
                    String t = fit(m.text, rw - 56, 16, false);
                    text(c, t, rx + 18, y0 + 68, 16, m.read ? MID : BRIGHT, false, 0);
                }
            }
        }
        c.restore();
        if (land) {
            text(c, "点击消息 → 电脑打开对应窗口 · 24 小时自动清除 · 一键已读只清角标", x + ww / 2f, y + hh - 14, 10, DIM, false, 1);
        } else {
            text(c, "点击消息 → 电脑打开对应窗口 · 24 小时自动清除", x + ww / 2f, y + hh - 26, 11, DIM, false, 1);
        }
        ovEnd(c);
    }

    private void drawNotify(Canvas c) {
        RectF r = notifyRect();
        boolean tr = tall;
        if (tr) {
            c.save();
            c.translate(notifyX0(), notifyY0());
            c.scale(notifyK(), notifyK());
            c.translate(-r.left, -r.top);
        }
        float x = r.left, y = r.top, w = r.width(), h = r.height();
        long remain = Math.max(0, Math.min(pTotalMs, popupRemainMs()));
        rectFill(c, x, y, w, h, BG);
        rectStroke(c, x, y, w, h, BRIGHT, 2);
        corner(c, x, y, 1, 1, 16, GREEN, 3);
        corner(c, x + w, y + h, -1, -1, 16, GREEN, 3);
        text(c, pTag, x + 18, y + 28, 11, GREEN, true, 0);
        int secs = (int) Math.ceil(remain / 1000.0);
        text(c, secs + "s", x + w - 18, y + 28, 11, MID, false, 2);
        String content = fit(pText, w - 36, 16, false);
        text(c, content, x + 18, y + h - 38, 16, BRIGHT, false, 0);
        float tx0 = x + 18, tx1 = x + w - 18, ty = y + h - 16;
        line(c, tx0, ty, tx1, ty, DIM, 2);
        float frac = pTotalMs > 0 ? clampF(remain / (float) pTotalMs, 0f, 1f) : 0f;
        line(c, tx0, ty, tx0 + frac * (tx1 - tx0), ty, GREEN, 2);
        if (tr) c.restore();
    }

    private void drawCall(Canvas c) {
        dim(c, 0.55f);
        ovBegin(c, callOvK());
        RectF r = callCardRect();
        float x = r.left, y = r.top, w = r.width(), h = r.height();
        rectFill(c, x, y, w, h, BG);
        rectStroke(c, x, y, w, h, BRIGHT, 2);
        corner(c, x, y, 1, 1, 18, GREEN, 3);
        corner(c, x + w, y + h, -1, -1, 18, GREEN, 3);
        text(c, cTag, x + 22, y + 34, 12, GREEN, true, 0);
        String right;
        if ("ringing".equals(cState)) right = "来电中";
        else if ("active".equals(cState) || "ongoing".equals(cState) || "connected".equals(cState)) right = "通话中";
        else if (cState == null || cState.isEmpty()) right = "通话中";
        else right = cState;
        text(c, right, x + w - 22, y + 34, 12, MID, false, 2);
        boolean big = h >= 260;
        float nameSize = big ? 30 : 28;
        float nameY = big ? y + 96 : y + 78;
        text(c, fit(cName, w - 44, nameSize, true), x + 22, nameY, nameSize, BRIGHT, true, 0);
        float subY = nameY + (big ? 32 : 30);
        text(c, fit(cSub, w - 44, 14, false), x + 22, subY, 14, MID, false, 0);
        line(c, x + 20, subY + 24, x + w - 20, subY + 24, LINE, 1);
        RectF a = callAnswerRect(), hg = callHangupRect();
        rectFill(c, a.left, a.top, a.width(), a.height(), GREEN);
        text(c, "接听", a.centerX(), a.centerY() + 8, 22, BG, true, 1);
        rectStroke(c, hg.left, hg.top, hg.width(), hg.height(), AMBER, 2);
        text(c, "挂断", hg.centerX(), hg.centerY() + 8, 22, AMBER, true, 1);
        ovEnd(c);
    }

    private void drawConfirm(Canvas c) {
        dim(c, 0.62f);
        ovBegin(c, confOvK());
        RectF w = confirmWin();
        float x = w.left, y = w.top, ww = w.width(), hh = w.height();
        windowBase(c, x, y, ww, hh);
        if (land) {
            text(c, "▸ 拍照确认", x + 26, y + 48, 20, BRIGHT, true, 0);
            text(c, "PHOTO", x + 168, y + 48, 12, MID, false, 0);
        } else {
            text(c, "▸ 拍照确认", x + 26, y + 50, 22, BRIGHT, true, 0);
            text(c, "PHOTO", x + 172, y + 50, 12, MID, false, 0);
        }
        RectF th = confirmThumbRect();
        rectFill(c, th.left, th.top, th.width(), th.height(), 0xFF020805);
        rectStroke(c, th.left, th.top, th.width(), th.height(), LINE, 1);
        if (photoBmp != null && !photoBmp.isRecycled()) {
            float bw = photoBmp.getWidth(), bh = photoBmp.getHeight();
            float sc = Math.min(th.width() / bw, th.height() / bh);
            float dw = bw * sc, dh = bh * sc;
            float dx = th.left + (th.width() - dw) / 2f, dy = th.top + (th.height() - dh) / 2f;
            c.drawBitmap(photoBmp, null, new RectF(dx, dy, dx + dw, dy + dh), bp);
        } else {
            text(c, "[ 无预览 ]", th.centerX(), th.centerY() + 5, 14, MID, false, 1);
        }
        float infoY = confirmBtnY() - 16;
        if (uploadError != null) {
            text(c, fit("上传失败：" + uploadError, ww - 52, 11, false), x + 26, infoY, 11, AMBER, false, 0);
        } else {
            text(c, photoInfo, x + 26, infoY, 11, MID, false, 0);
        }
        if (uploading) {
            text(c, "正在上传 . . .", x + ww - 26, infoY, 11, AMBER, false, 2);
        }
        RectF up = confirmUploadRect(), ca = confirmCancelRect();
        rectFill(c, up.left, up.top, up.width(), up.height(), uploading ? MID : GREEN);
        text(c, uploading ? "上传中" : "上传", up.centerX(), up.centerY() + 8, uploading ? 20 : 22, BG, true, 1);
        rectStroke(c, ca.left, ca.top, ca.width(), ca.height(), uploading ? DIM : MID, 2);
        text(c, "取消", ca.centerX(), ca.centerY() + 8, 22, uploading ? DIM : BRIGHT, false, 1);
        ovEnd(c);
    }

    // ======================================================================
    // detail pages (v1.8): SYSTEM / FPS / MUSIC / TIME(+ALARM+COUNTDOWN)
    // ======================================================================
    static final int GRID_C = 0xFF0E2E1C;

    private void detailChanged(int d) {
        detail = d;
        detailTarget = null;
        timeTab = 0;
        alarmEditing = false;
        alarmEditId = "";
        updateSpectrumWant();
        if (d == DT_MUSIC && client != null) {
            if (!mLyricId.isEmpty()) {
                String lkey = mLyricId + "#" + mLyricRev;
                lyricWantKey = lkey;
                client.fetchLyrics(mLyricId);
            }
            if (!mCoverId.isEmpty() && !mCoverId.equals(coverLoadedId)) {
                coverWantId = mCoverId;
                client.fetchCover(mCoverId);
            }
        }
    }

    private float tdX(float lx) {
        if (!land && tall) {
            float k = Math.min(1f, LH / 1072f);
            return 240f + (lx - LW / 2f) / k;
        }
        return lx;
    }

    private float tdY(float ly) {
        if (!land && tall) {
            float k = Math.min(1f, LH / 1072f);
            return 536f + (ly - LH / 2f) / k;
        }
        return ly;
    }

    private void drawDetail(Canvas c) {
        if (detail == DT_NONE) return;
        if (land) {
            float W = LW;
            if (detail == DT_SYSTEM) drawSystemLand(c, W);
            else if (detail == DT_FPS) drawFpsLand(c, W);
            else if (detail == DT_MUSIC) drawMusicLand(c, W);
            else if (detail == DT_TIME) drawTimeLand(c, W);
        } else if (tall) {
            float k = Math.min(1f, LH / 1072f);
            c.save();
            c.translate(LW / 2f, LH / 2f);
            c.scale(k, k);
            c.translate(-240f, -536f);
            if (detail == DT_SYSTEM) drawSystemPortTall(c);
            else if (detail == DT_FPS) drawFpsPortTall(c);
            else if (detail == DT_MUSIC) drawMusicPortTall(c);
            else if (detail == DT_TIME) drawTimePortTall(c);
            c.restore();
        } else {
            if (detail == DT_SYSTEM) drawSystemPortLegacy(c);
            else if (detail == DT_FPS) drawFpsPortLegacy(c);
            else if (detail == DT_MUSIC) drawMusicPortLegacy(c);
            else if (detail == DT_TIME) drawTimePortLegacy(c);
        }
    }

    private void drawDashPress(Canvas c) {
        RectF r = null;
        if ("db_time".equals(pressedTarget)) r = dbTimeRect();
        else if ("db_system".equals(pressedTarget)) r = dbSystemRect();
        else if ("db_fps".equals(pressedTarget)) r = dbFpsRect();
        else if ("db_music".equals(pressedTarget)) r = dbMusicRect();
        if (r != null) rectFill(c, r.left, r.top, r.width(), r.height(), 0x1A56FF8A);
    }

    private void drawDetailHeader(Canvas c, float W, String title) {
        text(c, "[<< 返回]", 24, 30, 13, BRIGHT, true, 0);
        text(c, title, W / 2f, 30, 13, GREEN, true, 1);
        text(c, usbText(), W - 24, 30, 10.5f, online ? MID : DIM, false, 2);
        line(c, 24, 42, W - 24, 42, LINE, 1);
    }

    private void drawDetailFooter(Canvas c, float W, float y) {
        text(c, "点 [<< 返回] 或系统返回键退出", W / 2f, y, 9, DIM, false, 1);
    }

    private void drawDetailTabs(Canvas c, float x, float y, float width, int active, float th) {
        String[] names = {"时钟·天气", "闹钟", "倒计时"};
        float gap = 5f;
        float tw = (width - 2 * gap) / 3f;
        for (int i = 0; i < 3; i++) {
            float tx = x + i * (tw + gap);
            if (i == active) {
                rectFill(c, tx, y, tw, th, GREEN);
                text(c, names[i], tx + tw / 2f, y + th / 2f + 5f, 13, BG, true, 1);
            } else {
                rectStroke(c, tx, y, tw, th, MID, 1);
                text(c, names[i], tx + tw / 2f, y + th / 2f + 5f, 13, MID, false, 1);
            }
        }
    }

    private void drawABtn(Canvas c, float x, float y, float w, float h, String label, boolean filled, float size) {
        if (filled) {
            rectFill(c, x, y, w, h, GREEN);
            text(c, label, x + w / 2f, y + h / 2f + size * 0.36f, size, BG, true, 1);
        } else {
            rectStroke(c, x, y, w, h, MID, 1);
            corner(c, x, y, 1, 1, 10, BRIGHT, 2);
            corner(c, x + w, y + h, -1, -1, 10, BRIGHT, 2);
            text(c, label, x + w / 2f, y + h / 2f + size * 0.36f, size, BRIGHT, true, 1);
        }
    }

    private void drawToggle(Canvas c, float x, float y, float w, float h, boolean on) {
        RectF r = new RectF(x, y, x + w, y + h);
        if (on) {
            fp.setStyle(Paint.Style.FILL);
            fp.setColor(GREEN);
            c.drawRoundRect(r, h / 2f, h / 2f, fp);
            float cr = h / 2f - 3f, cx = x + w - h / 2f, cy = y + h / 2f;
            fp.setColor(BG);
            c.drawCircle(cx, cy, cr, fp);
        } else {
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(1.2f);
            lp.setColor(MID);
            c.drawRoundRect(r, h / 2f, h / 2f, lp);
            float cr = h / 2f - 4f, cx = x + h / 2f, cy = y + h / 2f;
            fp.setStyle(Paint.Style.FILL);
            fp.setColor(MID);
            c.drawCircle(cx, cy, cr, fp);
        }
    }

    private void drawWIcon(Canvas c, String kind, float cx, float cy, float r, int color) {
        if (kind == null) kind = "cloud";
        float w = 1.2f;
        boolean hasSun = "sun".equals(kind) || "suncloud".equals(kind);
        boolean hasCloud = !"sun".equals(kind) && !"fog".equals(kind);
        if (hasSun) {
            float sx = "suncloud".equals(kind) ? cx - r * 0.25f : cx;
            float rr = r * 0.5f;
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(w);
            lp.setColor(color);
            c.drawCircle(sx, cy, rr, lp);
            for (int k = 0; k < 8; k++) {
                double a = k * Math.PI / 4;
                line(c, sx + (float) Math.cos(a) * r * 0.72f, cy + (float) Math.sin(a) * r * 0.72f,
                        sx + (float) Math.cos(a) * r * 1.05f, cy + (float) Math.sin(a) * r * 1.05f, color, 1);
            }
        }
        if (hasCloud) {
            float ox = "suncloud".equals(kind) ? r * 0.35f : 0f;
            float oy = "suncloud".equals(kind) ? r * 0.18f : 0f;
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(w);
            lp.setColor(color);
            c.drawCircle(cx - r * 0.42f + ox, cy + oy, r * 0.4f, lp);
            c.drawCircle(cx + ox, cy - r * 0.24f + oy, r * 0.5f, lp);
            c.drawCircle(cx + r * 0.44f + ox, cy + oy, r * 0.38f, lp);
            line(c, cx - r * 0.82f + ox, cy + r * 0.42f + oy, cx + r * 0.8f + ox, cy + r * 0.42f + oy, color, 1);
            if ("rain".equals(kind)) {
                for (int i = -1; i <= 1; i++) {
                    float dx = i * r * 0.42f;
                    line(c, cx + dx, cy + r * 0.74f, cx + dx - 1.6f, cy + r * 1.22f, color, 1);
                }
            } else if ("snow".equals(kind)) {
                for (int i = -1; i <= 1; i++) {
                    float dx = i * r * 0.42f;
                    dot(c, cx + dx, cy + r * 0.95f, 1.2f, color, true);
                }
            }
        }
        if ("fog".equals(kind)) {
            for (int i = 0; i < 3; i++) {
                line(c, cx - r * 0.8f, cy - r * 0.35f + i * r * 0.45f, cx + r * 0.8f, cy - r * 0.35f + i * r * 0.45f, color, 1);
            }
        }
    }

    private void drawChartGrid(Canvas c, float x, float y, float w, float h, float[] refs, float maxV, String[] refLabels) {
        rectStroke(c, x, y, w, h, LINE, 1);
        for (int i = 1; i < 4; i++) {
            line(c, x, y + h * i / 4f, x + w, y + h * i / 4f, GRID_C, 1);
            line(c, x + w * i / 4f, y, x + w * i / 4f, y + h, GRID_C, 1);
        }
        if (refs != null) {
            for (int i = 0; i < refs.length; i++) {
                float yy = y + h * (1f - refs[i] / maxV);
                if (yy > y && yy < y + h) {
                    line(c, x, yy, x + w, yy, DIM, 1);
                    if (refLabels != null && i < refLabels.length && refLabels[i] != null)
                        text(c, refLabels[i], x + w - 4, yy - 4, 8.5f, MID, false, 2);
                }
            }
        }
    }

    private void drawChartSeries(Canvas c, float x, float y, float w, float h, float maxV, List<Float> data, int color) {
        if (data == null || data.size() < 2) return;
        Path p = new Path();
        int total = 60;
        int startSlot = total - data.size();
        boolean first = true;
        for (int i = 0; i < data.size(); i++) {
            float k = clampF(data.get(i) / maxV, 0f, 1f);
            float px = x + w * (startSlot + i) / (float) (total - 1);
            float py = y + h * (1f - k);
            if (first) { p.moveTo(px, py); first = false; } else p.lineTo(px, py);
        }
        lp.setStyle(Paint.Style.STROKE);
        lp.setStrokeWidth(1.6f);
        lp.setStrokeJoin(Paint.Join.ROUND);
        lp.setColor(color);
        c.drawPath(p, lp);
    }

    private void drawChartXLabels(Canvas c, float x, float y, float w, float h) {
        text(c, "-60s", x, y + h + 15, 9, DIM, false, 0);
        text(c, "-30s", x + w / 2f, y + h + 15, 9, DIM, false, 1);
        text(c, "now", x + w, y + h + 15, 9, DIM, false, 2);
    }

    private String mbSpeed(long v) {
        if (v < 0) v = 0;
        return String.format(Locale.US, "%.1f MB/s", v / 1000000.0);
    }

    // ---------------- SYSTEM detail ----------------
    private void drawSystemPortTall(Canvas c) {
        float W = 480f, L = 20f, R = 460f;
        drawDetailHeader(c, W, "SYSTEM");
        String[] names = {"CPU", "GPU", "RAM"};
        String[] vals = {
            haveSys ? cpuPct + "%" : "--", haveSys ? gpuPct + "%" : "--", haveSys ? ramPct + "%" : "--"
        };
        String[] subs = {
            haveSys ? String.format(Locale.US, "%d°C · %.1fGHz", cpuTemp, cpuFreq) : "--",
            haveSys ? String.format(Locale.US, "%d°C · %.1f/%.1fG", gpuTemp, vramUsed, vramTotal) : "--",
            haveSys ? String.format(Locale.US, "%.1f / %.0f GB", ramUsed, ramTotal) : "--"
        };
        for (int i = 0; i < 3; i++) {
            float cx = 96f + i * 144f;
            text(c, names[i], cx, 96, 12, MID, true, 1);
            text(c, vals[i], cx, 160, 40, GREEN, true, 1);
            text(c, subs[i], cx, 184, 10.5f, MID, false, 1);
        }
        line(c, L, 208, R, 208, LINE, 1);
        text(c, "↑ 上传", 130, 238, 11, MID, false, 1);
        text(c, "↓ 下载", 350, 238, 11, MID, false, 1);
        text(c, haveSys ? mbSpeed(netUp) : "--", 130, 280, 24, GREEN, true, 1);
        text(c, haveSys ? mbSpeed(netDown) : "--", 350, 280, 24, GREEN, true, 1);
        line(c, L, 306, R, 306, LINE, 1);
        drawSysHistory(c, L, 352, 440, 200, 336);
        drawNetHistory(c, L, 622, 440, 170, 606);
        text(c, haveSys ? String.format(Locale.US, "CPU 频率 %.2f GHz", cpuFreq) : "--", L, 852, 11, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "温度 %d°C", cpuTemp) : "--", R, 852, 11, MID, false, 2);
        text(c, haveSys ? String.format(Locale.US, "显存 %.1f / %.1f GB", vramUsed, vramTotal) : "--", L, 882, 11, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "内存 %.1f / %.1f GB", ramUsed, ramTotal) : "--", R, 882, 11, MID, false, 2);
        text(c, "数据每秒刷新 · 历史曲线为手机端本地记录（最近 60 秒）", 240, 926, 9.5f, DIM, false, 1);
        drawDetailFooter(c, W, 1036);
    }

    private void drawSysHistory(Canvas c, float x, float y, float w, float h, float labelY) {
        text(c, "// 60 秒历史", x, labelY, 10.5f, MID, false, 0);
        String[] names = {"CPU", "GPU", "RAM"};
        int[] cols = {GREEN, BRIGHT, MID};
        float lx = x + w - 112f;
        for (int i = 0; i < 3; i++) {
            rectFill(c, lx + i * 38f, labelY - 9f, 6, 6, cols[i]);
            text(c, names[i], lx + i * 38f + 9f, labelY, 8.5f, MID, false, 0);
        }
        drawChartGrid(c, x, y, w, h, null, 100f, null);
        drawChartSeries(c, x, y, w, h, 100f, hCpu, GREEN);
        drawChartSeries(c, x, y, w, h, 100f, hGpu, BRIGHT);
        drawChartSeries(c, x, y, w, h, 100f, hRam, MID);
        drawChartXLabels(c, x, y, w, h);
    }

    private void drawNetHistory(Canvas c, float x, float y, float w, float h, float labelY) {
        text(c, "// 网速 (MB/s)", x, labelY, 10.5f, MID, false, 0);
        rectFill(c, x + w - 62, labelY - 9, 6, 6, GREEN);
        text(c, "↑", x + w - 52, labelY, 8.5f, MID, false, 0);
        rectFill(c, x + w - 24, labelY - 9, 6, 6, BRIGHT);
        text(c, "↓", x + w - 14, labelY, 8.5f, MID, false, 0);
        drawChartGrid(c, x, y, w, h, null, 3f, null);
        drawChartSeries(c, x, y, w, h, 3f, hUp, GREEN);
        drawChartSeries(c, x, y, w, h, 3f, hDown, BRIGHT);
        drawChartXLabels(c, x, y, w, h);
    }

    private void drawSystemPortLegacy(Canvas c) {
        float W = 480f, L = 20f, R = 460f;
        drawDetailHeader(c, W, "SYSTEM");
        String[] names = {"CPU", "GPU", "RAM"};
        String[] vals = {
            haveSys ? cpuPct + "%" : "--", haveSys ? gpuPct + "%" : "--", haveSys ? ramPct + "%" : "--"
        };
        String[] subs = {
            haveSys ? String.format(Locale.US, "%d°C · %.1fGHz", cpuTemp, cpuFreq) : "--",
            haveSys ? String.format(Locale.US, "%d°C · %.1f/%.1fG", gpuTemp, vramUsed, vramTotal) : "--",
            haveSys ? String.format(Locale.US, "%.1f / %.0f GB", ramUsed, ramTotal) : "--"
        };
        for (int i = 0; i < 3; i++) {
            float cx = 96f + i * 144f;
            text(c, names[i], cx, 88, 11, MID, true, 1);
            text(c, vals[i], cx, 140, 32, GREEN, true, 1);
            text(c, subs[i], cx, 160, 9.5f, MID, false, 1);
        }
        line(c, L, 174, R, 174, LINE, 1);
        text(c, "↑ 上传", 130, 198, 10.5f, MID, false, 1);
        text(c, "↓ 下载", 350, 198, 10.5f, MID, false, 1);
        text(c, haveSys ? mbSpeed(netUp) : "--", 130, 232, 20, GREEN, true, 1);
        text(c, haveSys ? mbSpeed(netDown) : "--", 350, 232, 20, GREEN, true, 1);
        line(c, L, 248, R, 248, LINE, 1);
        drawSysHistory(c, L, 286, 440, 140, 274);
        drawNetHistory(c, L, 488, 440, 120, 476);
        text(c, haveSys ? String.format(Locale.US, "CPU 频率 %.2f GHz", cpuFreq) : "--", L, 660, 10.5f, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "温度 %d°C", cpuTemp) : "--", R, 660, 10.5f, MID, false, 2);
        text(c, haveSys ? String.format(Locale.US, "显存 %.1f / %.1f GB", vramUsed, vramTotal) : "--", L, 686, 10.5f, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "内存 %.1f / %.1f GB", ramUsed, ramTotal) : "--", R, 686, 10.5f, MID, false, 2);
        text(c, "数据每秒刷新 · 历史曲线为手机端本地记录（最近 60 秒）", 240, 712, 9.5f, DIM, false, 1);
        drawDetailFooter(c, W, 780);
    }

    private void drawSystemLand(Canvas c, float W) {
        drawDetailHeader(c, W, "SYSTEM");
        float L = 24f, R = W - 24f, split = W / 2f, colR = split - 12f, x0 = split + 12f;
        float wL = colR - L, wR = R - x0;
        String[] names = {"CPU", "GPU", "RAM"};
        String[] vals = {
            haveSys ? cpuPct + "%" : "--", haveSys ? gpuPct + "%" : "--", haveSys ? ramPct + "%" : "--"
        };
        String[] subs = {
            haveSys ? String.format(Locale.US, "%d°C · %.1fGHz", cpuTemp, cpuFreq) : "--",
            haveSys ? String.format(Locale.US, "%d°C · %.1f/%.1fG", gpuTemp, vramUsed, vramTotal) : "--",
            haveSys ? String.format(Locale.US, "%.1f / %.0f GB", ramUsed, ramTotal) : "--"
        };
        for (int i = 0; i < 3; i++) {
            float cx = L + wL * (i * 0.3333f + 0.1667f);
            text(c, names[i], cx, 74, 11, MID, true, 1);
            text(c, vals[i], cx, 122, 32, GREEN, true, 1);
            text(c, subs[i], cx, 144, 9.5f, MID, false, 1);
        }
        line(c, L, 156, colR, 156, LINE, 1);
        float c1 = L + wL * 0.25f, c2 = L + wL * 0.75f;
        text(c, "↑ 上传", c1, 180, 10.5f, MID, false, 1);
        text(c, "↓ 下载", c2, 180, 10.5f, MID, false, 1);
        text(c, haveSys ? mbSpeed(netUp) : "--", c1, 216, 20, GREEN, true, 1);
        text(c, haveSys ? mbSpeed(netDown) : "--", c2, 216, 20, GREEN, true, 1);
        line(c, L, 232, colR, 232, LINE, 1);
        text(c, haveSys ? String.format(Locale.US, "CPU 频率 %.2f GHz", cpuFreq) : "--", L, 258, 10.5f, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "温度 %d°C", cpuTemp) : "--", colR, 258, 10.5f, MID, false, 2);
        text(c, haveSys ? String.format(Locale.US, "显存 %.1f / %.1f GB", vramUsed, vramTotal) : "--", L, 286, 10.5f, MID, false, 0);
        text(c, haveSys ? String.format(Locale.US, "内存 %.1f / %.1f GB", ramUsed, ramTotal) : "--", colR, 286, 10.5f, MID, false, 2);
        text(c, "采集更新 每秒", L, 314, 10.5f, MID, false, 0);
        text(c, "来源 /state", colR, 314, 10.5f, MID, false, 2);
        text(c, "历史曲线为手机端本地记录（最近 60 秒）", L, 346, 9.5f, DIM, false, 0);
        drawSysHistory(c, x0, 82, wR, 166, 68);
        drawNetHistory(c, x0, 308, wR, 120, 294);
        drawDetailFooter(c, W, 466);
    }

    private String nowHms() {
        return new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
    }

    // ---------------- FPS detail ----------------
    private void drawFpsChart(Canvas c, float x, float y, float w, float h) {
        drawChartGrid(c, x, y, w, h, new float[]{144f, 120f, 60f}, 160f,
                new String[]{"144", "120", "60"});
        drawChartSeries(c, x, y, w, h, 160f, hFps, GREEN);
        drawChartXLabels(c, x, y, w, h);
    }

    private void drawFpsStats(Canvas c, float L, float y, float w, float h, float labSize, float valSize) {
        String[] labs = {"1% LOW", "AVG", "GPU 占用"};
        String[] vals = {
            haveFps && fpsLow >= 0 ? String.valueOf(fpsLow) : "--",
            haveFps && fpsAvg >= 0 ? String.valueOf(fpsAvg) : "--",
            (haveFps && fpsGpu >= 0) ? fpsGpu + "%" : (haveSys ? gpuPct + "%" : "--")
        };
        float bw = (w - 24f) / 3f;
        for (int i = 0; i < 3; i++) {
            float bx = L + i * (bw + 12f);
            rectStroke(c, bx, y, bw, h, LINE, 1);
            text(c, labs[i], bx + bw / 2f, y + h * 0.36f, labSize, MID, false, 1);
            text(c, vals[i], bx + bw / 2f, y + h * 0.85f, valSize, BRIGHT, true, 1);
        }
    }

    private void drawFpsInfoBoxes(Canvas c, float L, float R, float y, float h, float labSize, float valSize) {
        float iw = (R - L - 12f) / 2f;
        String[] labs = {"更新时间", "采集窗口"};
        String[] vals = {nowHms(), "3 秒 · PresentMon"};
        for (int i = 0; i < 2; i++) {
            float ix = L + i * (iw + 12f);
            rectStroke(c, ix, y, iw, h, LINE, 1);
            text(c, labs[i], ix + 10f, y + 22f, labSize, MID, false, 0);
            text(c, vals[i], ix + 10f, y + 46f, valSize, BRIGHT, true, 0);
        }
    }

    private void drawFpsPortTall(Canvas c) {
        float W = 480f, L = 20f, R = 460f;
        drawDetailHeader(c, W, "FPS");
        String fv = fpsValStr();
        text(c, fv, L, 190, 92, GREEN, true, 0);
        text(c, "fps", L + measure(fv, 92, true) + 10f, 190, 14, MID, true, 0);
        text(c, "前台程序", R, 118, 10, MID, false, 2);
        text(c, fit((haveFps && !fpsApp.isEmpty()) ? fpsApp : "--", R - L - 150, 20, true), R, 152, 20, BRIGHT, true, 2);
        text(c, "每秒同步 · 采集窗口 3 秒", R, 176, 9, DIM, false, 2);
        drawFpsStats(c, L, 224, 440, 66, 10.5f, 22f);
        text(c, "// 60 秒帧率历史", L, 336, 11, MID, false, 0);
        text(c, "144 / 120 / 60 参考线", R, 336, 9.5f, DIM, false, 2);
        drawFpsChart(c, L, 352, 440, 250);
        drawFpsInfoBoxes(c, L, R, 636, 70, 10.5f, 14f);
        text(c, "1% LOW / AVG / 历史均由手机端本地计算 · FPS 每秒从电脑同步", 240, 748, 9.5f, DIM, false, 1);
        drawDetailFooter(c, W, 1036);
    }

    private void drawFpsPortLegacy(Canvas c) {
        float W = 480f, L = 20f, R = 460f;
        drawDetailHeader(c, W, "FPS");
        String fv = fpsValStr();
        text(c, fv, L, 140, 68, GREEN, true, 0);
        text(c, "fps", L + measure(fv, 68, true) + 8f, 140, 12, MID, true, 0);
        text(c, "前台程序", R, 96, 9.5f, MID, false, 2);
        text(c, fit((haveFps && !fpsApp.isEmpty()) ? fpsApp : "--", R - L - 160, 16, true), R, 124, 16, BRIGHT, true, 2);
        text(c, "每秒同步 · 采集窗口 3 秒", R, 144, 8.5f, DIM, false, 2);
        drawFpsStats(c, L, 166, 440, 54, 9.5f, 18f);
        text(c, "// 60 秒帧率历史", L, 244, 10.5f, MID, false, 0);
        text(c, "144 / 120 / 60 参考线", R, 244, 9, DIM, false, 2);
        drawFpsChart(c, L, 256, 440, 184);
        drawFpsInfoBoxes(c, L, R, 474, 58, 9.5f, 12.5f);
        text(c, "1% LOW / AVG / 历史由手机端本地计算", L, 562, 9.5f, DIM, false, 0);
        text(c, "FPS 数据每秒从电脑同步", L, 584, 9.5f, DIM, false, 0);
        drawDetailFooter(c, W, 780);
    }

    private void drawFpsLand(Canvas c, float W) {
        drawDetailHeader(c, W, "FPS");
        float L = 24f, R = W - 24f, split = W / 2f, colR = split - 12f, x0 = split + 12f;
        float wL = colR - L, wR = R - x0;
        String fv = fpsValStr();
        text(c, fv, L, 150, 80, GREEN, true, 0);
        text(c, "fps", L + measure(fv, 80, true) + 8f, 150, 13, MID, true, 0);
        text(c, "前台程序", colR, 96, 9.5f, MID, false, 2);
        text(c, fit((haveFps && !fpsApp.isEmpty()) ? fpsApp : "--", colR - L - 170, 18, true), colR, 126, 18, BRIGHT, true, 2);
        text(c, "每秒同步 · 采集窗口 3 秒", colR, 148, 8.5f, DIM, false, 2);
        drawFpsStats(c, L, 172, wL, 66, 10f, 20f);
        drawFpsInfoBoxes(c, L, colR, 254, 62, 9.5f, wL >= 460 ? 12.5f : 10.5f);
        text(c, "1% LOW / AVG / 历史由手机端本地计算", L, 344, 9.5f, DIM, false, 0);
        text(c, "FPS 数据每秒从电脑同步", L, 366, 9.5f, DIM, false, 0);
        text(c, "// 60 秒帧率历史", x0, 68, 10.5f, MID, false, 0);
        text(c, "144 / 120 / 60 参考线", R, 68, 9, DIM, false, 2);
        drawFpsChart(c, x0, 82, wR, 330);
        drawDetailFooter(c, W, 466);
    }

    // ---------------- TIME detail (clock/weather + alarm + countdown) ----------------
    static final int[] CD_PRESETS = {60, 180, 300, 600, 900, 1800};
    static final String[] CD_PRESET_LABELS = {"1分", "3分", "5分", "10分", "15分", "30分"};

    private String fmtHMS(int sec) {
        if (sec < 0) sec = 0;
        return String.format(Locale.US, "%02d:%02d:%02d", sec / 3600, (sec % 3600) / 60, sec % 60);
    }

    private String shortDur(int sec) {
        if (sec <= 0) return "0 秒";
        if (sec >= 3600 && sec % 3600 == 0) return (sec / 3600) + " 小时";
        if (sec % 60 == 0) return (sec / 60) + " 分钟";
        return sec + " 秒";
    }

    private int cdDisplaySec() {
        if (cdRunning) return Math.max(0, cdRemain);
        if (cdTotal > 0 && cdRemain > 0 && cdRemain < cdTotal) return cdRemain;
        return customSec;
    }

    private String cdStatusText() {
        if (cdRunning) return "电脑端计时中";
        if (cdTotal > 0 && cdRemain < cdTotal) return "已暂停";
        return "已设定 " + shortDur(customSec) + " · 未开始";
    }

    private void adjustCustom(int field, int delta) {
        int h = customSec / 3600, m = (customSec % 3600) / 60, s = customSec % 60;
        if (field == 0) h = (h + delta + 24) % 24;
        else if (field == 1) m = (m + delta + 60) % 60;
        else s = (s + delta + 60) % 60;
        int v = h * 3600 + m * 60 + s;
        if (v <= 0) v = 1;
        customSec = clamp(v, 1, 86400);
    }

    private String alarmSubText(Alrm a) {
        String sub = "daily".equals(a.repeat) ? "每天" : "单次";
        if (!"daily".equals(a.repeat) && a.next != null && !a.next.isEmpty()) sub += " · " + a.next;
        if (a.label != null && !a.label.isEmpty()) sub += " · " + a.label;
        return sub;
    }

    private String nextAlarmText() {
        for (Alrm a : alarms) {
            if (a.enabled && "今天".equals(a.next)) return fmtHM2(a.hour, a.minute) + " · " + ("daily".equals(a.repeat) ? "每天" : "单次");
        }
        for (Alrm a : alarms) {
            if (a.enabled) return fmtHM2(a.hour, a.minute) + " · " + ("daily".equals(a.repeat) ? "每天" : "单次");
        }
        return "未设置";
    }

    private String fmtHM2(int h, int m) {
        return String.format(Locale.US, "%02d:%02d", h, m);
    }

    private String nowSeconds() {
        return new SimpleDateFormat("ss", Locale.US).format(new Date());
    }

    private void drawAlarmCard(Canvas c, float x, float y, float w, float h, Alrm a, boolean pressed,
                               float timeSize, float subSize) {
        rectStroke(c, x, y, w, h, LINE, 1);
        corner(c, x, y, 1, 1, 10, MID, 2);
        if (pressed) rectFill(c, x + 1, y + 1, w - 2, h - 2, 0x1456FF8A);
        text(c, fmtHM2(a.hour, a.minute), x + 14f, y + h * 0.52f, timeSize, a.enabled ? GREEN : MID, true, 0);
        text(c, fit(alarmSubText(a), w - 150f, subSize, false), x + 14f, y + h * 0.82f, subSize,
                a.enabled ? MID : DIM, false, 0);
        drawToggle(c, x + w - 120f, y + h / 2f - 13f, 50f, 26f, a.enabled);
        rectStroke(c, x + w - 56f, y + h / 2f - 16f, 38f, 32f, LINE, 1);
        text(c, "DEL", x + w - 37f, y + h / 2f + 3f, 8f, MID, false, 1);
    }

    private void drawRepeatPill(Canvas c, float x, float y, float w, float h) {
        rectStroke(c, x, y, w, h, MID, 1);
        text(c, aeDaily ? "每天" : "单次", x + w / 2f, y + h / 2f + 4.5f, 12, BRIGHT, true, 1);
    }

    private void drawHourStepper(Canvas c, float cx, float yLab, float yVal, float yBtn, float bw, float bh,
                                 String lab, String val, boolean solid) {
        text(c, lab, cx, yLab, 10, MID, false, 1);
        text(c, val, cx, yVal, 34, solid ? GREEN : GREEN, true, 1);
        rectStroke(c, cx - bw - 8f, yBtn, bw, bh, LINE, 1);
        text(c, "-", cx - 8f - bw / 2f, yBtn + bh * 0.68f, 16, BRIGHT, true, 1);
        rectStroke(c, cx + 8f, yBtn, bw, bh, LINE, 1);
        text(c, "+", cx + 8f + bw / 2f, yBtn + bh * 0.68f, 16, BRIGHT, true, 1);
    }

    private void drawTimePortTall(Canvas c) {
        drawDetailHeader(c, 480f, "时间 · 天气");
        drawDetailTabs(c, 20, 56, 440, timeTab, 34);
        if (timeTab == 0) drawClockPortTall(c);
        else if (timeTab == 1) drawAlarmTabPortTall(c);
        else drawCountdownTabPortTall(c);
    }

    private void drawClockPortTall(Canvas c) {
        float L = 20f, R = 460f;
        String ct = clockStr();
        text(c, ct, L, 192, 76, GREEN, true, 0);
        text(c, ":" + nowSeconds(), L + measure(ct, 76, true) + 2f, 192, 28, MID, true, 0);
        text(c, dateLineStr(), L, 222, 14, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", R, 222, 15, BRIGHT, false, 2);
        line(c, L, 242, R, 242, LINE, 1);
        text(c, haveWeather ? wTemp + "°" : "--", L, 330, 62, GREEN, true, 0);
        text(c, wText.isEmpty() ? "--" : wText, L + 120f, 292, 22, BRIGHT, true, 0);
        text(c, fit((wCity.isEmpty() ? "--" : wCity) + " ▸", 200f, 13, false), L + 120f, 316, 13, MID, false, 0);
        text(c, wUpdated.isEmpty() ? "" : (wUpdated + " 更新"), R, 316, 10.5f, DIM, false, 2);
        String[] ml = {"湿度", "风速", "体感"};
        String[] mv = {
            wHumidity + "%",
            String.format(Locale.US, "%.1f m/s", wWindSpeed),
            wFeels + "°"
        };
        for (int i = 0; i < 3; i++) {
            float x = L + i * 151f;
            rectStroke(c, x, 344, 138, 62, LINE, 1);
            text(c, ml[i], x + 69f, 366, 10.5f, MID, false, 1);
            text(c, mv[i], x + 69f, 394, 16, BRIGHT, true, 1);
        }
        line(c, L, 426, R, 426, LINE, 1);
        text(c, "// 逐小时", L, 452, 11, MID, false, 0);
        int nh = Math.min(8, Math.max(1, wHours.size()));
        text(c, "未来 " + (wHours.isEmpty() ? 0 : wHours.size()) + " 小时", R, 452, 9.5f, DIM, false, 2);
        if (wHours.isEmpty()) {
            text(c, "暂无逐小时数据", 240, 510, 11, DIM, false, 1);
        } else {
            float cw = 440f / nh;
            for (int i = 0; i < nh; i++) {
                HourItem it = wHours.get(i);
                float cx = L + (i + 0.5f) * cw;
                text(c, it.time, cx, 482, 11, MID, false, 1);
                drawWIcon(c, it.kind, cx, 508, 7f, GREEN);
                text(c, it.temp + "°", cx, 540, 13, BRIGHT, false, 1);
            }
        }
        line(c, L, 556, R, 556, LINE, 1);
        text(c, "// 未来 3 天", L, 582, 11, MID, false, 0);
        text(c, "高温 / 低温", R, 582, 9.5f, DIM, false, 2);
        String[] dayNames = {"今天", "明天", "后天"};
        if (wDays.isEmpty()) {
            text(c, "暂无预报数据", 240, 650, 11, DIM, false, 1);
        } else {
            for (int i = 0; i < Math.min(3, wDays.size()); i++) {
                DayItem it = wDays.get(i);
                float by = 622f + i * 52f;
                text(c, dayNames[i], L, by, 14, BRIGHT, true, 0);
                text(c, it.date, L + 58f, by, 10.5f, DIM, false, 0);
                drawWIcon(c, it.kind, L + 172f, by - 5f, 7f, GREEN);
                text(c, it.text, L + 198f, by, 13, MID, false, 0);
                text(c, it.max + "° / " + it.min + "°", R, by, 14, BRIGHT, false, 2);
            }
        }
        line(c, L, 752, R, 752, LINE, 1);
        text(c, "// 定时器", L, 778, 11, MID, false, 0);
        text(c, "闹钟", L, 814, 12, MID, false, 0);
        text(c, nextAlarmText(), L + 70f, 814, 15, BRIGHT, true, 0);
        text(c, "倒计时", L, 850, 12, MID, false, 0);
        text(c, cdTotal > 0 || cdRunning ? fmtHMS(cdDisplaySec()) : "--:--:--", L + 70f, 850, 15, GREEN, true, 0);
        text(c, cdRunning ? "进行中" : (cdTotal > 0 && cdRemain < cdTotal ? "已暂停" : "未开始"), R, 850, 10, MID, false, 2);
        text(c, "点顶部标签管理闹钟 / 倒计时 · 数据与电脑端同步", 240, 900, 9.5f, DIM, false, 1);
        drawDetailFooter(c, 480f, 1036);
    }

    private void drawAlarmTabPortTall(Canvas c) {
        float L = 20f, R = 460f;
        text(c, "// 电脑端闹钟", L, 126, 11, MID, false, 0);
        text(c, "到点在电脑响铃 + 面板弹窗", R, 126, 9.5f, DIM, false, 2);
        for (int i = 0; i < 3; i++) {
            float y = 144f + i * 106f;
            if (i < alarms.size()) {
                drawAlarmCard(c, L, y, 440, 90, alarms.get(i),
                        ("al_edit:" + i).equals(detailTarget) || ("al_toggle:" + i).equals(detailTarget) || ("al_del:" + i).equals(detailTarget),
                        36f, 11f);
            } else {
                rectStroke(c, L, y, 440, 90, LINE, 1);
                text(c, "空位 · 点下方添加", 240, y + 50f, 10, DIM, false, 1);
            }
        }
        rectStroke(c, L, 478, 440, 54, MID, 1);
        corner(c, L, 478, 1, 1, 12, BRIGHT, 2);
        corner(c, R, 532, -1, -1, 12, BRIGHT, 2);
        text(c, "+ 添加闹钟", 240, 512, 16, BRIGHT, true, 1);
        line(c, L, 558, R, 558, LINE, 1);
        text(c, "// 编辑时间", L, 586, 11, MID, false, 0);
        text(c, alarmEditId.isEmpty() ? "新建" : "编辑中", R, 586, 9.5f, DIM, false, 2);
        rectStroke(c, L, 598, 440, 260, LINE, 1);
        drawHourStepper(c, 140, 634, 690, 706, 44, 34, "时", fmtHM2(aeHour, 0).substring(0, 2), false);
        drawHourStepper(c, 340, 634, 690, 706, 44, 34, "分", String.format(Locale.US, "%02d", aeMin), false);
        text(c, "重复", 50, 778, 10, MID, false, 0);
        drawRepeatPill(c, 300, 756, 120, 32);
        drawABtn(c, 50, 800, 150, 42, "取消", false, 14);
        drawABtn(c, 280, 800, 150, 42, "保存", true, 14);
        text(c, "到点：电脑循环播放系统提示音", L, 888, 10.5f, MID, false, 0);
        text(c, "面板任意页面弹小窗：停止 / 稍后 5 分钟（单次只有停止）", L, 912, 10.5f, MID, false, 0);
        drawDetailFooter(c, 480f, 1036);
    }

    private void drawCountdownTabPortTall(Canvas c) {
        float L = 20f, R = 460f;
        text(c, "// 电脑端倒计时", L, 126, 11, MID, false, 0);
        text(c, "与面板同步", R, 126, 9.5f, DIM, false, 2);
        text(c, fmtHMS(cdDisplaySec()), 240, 220, 58, GREEN, true, 1);
        text(c, cdStatusText(), 240, 250, 11.5f, MID, false, 1);
        float bw = 66f, gap = 5.2f;
        float x0 = (480f - (bw * 6 + gap * 5)) / 2f;
        for (int i = 0; i < 6; i++) {
            float x = x0 + i * (bw + gap);
            boolean on = !cdRunning && customSec == CD_PRESETS[i];
            if (on) {
                rectFill(c, x, 276, bw, 42, GREEN);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 302, 13, BG, true, 1);
            } else {
                rectStroke(c, x, 276, bw, 42, MID, 1);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 302, 13, MID, false, 1);
            }
        }
        rectStroke(c, L, 344, 440, 200, LINE, 1);
        text(c, "自定义时间", L + 16f, 372, 10.5f, MID, false, 0);
        text(c, "时 / 分 / 秒", R - 16f, 372, 9.5f, DIM, false, 2);
        String[] labs = {"时", "分", "秒"};
        String[] vals = {
            String.format(Locale.US, "%02d", customSec / 3600),
            String.format(Locale.US, "%02d", (customSec % 3600) / 60),
            String.format(Locale.US, "%02d", customSec % 60)
        };
        for (int i = 0; i < 3; i++) {
            drawHourStepper(c, 105f + i * 135f, 406, 472, 490, 44, 34, labs[i], vals[i], false);
        }
        drawABtn(c, 33, 588, 150, 58, "开始", true, 16);
        drawABtn(c, 195, 588, 124, 58, "暂停", false, 15);
        drawABtn(c, 331, 588, 116, 58, "重置", false, 15);
        line(c, L, 680, R, 680, LINE, 1);
        text(c, "// 运行状态", L, 710, 11, MID, false, 0);
        text(c, "电脑端", L, 748, 12, MID, false, 0);
        String runTxt;
        if (cdRunning) runTxt = "计时中 · 剩余 " + fmtHMS(cdRemain);
        else if (cdTotal > 0 && cdRemain < cdTotal) runTxt = "已暂停 · 剩余 " + fmtHMS(cdRemain);
        else runTxt = "未开始";
        text(c, runTxt, L + 80f, 748, 14, cdRunning ? GREEN : BRIGHT, true, 0);
        text(c, "已设定", L, 786, 12, MID, false, 0);
        text(c, cdTotal > 0 ? fmtHMS(cdTotal) : "--:--:--", L + 80f, 786, 14, BRIGHT, false, 0);
        text(c, "到点：电脑响铃 + 面板弹小窗 · 只有「停止」", L, 842, 10.5f, MID, false, 0);
        text(c, "离开此页倒计时继续，重新进入同步剩余时间", L, 866, 10.5f, MID, false, 0);
        drawDetailFooter(c, 480f, 1036);
    }

    private void drawTimePortLegacy(Canvas c) {
        drawDetailHeader(c, 480f, "时间 · 天气");
        drawDetailTabs(c, 20, 50, 440, timeTab, 32);
        if (timeTab == 0) drawClockPortLegacy(c);
        else if (timeTab == 1) drawAlarmTabPortLegacy(c);
        else drawCountdownTabPortLegacy(c);
    }

    private void drawClockPortLegacy(Canvas c) {
        float L = 20f, R = 460f;
        String ct = clockStr();
        text(c, ct, L, 142, 52, GREEN, true, 0);
        text(c, ":" + nowSeconds(), L + measure(ct, 52, true) + 2f, 142, 19, MID, true, 0);
        text(c, dateLineStr(), L, 166, 11.5f, MID, false, 0);
        text(c, (haveWeather ? weatherText : "--") + " ▸", R, 166, 12.5f, BRIGHT, false, 2);
        line(c, L, 180, R, 180, LINE, 1);
        text(c, haveWeather ? wTemp + "°" : "--", L, 234, 40, GREEN, true, 0);
        text(c, wText.isEmpty() ? "--" : wText, L + 84f, 214, 16, BRIGHT, true, 0);
        text(c, fit((wCity.isEmpty() ? "--" : wCity) + " ▸", 190f, 10.5f, false), L + 84f, 236, 10.5f, MID, false, 0);
        text(c, wUpdated.isEmpty() ? "" : (wUpdated + " 更新"), R, 236, 9, DIM, false, 2);
        String[] ml = {"湿度", "风速", "体感"};
        String[] mv = {wHumidity + "%", String.format(Locale.US, "%.1f m/s", wWindSpeed), wFeels + "°"};
        for (int i = 0; i < 3; i++) {
            float x = L + i * 151f;
            rectStroke(c, x, 248, 138, 50, LINE, 1);
            text(c, ml[i], x + 69f, 266, 9.5f, MID, false, 1);
            text(c, mv[i], x + 69f, 289, 13.5f, BRIGHT, true, 1);
        }
        line(c, L, 312, R, 312, LINE, 1);
        text(c, "// 逐小时", L, 334, 10.5f, MID, false, 0);
        int nh = Math.min(8, Math.max(1, wHours.size()));
        text(c, "未来 " + (wHours.isEmpty() ? 0 : wHours.size()) + " 小时", R, 334, 9, DIM, false, 2);
        if (wHours.isEmpty()) {
            text(c, "暂无逐小时数据", 240, 376, 10.5f, DIM, false, 1);
        } else {
            float cw = 440f / nh;
            for (int i = 0; i < nh; i++) {
                HourItem it = wHours.get(i);
                float cx = L + (i + 0.5f) * cw;
                text(c, it.time, cx, 356, 10, MID, false, 1);
                drawWIcon(c, it.kind, cx, 376, 6f, GREEN);
                text(c, it.temp + "°", cx, 400, 11.5f, BRIGHT, false, 1);
            }
        }
        line(c, L, 414, R, 414, LINE, 1);
        text(c, "// 未来 3 天", L, 436, 10.5f, MID, false, 0);
        text(c, "高温 / 低温", R, 436, 9, DIM, false, 2);
        String[] dayNames = {"今天", "明天", "后天"};
        if (wDays.isEmpty()) {
            text(c, "暂无预报数据", 240, 486, 10.5f, DIM, false, 1);
        } else {
            for (int i = 0; i < Math.min(3, wDays.size()); i++) {
                DayItem it = wDays.get(i);
                float by = 466f + i * 32f;
                text(c, dayNames[i], L, by, 12.5f, BRIGHT, true, 0);
                text(c, it.date, L + 52f, by, 9.5f, DIM, false, 0);
                drawWIcon(c, it.kind, L + 168f, by - 4f, 6f, GREEN);
                text(c, it.text, L + 192f, by, 11.5f, MID, false, 0);
                text(c, it.max + "° / " + it.min + "°", R, by, 12.5f, BRIGHT, false, 2);
            }
        }
        line(c, L, 554, R, 554, LINE, 1);
        text(c, "// 定时器", L, 576, 10.5f, MID, false, 0);
        text(c, "闹钟", L, 604, 11, MID, false, 0);
        text(c, nextAlarmText(), L + 52f, 604, 12.5f, BRIGHT, true, 0);
        text(c, "倒计时", L, 632, 11, MID, false, 0);
        text(c, cdTotal > 0 || cdRunning ? fmtHMS(cdDisplaySec()) : "--:--:--", L + 62f, 632, 12.5f, GREEN, true, 0);
        text(c, cdRunning ? "进行中" : (cdTotal > 0 && cdRemain < cdTotal ? "已暂停" : "未开始"), R, 632, 9, MID, false, 2);
        drawDetailFooter(c, 480f, 780);
    }

    private void drawAlarmTabPortLegacy(Canvas c) {
        float L = 20f, R = 460f;
        text(c, "// 电脑端闹钟", L, 104, 10.5f, MID, false, 0);
        text(c, "到点在电脑响铃 + 面板弹窗", R, 104, 9, DIM, false, 2);
        for (int i = 0; i < 3; i++) {
            float y = 114f + i * 74f;
            if (i < alarms.size()) {
                drawAlarmCard(c, L, y, 440, 66, alarms.get(i),
                        ("al_edit:" + i).equals(detailTarget) || ("al_toggle:" + i).equals(detailTarget) || ("al_del:" + i).equals(detailTarget),
                        24f, 9.5f);
            } else {
                rectStroke(c, L, y, 440, 66, LINE, 1);
                text(c, "空位 · 点下方添加", 240, y + 38f, 9.5f, DIM, false, 1);
            }
        }
        rectStroke(c, L, 336, 440, 42, MID, 1);
        corner(c, L, 336, 1, 1, 10, BRIGHT, 2);
        corner(c, R, 378, -1, -1, 10, BRIGHT, 2);
        text(c, "+ 添加闹钟", 240, 364, 14, BRIGHT, true, 1);
        text(c, "// 编辑时间", L, 398, 10.5f, MID, false, 0);
        text(c, alarmEditId.isEmpty() ? "新建" : "编辑中", R, 398, 9, DIM, false, 2);
        rectStroke(c, L, 406, 440, 224, LINE, 1);
        drawHourStepper(c, 150, 440, 490, 506, 40, 30, "时", String.format(Locale.US, "%02d", aeHour), false);
        drawHourStepper(c, 330, 440, 490, 506, 40, 30, "分", String.format(Locale.US, "%02d", aeMin), false);
        text(c, "重复", 70, 562, 10, MID, false, 0);
        drawRepeatPill(c, 290, 544, 130, 28);
        drawABtn(c, 70, 586, 140, 38, "取消", false, 13);
        drawABtn(c, 270, 586, 140, 38, "保存", true, 13);
        text(c, "到点：电脑循环播放系统提示音", L, 660, 10, MID, false, 0);
        text(c, "面板任意页面弹小窗：停止 / 稍后 5 分钟（单次只有停止）", L, 682, 10, MID, false, 0);
        drawDetailFooter(c, 480f, 780);
    }

    private void drawCountdownTabPortLegacy(Canvas c) {
        float L = 20f, R = 460f;
        text(c, "// 电脑端倒计时", L, 104, 10.5f, MID, false, 0);
        text(c, "与面板同步", R, 104, 9, DIM, false, 2);
        text(c, fmtHMS(cdDisplaySec()), 240, 180, 48, GREEN, true, 1);
        text(c, cdStatusText(), 240, 206, 10.5f, MID, false, 1);
        float bw = (440f - 25f) / 6f, gap = 5f;
        for (int i = 0; i < 6; i++) {
            float x = L + i * (bw + gap);
            boolean on = !cdRunning && customSec == CD_PRESETS[i];
            if (on) {
                rectFill(c, x, 224, bw, 36, GREEN);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 247, 12, BG, true, 1);
            } else {
                rectStroke(c, x, 224, bw, 36, MID, 1);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 247, 12, MID, false, 1);
            }
        }
        rectStroke(c, L, 276, 440, 186, LINE, 1);
        text(c, "自定义时间", L + 16f, 300, 10, MID, false, 0);
        text(c, "时 / 分 / 秒", R - 16f, 300, 9, DIM, false, 2);
        String[] labs = {"时", "分", "秒"};
        String[] vals = {
            String.format(Locale.US, "%02d", customSec / 3600),
            String.format(Locale.US, "%02d", (customSec % 3600) / 60),
            String.format(Locale.US, "%02d", customSec % 60)
        };
        for (int i = 0; i < 3; i++) {
            drawHourStepper(c, 105f + i * 135f, 328, 368, 382, 40, 32, labs[i], vals[i], false);
        }
        drawABtn(c, 33, 474, 150, 50, "开始", true, 14);
        drawABtn(c, 195, 474, 124, 50, "暂停", false, 13);
        drawABtn(c, 331, 474, 116, 50, "重置", false, 13);
        text(c, "到点：电脑响铃 + 面板弹小窗 · 只有「停止」", L, 552, 10, MID, false, 0);
        text(c, "离开此页倒计时继续，重新进入同步剩余时间", L, 574, 10, MID, false, 0);
        line(c, L, 596, R, 596, LINE, 1);
        text(c, "// 运行状态", L, 614, 10.5f, MID, false, 0);
        text(c, "电脑端", L, 644, 11, MID, false, 0);
        String runTxt;
        if (cdRunning) runTxt = "计时中 · 剩余 " + fmtHMS(cdRemain);
        else if (cdTotal > 0 && cdRemain < cdTotal) runTxt = "已暂停 · 剩余 " + fmtHMS(cdRemain);
        else runTxt = "未开始";
        text(c, runTxt, L + 70f, 644, 12.5f, cdRunning ? GREEN : BRIGHT, true, 0);
        text(c, "已设定", L, 676, 11, MID, false, 0);
        text(c, cdTotal > 0 ? fmtHMS(cdTotal) : "--:--:--", L + 70f, 676, 12.5f, BRIGHT, false, 0);
        drawDetailFooter(c, 480f, 780);
    }

    private void drawTimeLand(Canvas c, float W) {
        drawDetailHeader(c, W, "时间 · 天气");
        float L = 24f, split = W / 2f, colR = split - 12f, x0 = split + 12f, R = W - 24f;
        float wL = colR - L, wR = R - x0;
        drawDetailTabs(c, L, 54, wL, timeTab, 32);
        if (timeTab == 0) drawClockLand(c, W, L, R, colR, x0, wL, wR);
        else if (timeTab == 1) drawAlarmTabLand(c, W, L, R, colR, x0, wL, wR);
        else drawCountdownTabLand(c, W, L, R, colR, x0, wL, wR);
    }

    private void drawClockLand(Canvas c, float W, float L, float R, float colR, float x0, float wL, float wR) {
        String ct = clockStr();
        text(c, ct, L, 146, 52, GREEN, true, 0);
        text(c, ":" + nowSeconds(), L + measure(ct, 52, true) + 2f, 146, 20, MID, true, 0);
        text(c, dateLineStr(), L, 170, 12, MID, false, 0);
        text(c, haveWeather ? wTemp + "°" : "--", L, 228, 42, GREEN, true, 0);
        text(c, wText.isEmpty() ? "--" : wText, L + 92f, 208, 18, BRIGHT, true, 0);
        text(c, fit((wCity.isEmpty() ? "--" : wCity) + " ▸", 200f, 11.5f, false), L + 92f, 230, 11.5f, MID, false, 0);
        text(c, wUpdated.isEmpty() ? "" : (wUpdated + " 更新"), colR, 230, 9.5f, DIM, false, 2);
        String[] ml = {"湿度", "风速", "体感"};
        String[] mv = {wHumidity + "%", String.format(Locale.US, "%.1f m/s", wWindSpeed), wFeels + "°"};
        float mw = (wL - 24f) / 3f;
        for (int i = 0; i < 3; i++) {
            float mx = L + i * (mw + 12f);
            rectStroke(c, mx, 242, mw, 58, LINE, 1);
            text(c, ml[i], mx + mw / 2f, 262, 10, MID, false, 1);
            text(c, mv[i], mx + mw / 2f, 288, 14, BRIGHT, true, 1);
        }
        text(c, "// 定时器", L, 326, 10.5f, MID, false, 0);
        text(c, "闹钟", L, 354, 11, MID, false, 0);
        text(c, nextAlarmText(), L + 52f, 354, 13, BRIGHT, true, 0);
        text(c, "倒计时", L, 382, 11, MID, false, 0);
        text(c, cdTotal > 0 || cdRunning ? fmtHMS(cdDisplaySec()) : "--:--:--", L + 62f, 382, 13, GREEN, true, 0);
        text(c, cdRunning ? "进行中" : (cdTotal > 0 && cdRemain < cdTotal ? "已暂停" : "未开始"), colR, 382, 9, MID, false, 2);
        // right column: hourly + 3-day
        text(c, "// 逐小时", x0, 70, 10.5f, MID, false, 0);
        int maxCols = wR >= 460f ? 8 : 6;
        int ncol = Math.min(maxCols, wHours.size());
        text(c, "未来 " + ncol + " 小时", R, 70, 9, DIM, false, 2);
        if (ncol <= 0) {
            text(c, "暂无逐小时数据", x0 + wR / 2f, 120, 10.5f, DIM, false, 1);
        } else {
            float cw = wR / ncol;
            for (int i = 0; i < ncol; i++) {
                HourItem it = wHours.get(i);
                float cx = x0 + (i + 0.5f) * cw;
                text(c, it.time, cx, 96, 10.5f, MID, false, 1);
                drawWIcon(c, it.kind, cx, 118, 6.5f, GREEN);
                text(c, it.temp + "°", cx, 144, 12, BRIGHT, false, 1);
            }
        }
        line(c, x0, 158, R, 158, LINE, 1);
        text(c, "// 未来 3 天", x0, 184, 10.5f, MID, false, 0);
        text(c, "高温 / 低温", R, 184, 9, DIM, false, 2);
        String[] dayNames = {"今天", "明天", "后天"};
        if (wDays.isEmpty()) {
            text(c, "暂无预报数据", x0 + wR / 2f, 260, 10.5f, DIM, false, 1);
        } else {
            for (int i = 0; i < Math.min(3, wDays.size()); i++) {
                DayItem it = wDays.get(i);
                float by = 218f + i * 44f;
                text(c, dayNames[i], x0, by, 13, BRIGHT, true, 0);
                text(c, it.date, x0 + 48f, by, 10, DIM, false, 0);
                drawWIcon(c, it.kind, x0 + wR * 0.44f, by - 4f, 6.5f, GREEN);
                text(c, it.text, x0 + wR * 0.52f, by, 12, MID, false, 0);
                text(c, it.max + "° / " + it.min + "°", R, by, 13, BRIGHT, false, 2);
            }
        }
        line(c, x0, 332, R, 332, LINE, 1);
        text(c, wUpdated.isEmpty() ? "" : ("更新 " + wUpdated + " · 数据来自电脑端"), R, 356, 9, DIM, false, 2);
        drawDetailFooter(c, W, 466);
    }

    private void drawAlarmTabLand(Canvas c, float W, float L, float R, float colR, float x0, float wL, float wR) {
        for (int i = 0; i < 3; i++) {
            float y = 102f + i * 76f;
            if (i < alarms.size()) {
                drawAlarmCard(c, L, y, wL, 68, alarms.get(i),
                        ("al_edit:" + i).equals(detailTarget) || ("al_toggle:" + i).equals(detailTarget) || ("al_del:" + i).equals(detailTarget),
                        26f, 10f);
            } else {
                rectStroke(c, L, y, wL, 68, LINE, 1);
                text(c, "空位 · 点下方添加", L + wL / 2f, y + 40f, 10, DIM, false, 1);
            }
        }
        rectStroke(c, L, 334, wL, 46, MID, 1);
        corner(c, L, 334, 1, 1, 10, BRIGHT, 2);
        corner(c, L + wL, 380, -1, -1, 10, BRIGHT, 2);
        text(c, "+ 添加闹钟", L + wL / 2f, 363, 14, BRIGHT, true, 1);
        text(c, "// 编辑时间", x0, 70, 10.5f, MID, false, 0);
        text(c, alarmEditId.isEmpty() ? "新建 · 用 - / + 调整" : "编辑中 · 用 - / + 调整", R, 70, 9, DIM, false, 2);
        rectStroke(c, x0, 82, wR, 242, LINE, 1);
        drawHourStepper(c, x0 + wR * 0.25f, 110, 170, 190, 40, 36, "时", String.format(Locale.US, "%02d", aeHour), false);
        drawHourStepper(c, x0 + wR * 0.75f, 110, 170, 190, 40, 36, "分", String.format(Locale.US, "%02d", aeMin), false);
        text(c, "重复", x0 + 24f, 256, 10, MID, false, 0);
        drawRepeatPill(c, x0 + wR - 134f, 236, 110, 30);
        float bw = Math.min(170f, (wR - 48f) / 2f);
        float bx = x0 + (wR - (2 * bw + 24f)) / 2f;
        drawABtn(c, bx, 274, bw, 42, "取消", false, 13);
        drawABtn(c, bx + bw + 24f, 274, bw, 42, "保存", true, 13);
        text(c, "到点：电脑循环播放系统提示音", x0, 352, 10, MID, false, 0);
        text(c, "面板任意页面弹小窗：停止 / 稍后 5 分钟（单次只有停止）", x0, 376, 10, MID, false, 0);
        drawDetailFooter(c, W, 466);
    }

    private void drawCountdownTabLand(Canvas c, float W, float L, float R, float colR, float x0, float wL, float wR) {
        float lc = (L + colR) / 2f;
        text(c, fmtHMS(cdDisplaySec()), lc, 162, wL < 400f ? 46 : 50, GREEN, true, 1);
        text(c, cdStatusText(), lc, 186, 10.5f, MID, false, 1);
        float gap = 5f;
        float bw = (wL - gap * 5) / 6f;
        for (int i = 0; i < 6; i++) {
            float x = L + i * (bw + gap);
            boolean on = !cdRunning && customSec == CD_PRESETS[i];
            if (on) {
                rectFill(c, x, 200, bw, 38, GREEN);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 224, bw < 70f ? 12 : 13, BG, true, 1);
            } else {
                rectStroke(c, x, 200, bw, 38, MID, 1);
                text(c, CD_PRESET_LABELS[i], x + bw / 2f, 224, bw < 70f ? 12 : 13, MID, false, 1);
            }
        }
        float gapc = 10f, avail = wL - 2 * gapc;
        float[] widths = {avail * 0.391f, avail * 0.3045f, avail * 0.3045f};
        String[] cl = {"开始", "暂停", "重置"};
        float bx = L;
        for (int i = 0; i < 3; i++) {
            drawABtn(c, bx, 262, widths[i], 56, cl[i], i == 0, i == 0 ? 15 : 14);
            bx += widths[i] + gapc;
        }
        text(c, "到点：电脑响铃 + 面板弹小窗 · 只有「停止」", L, 352, 10, MID, false, 0);
        text(c, "离开此页倒计时继续，重新进入同步剩余时间", L, 376, 10, MID, false, 0);
        text(c, "// 自定义时间", x0, 70, 10.5f, MID, false, 0);
        text(c, "时 / 分 / 秒", R, 70, 9, DIM, false, 2);
        rectStroke(c, x0, 82, wR, 196, LINE, 1);
        String[] labs = {"时", "分", "秒"};
        String[] vals = {
            String.format(Locale.US, "%02d", customSec / 3600),
            String.format(Locale.US, "%02d", (customSec % 3600) / 60),
            String.format(Locale.US, "%02d", customSec % 60)
        };
        for (int i = 0; i < 3; i++) {
            drawHourStepper(c, x0 + wR * (i * 0.3333f + 0.1667f), 110, 168, 188, 40, 36, labs[i], vals[i], false);
        }
        text(c, "// 运行状态", x0, 306, 10.5f, MID, false, 0);
        text(c, "电脑端", x0, 340, 11, MID, false, 0);
        String runTxt;
        if (cdRunning) runTxt = "计时中 · 剩余 " + fmtHMS(cdRemain);
        else if (cdTotal > 0 && cdRemain < cdTotal) runTxt = "已暂停 · 剩余 " + fmtHMS(cdRemain);
        else runTxt = "未开始";
        text(c, runTxt, x0 + 70f, 340, 13, cdRunning ? GREEN : BRIGHT, true, 0);
        text(c, "已设定", x0, 372, 11, MID, false, 0);
        text(c, cdTotal > 0 ? fmtHMS(cdTotal) : "--:--:--", x0 + 70f, 372, 13, BRIGHT, false, 0);
        text(c, "状态每秒从电脑端同步", x0, 404, 9.5f, DIM, false, 0);
        drawDetailFooter(c, W, 466);
    }

    // ---------------- MUSIC detail ----------------
    private String sourceLabel() {
        if ("cloudmusic".equals(mSource)) return "网易云";
        if ("terminal_radio".equals(mSource)) return "终端电台";
        if ("mineradio".equals(mSource)) return "米游社电台";
        return (mSource == null || mSource.isEmpty()) ? "--" : mSource;
    }

    private void drawCoverArt(Canvas c, float x, float y, float size) {
        float cx = x + size / 2f;
        rectFill(c, x, y, size, size, 0xFF07130C);
        rectStroke(c, x, y, size, size, LINE, 1);
        if (coverBmp != null && !coverBmp.isRecycled()) {
            ColorMatrix cm = new ColorMatrix(new float[]{
                    0.28f, 0.50f, 0.14f, 0, 0,
                    0.42f, 0.88f, 0.22f, 0, 0,
                    0.28f, 0.50f, 0.14f, 0, 0,
                    0, 0, 0, 1, 0
            });
            coverPaint.setColorFilter(new ColorMatrixColorFilter(cm));
            c.drawBitmap(coverBmp, null, new RectF(x, y, x + size, y + size), coverPaint);
        } else {
            float rr = size * 0.2f;
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(1.4f);
            lp.setColor(GREEN);
            c.drawCircle(cx, y + size * 0.42f, rr, lp);
            line(c, x + 6, y + size * 0.68f, x + size - 6, y + size * 0.68f, DIM, 1);
            Path p = new Path();
            p.moveTo(x + 6, y + size - 10);
            p.lineTo(x + size * 0.24f, y + size * 0.70f);
            p.lineTo(x + size * 0.42f, y + size * 0.82f);
            p.lineTo(x + size * 0.64f, y + size * 0.62f);
            p.lineTo(x + size * 0.86f, y + size * 0.80f);
            p.lineTo(x + size - 6, y + size - 6);
            lp.setColor(MID);
            lp.setStrokeWidth(2f);
            lp.setStrokeJoin(Paint.Join.ROUND);
            c.drawPath(p, lp);
            text(c, fit(mAlbum.isEmpty() ? "NO COVER" : mAlbum, size - 20f, 8.5f, false), x + 10, y + size - 10, 8.5f, MID, false, 0);
            text(c, fit(mArtist.isEmpty() ? "--" : mArtist, size - 90f, 8.5f, false), x + size - 10, y + size - 10, 8.5f, MID, false, 2);
        }
        corner(c, x, y, 1, 1, 12, BRIGHT, 2);
        corner(c, x + size, y, -1, 1, 12, BRIGHT, 2);
        corner(c, x, y + size, 1, -1, 12, BRIGHT, 2);
        corner(c, x + size, y + size, -1, -1, 12, BRIGHT, 2);
    }

    private int lyricCurrentIndex() {
        if (lyricLines == null || lyricLines.isEmpty()) return -1;
        int idx = 0;
        for (int i = 0; i < lyricLines.size(); i++) {
            if (lyricLines.get(i).t <= mPos + 0.4f) idx = i;
            else break;
        }
        return idx;
    }

    private void drawLyrics5(Canvas c, float cx, float[] ys, float[] sizes, float maxW, float trGap, float trSize) {
        int cur = lyricCurrentIndex();
        String curTr = "";
        for (int off = -2; off <= 2; off++) {
            int i = cur + off;
            int slot = off + 2;
            String s = "";
            int col = off == 0 ? BRIGHT : (Math.abs(off) == 1 ? MID : DIM);
            float size = sizes[slot];
            if (cur >= 0 && i >= 0 && i < lyricLines.size()) {
                s = lyricLines.get(i).text;
                if (off == 0) curTr = lyricLines.get(i).tr;
            } else if (cur < 0 && off == 0) {
                s = haveMedia ? (mPlaying ? "♪ 暂无歌词" : "— 已暂停 —") : "— 暂无播放 —";
            }
            if (off == 0 && !s.isEmpty() && cur >= 0) s = "▸ " + s;
            if (!s.isEmpty()) {
                text(c, fit(s, maxW, size, off == 0), cx, ys[slot], size, col, off == 0, 1);
            }
        }
        if (curTr != null && !curTr.isEmpty()) {
            float ty = ys[2] + trGap;
            text(c, fit(curTr, maxW, trSize, false), cx, ty, trSize, MID, false, 1);
        }
    }

    private void drawSpectrumBars(Canvas c, float x, float w, float baseY, float maxH) {
        float gap = w >= 420f ? 8f : 5f;
        float bw = (w - 15 * gap) / 16f;
        line(c, x - 2, baseY, x + w + 2, baseY, DIM, 1);
        for (int i = 0; i < 16; i++) {
            float v = (specBands != null && i < specBands.length) ? clampF(specBands[i], 0f, 1f) : 0f;
            float bh = 4f + v * maxH;
            float bx = x + i * (bw + gap);
            rectFill(c, bx, baseY - bh, bw, bh, GREEN);
            line(c, bx, baseY - bh - 4f, bx + bw, baseY - bh - 4f, BRIGHT, 2);
        }
    }

    private void drawCassettePanel(Canvas c, float x, float y, float w, float h) {
        rectStroke(c, x, y, w, h, LINE, 1);
        text(c, "TAPE", x + 12f, y + 16f, 8.5f, DIM, false, 0);
        float cx = x + w / 2f, rcy = y + h / 2f;
        float rrad = Math.min(21f, h * 0.32f);
        float spacing = w * 0.18f;
        float ang = (mPos * 1.8f) % (float) (Math.PI * 2);
        if (!mPlaying) ang = 0.3f;
        for (int side = -1; side <= 1; side += 2) {
            float rcx2 = cx + side * spacing;
            lp.setStyle(Paint.Style.STROKE);
            lp.setStrokeWidth(1.4f);
            lp.setColor(GREEN);
            c.drawCircle(rcx2, rcy, rrad, lp);
            lp.setStrokeWidth(1f);
            lp.setColor(MID);
            c.drawCircle(rcx2, rcy, rrad * 0.45f, lp);
            for (int k = 0; k < 3; k++) {
                double a = k * Math.PI * 2 / 3 + ang * (side < 0 ? 1 : -1);
                line(c, rcx2 + (float) Math.cos(a) * rrad * 0.45f, rcy + (float) Math.sin(a) * rrad * 0.45f,
                        rcx2 + (float) Math.cos(a) * rrad * 0.9f, rcy + (float) Math.sin(a) * rrad * 0.9f, MID, 1);
            }
            dot(c, rcx2, rcy, 3.2f, GREEN, true);
        }
        text(c, abSide ? "B面" : "A面", cx, rcy + 4f, 11.5f, BRIGHT, true, 1);
    }

    private void drawMusicKeys(Canvas c, float x0, float w, float y, float h, float gap) {
        float avail = w - 4 * gap;
        float[] fr = {0.19f, 0.27f, 0.19f, 0.19f, 0.16f};
        String[] keys = {"mu_prev", "mu_toggle", "mu_next", "mu_fav", "mu_side"};
        String[] caps = {"PREV", "PLAY", "NEXT", "FAV", "SIDE"};
        float kx = x0;
        for (int i = 0; i < 5; i++) {
            float kw = avail * fr[i];
            boolean pressed = keys[i].equals(detailTarget);
            rectStroke(c, kx, y, kw, h, MID, 1);
            if (pressed) rectFill(c, kx + 1, y + 1, kw - 2, h - 2, 0x1F56FF8A);
            corner(c, kx, y, 1, 1, 9, BRIGHT, 2);
            corner(c, kx, y, 1, 1, 9, BRIGHT, 2);
            corner(c, kx + kw, y + h, -1, -1, 9, BRIGHT, 2);
            float cx = kx + kw / 2f, cy = y + h / 2f;
            if (i == 0) iconPrev(c, cx, cy, BRIGHT);
            else if (i == 1) {
                if (haveMedia && mPlaying) iconPause(c, cx, cy, GREEN);
                else iconPlay(c, cx, cy, GREEN);
            } else if (i == 2) iconNext(c, cx, cy, BRIGHT);
            else if (i == 3) iconHeart(c, cx, cy, 10f, GREEN, haveMedia && mLiked);
            else text(c, "A/B", cx, cy + 4f, 12, MID, true, 1);
            text(c, caps[i], cx, y + h + 14f, 8, DIM, false, 1);
            kx += kw + gap;
        }
    }

    private void drawMusicProgress(Canvas c, float x0, float x1, float y, float labelY) {
        line(c, x0, y, x1, y, DIM, 2);
        float frac = mediaFrac();
        float kx = x0 + frac * (x1 - x0);
        line(c, x0, y, kx, y, GREEN, 2);
        dot(c, kx, y, 4.5f, GREEN, true);
        text(c, fmtDur(mPos), x0, labelY, 10.5f, MID, false, 0);
        text(c, fmtDur(mDur), x1, labelY, 10.5f, MID, false, 2);
        text(c, "只读进度", (x0 + x1) / 2f, labelY, 8.5f, DIM, false, 1);
    }

    private void drawMusicPortTall(Canvas c) {
        drawDetailHeader(c, 480f, "NOW PLAYING");
        float L = 20f, R = 460f;
        drawCoverArt(c, 140, 62, 200);
        String titleTxt = haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放";
        text(c, fit("♪ " + titleTxt, 430f, 26, true), 240, 314, 26, BRIGHT, true, 1);
        text(c, fit(mArtist.isEmpty() ? "--" : mArtist, 420, 14, true), 240, 340, 14, MID, true, 1);
        text(c, fit(mAlbum.isEmpty() ? "--" : mAlbum, 190, 10.5f, false), L, 362, 10.5f, DIM, false, 0);
        text(c, sourceLabel(), R, 362, 10, MID, false, 2);
        drawLyrics5(c, 240, new float[]{398, 428, 466, 502, 532},
                new float[]{11.5f, 12.5f, 18, 12.5f, 11.5f}, 430, 16f, 10.5f);
        text(c, "// SPECTRUM", L, 568, 10, MID, false, 0);
        text(c, "实时 · 电脑端回环", R, 568, 9, DIM, false, 2);
        drawSpectrumBars(c, 34, 412, 662, 60);
        drawCassettePanel(c, 60, 688, 360, 86);
        drawMusicKeys(c, L, 440, 790, 56, 8);
        drawMusicProgress(c, L, R, 900, 924);
        drawDetailFooter(c, 480f, 1036);
    }

    private void drawMusicPortLegacy(Canvas c) {
        drawDetailHeader(c, 480f, "NOW PLAYING");
        float L = 20f, R = 460f;
        drawCoverArt(c, 170, 52, 140);
        String titleTxt = haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放";
        text(c, fit("♪ " + titleTxt, 430f, 20, true), 240, 218, 20, BRIGHT, true, 1);
        text(c, fit(mArtist.isEmpty() ? "--" : mArtist, 420, 12, true), 240, 240, 12, MID, true, 1);
        text(c, fit(mAlbum.isEmpty() ? "--" : mAlbum, 120, 9, false), 170, 258, 9, DIM, false, 0);
        text(c, sourceLabel(), 310, 258, 9, MID, false, 2);
        drawLyrics5(c, 240, new float[]{282, 304, 334, 364, 384},
                new float[]{10.5f, 11.5f, 16, 11.5f, 10.5f}, 430, 13f, 9.5f);
        text(c, "// SPECTRUM", L, 408, 10, MID, false, 0);
        text(c, "实时 · 电脑端回环", R, 408, 9, DIM, false, 2);
        drawSpectrumBars(c, L, 440, 468, 40);
        drawCassettePanel(c, L, 478, 440, 64);
        drawMusicKeys(c, L, 440, 550, 46, 6);
        drawMusicProgress(c, L, R, 636, 656);
        drawDetailFooter(c, 480f, 780);
    }

    private void drawMusicLand(Canvas c, float W) {
        drawDetailHeader(c, W, "NOW PLAYING");
        float L = 24f, R = W - 24f, gap = 16f;
        float pw = (R - L - gap) / 2f;
        float py0 = 50f, ph = 342f;
        float lx0 = L, rx0 = L + pw + gap, ly1 = py0 + ph;
        for (int pi = 0; pi < 2; pi++) {
            float px_ = pi == 0 ? lx0 : rx0;
            rectStroke(c, px_, py0, pw, ph, LINE, 1);
            corner(c, px_, py0, 1, 1, 10, MID, 2);
            corner(c, px_ + pw, py0, -1, 1, 10, MID, 2);
            corner(c, px_, ly1, 1, -1, 10, MID, 2);
            corner(c, px_ + pw, ly1, -1, -1, 10, MID, 2);
        }
        // left panel: cover + info + cassette
        float lc = lx0 + pw / 2f;
        float cs = pw >= 460f ? 158f : 140f;
        float cx0 = lc - cs / 2f, cy0 = py0 + 12f;
        drawCoverArt(c, cx0, cy0, cs);
        float ty = cy0 + cs + 28f;
        String titleTxt = haveMedia && !mTitle.isEmpty() ? mTitle : "暂无播放";
        text(c, "♪ " + fit(titleTxt, pw - 24f, 21, true), lc, ty, 21, BRIGHT, true, 1);
        text(c, fit(mArtist.isEmpty() ? "--" : mArtist, pw - 24f, 12.5f, true), lc, ty + 22f, 12.5f, MID, true, 1);
        text(c, fit(mAlbum.isEmpty() ? "--" : mAlbum, cs * 0.6f, 9, false), cx0, ty + 42f, 9, DIM, false, 0);
        text(c, sourceLabel(), cx0 + cs, ty + 42f, 9, MID, false, 2);
        float py = ty + 54f;
        drawCassettePanel(c, lx0 + 10f, py, pw - 20f, ly1 - 12f - py);
        // right panel: lyrics + spectrum + keys
        float rc = rx0 + pw / 2f;
        drawLyrics5(c, rc, new float[]{py0 + 30f, py0 + 56f, py0 + 94f, py0 + 126f, py0 + 152f},
                new float[]{11.5f, 12.5f, 17, 12.5f, 11.5f}, pw - 24f, 15f, 10.5f);
        text(c, "// SPECTRUM", rx0 + 10f, py0 + 176f, 10, MID, false, 0);
        text(c, "实时 · 电脑端回环", rx0 + pw - 10f, py0 + 176f, 9, DIM, false, 2);
        drawSpectrumBars(c, rx0 + 10f, pw - 20f, py0 + 252f, 50f);
        drawMusicKeys(c, rx0 + 10f, pw - 20f, py0 + 266f, 52f, 8f);
        drawMusicProgress(c, L, R, 414, 438);
        drawDetailFooter(c, W, 466);
    }

    // ---------------- detail hit testing & taps ----------------
    private static boolean inRect(float x, float y, float rx, float ry, float rw, float rh) {
        return x >= rx && x <= rx + rw && y >= ry && y <= ry + rh;
    }

    private String hitDetail(float x, float y) {
        if (inRect(x, y, 0, 0, 190, 44)) return "dt_back";
        if (land) return hitDetailLand(x, y, LW);
        if (tall) return hitDetailPortTall(x, y);
        return hitDetailPortLegacy(x, y);
    }

    private String hitDetailPortTall(float x, float y) {
        if (detail == DT_TIME) {
            float tw = (440f - 10f) / 3f;
            if (y >= 56 && y <= 90) {
                for (int i = 0; i < 3; i++) {
                    float tx = 20f + i * (tw + 5f);
                    if (x >= tx && x <= tx + tw) return "dt_tab:" + i;
                }
                return null;
            }
            if (timeTab == 0) {
                if (inRect(x, y, 140f, 294f, 210f, 36f)) return "loc_open";
                return null;
            }
            if (timeTab == 1) {
                for (int i = 0; i < 3; i++) {
                    float cy0 = 144f + i * 106f;
                    if (inRect(x, y, 20, cy0, 440, 90)) {
                        if (i >= alarms.size()) return null;
                        if (inRect(x, y, 460f - 120f, cy0 + 45f - 13f, 50, 26)) return "al_toggle:" + i;
                        if (inRect(x, y, 460f - 56f, cy0 + 45f - 16f, 38, 32)) return "al_del:" + i;
                        return "al_edit:" + i;
                    }
                }
                if (inRect(x, y, 20, 478, 440, 54)) return "al_add";
                int[] cols = {140, 340};
                for (int i = 0; i < 2; i++) {
                    float cx = cols[i];
                    if (inRect(x, y, cx - 52, 706, 44, 34)) return i == 0 ? "ae_h-" : "ae_m-";
                    if (inRect(x, y, cx + 8, 706, 44, 34)) return i == 0 ? "ae_h+" : "ae_m+";
                }
                if (inRect(x, y, 300, 756, 120, 32)) return "ae_rep";
                if (inRect(x, y, 50, 800, 150, 42)) return "ae_cancel";
                if (inRect(x, y, 280, 800, 150, 42)) return "ae_save";
            } else if (timeTab == 2) {
                float bw = 66f, gap = 5.2f;
                float x0 = (480f - (bw * 6 + gap * 5)) / 2f;
                for (int i = 0; i < 6; i++) {
                    if (inRect(x, y, x0 + i * (bw + gap), 276, bw, 42)) return "cd_pre:" + i;
                }
                for (int i = 0; i < 3; i++) {
                    float cx = 105f + i * 135f;
                    if (inRect(x, y, cx - 52, 490, 44, 34)) return i == 0 ? "cd_h-" : (i == 1 ? "cd_m-" : "cd_s-");
                    if (inRect(x, y, cx + 8, 490, 44, 34)) return i == 0 ? "cd_h+" : (i == 1 ? "cd_m+" : "cd_s+");
                }
                if (inRect(x, y, 33, 588, 150, 58)) return "cd_start";
                if (inRect(x, y, 195, 588, 124, 58)) return "cd_pause";
                if (inRect(x, y, 331, 588, 116, 58)) return "cd_reset";
            }
        } else if (detail == DT_MUSIC) {
            float[] rects = musicKeyRects(20, 440, 790, 56, 8);
            String[] keys = {"mu_prev", "mu_toggle", "mu_next", "mu_fav", "mu_side"};
            for (int i = 0; i < 5; i++) {
                if (inRect(x, y, rects[i * 3], rects[i * 3 + 1], rects[i * 3 + 2], 56)) return keys[i];
            }
        }
        return null;
    }

    private String hitDetailPortLegacy(float x, float y) {
        if (detail == DT_TIME) {
            float tw = (440f - 10f) / 3f;
            if (y >= 50 && y <= 82) {
                for (int i = 0; i < 3; i++) {
                    float tx = 20f + i * (tw + 5f);
                    if (x >= tx && x <= tx + tw) return "dt_tab:" + i;
                }
                return null;
            }
            if (timeTab == 0) {
                if (inRect(x, y, 104f, 212f, 200f, 34f)) return "loc_open";
                return null;
            }
            if (timeTab == 1) {
                for (int i = 0; i < 3; i++) {
                    float cy0 = 114f + i * 74f;
                    if (inRect(x, y, 20, cy0, 440, 66)) {
                        if (i >= alarms.size()) return null;
                        if (inRect(x, y, 460f - 120f, cy0 + 33f - 13f, 50, 26)) return "al_toggle:" + i;
                        if (inRect(x, y, 460f - 56f, cy0 + 33f - 16f, 38, 32)) return "al_del:" + i;
                        return "al_edit:" + i;
                    }
                }
                if (inRect(x, y, 20, 336, 440, 42)) return "al_add";
                int[] cols = {150, 330};
                for (int i = 0; i < 2; i++) {
                    float cx = cols[i];
                    if (inRect(x, y, cx - 48, 506, 40, 30)) return i == 0 ? "ae_h-" : "ae_m-";
                    if (inRect(x, y, cx + 8, 506, 40, 30)) return i == 0 ? "ae_h+" : "ae_m+";
                }
                if (inRect(x, y, 290, 544, 130, 28)) return "ae_rep";
                if (inRect(x, y, 70, 586, 140, 38)) return "ae_cancel";
                if (inRect(x, y, 270, 586, 140, 38)) return "ae_save";
            } else if (timeTab == 2) {
                float bw = (440f - 25f) / 6f;
                for (int i = 0; i < 6; i++) {
                    if (inRect(x, y, 20f + i * (bw + 5f), 224, bw, 36)) return "cd_pre:" + i;
                }
                for (int i = 0; i < 3; i++) {
                    float cx = 105f + i * 135f;
                    if (inRect(x, y, cx - 48, 382, 40, 32)) return i == 0 ? "cd_h-" : (i == 1 ? "cd_m-" : "cd_s-");
                    if (inRect(x, y, cx + 8, 382, 40, 32)) return i == 0 ? "cd_h+" : (i == 1 ? "cd_m+" : "cd_s+");
                }
                if (inRect(x, y, 33, 474, 150, 50)) return "cd_start";
                if (inRect(x, y, 195, 474, 124, 50)) return "cd_pause";
                if (inRect(x, y, 331, 474, 116, 50)) return "cd_reset";
            }
        } else if (detail == DT_MUSIC) {
            float[] rects = musicKeyRects(20, 440, 550, 46, 6);
            String[] keys = {"mu_prev", "mu_toggle", "mu_next", "mu_fav", "mu_side"};
            for (int i = 0; i < 5; i++) {
                if (inRect(x, y, rects[i * 3], rects[i * 3 + 1], rects[i * 3 + 2], 46)) return keys[i];
            }
        }
        return null;
    }

    private String hitDetailLand(float x, float y, float W) {
        float L = 24f, R = W - 24f, split = W / 2f, colR = split - 12f, x0 = split + 12f;
        float wL = colR - L, wR = R - x0;
        if (detail == DT_TIME) {
            float tw = (wL - 10f) / 3f;
            if (y >= 54 && y <= 86) {
                for (int i = 0; i < 3; i++) {
                    float tx = L + i * (tw + 5f);
                    if (x >= tx && x <= tx + tw) return "dt_tab:" + i;
                }
                return null;
            }
            if (timeTab == 0) {
                if (inRect(x, y, L + 92f, 206f, 220f, 34f)) return "loc_open";
                return null;
            }
            if (timeTab == 1) {
                for (int i = 0; i < 3; i++) {
                    float cy0 = 102f + i * 76f;
                    if (inRect(x, y, L, cy0, wL, 68)) {
                        if (i >= alarms.size()) return null;
                        if (inRect(x, y, L + wL - 120f, cy0 + 34f - 13f, 50, 26)) return "al_toggle:" + i;
                        if (inRect(x, y, L + wL - 56f, cy0 + 34f - 16f, 38, 32)) return "al_del:" + i;
                        return "al_edit:" + i;
                    }
                }
                if (inRect(x, y, L, 334, wL, 46)) return "al_add";
                float[] cols = {x0 + wR * 0.25f, x0 + wR * 0.75f};
                for (int i = 0; i < 2; i++) {
                    float cx = cols[i];
                    if (inRect(x, y, cx - 48, 190, 40, 36)) return i == 0 ? "ae_h-" : "ae_m-";
                    if (inRect(x, y, cx + 8, 190, 40, 36)) return i == 0 ? "ae_h+" : "ae_m+";
                }
                if (inRect(x, y, x0 + wR - 134f, 236, 110, 30)) return "ae_rep";
                float bw = Math.min(170f, (wR - 48f) / 2f);
                float bx = x0 + (wR - (2 * bw + 24f)) / 2f;
                if (inRect(x, y, bx, 274, bw, 42)) return "ae_cancel";
                if (inRect(x, y, bx + bw + 24f, 274, bw, 42)) return "ae_save";
            } else if (timeTab == 2) {
                float gap = 5f, bw = (wL - gap * 5) / 6f;
                for (int i = 0; i < 6; i++) {
                    if (inRect(x, y, L + i * (bw + gap), 200, bw, 38)) return "cd_pre:" + i;
                }
                float gapc = 10f, avail = wL - 2 * gapc;
                float[] widths = {avail * 0.391f, avail * 0.3045f, avail * 0.3045f};
                String[] cn = {"cd_start", "cd_pause", "cd_reset"};
                float bx = L;
                for (int i = 0; i < 3; i++) {
                    if (inRect(x, y, bx, 262, widths[i], 56)) return cn[i];
                    bx += widths[i] + gapc;
                }
                for (int i = 0; i < 3; i++) {
                    float cx = x0 + wR * (i * 0.3333f + 0.1667f);
                    if (inRect(x, y, cx - 48, 188, 40, 36)) return i == 0 ? "cd_h-" : (i == 1 ? "cd_m-" : "cd_s-");
                    if (inRect(x, y, cx + 8, 188, 40, 36)) return i == 0 ? "cd_h+" : (i == 1 ? "cd_m+" : "cd_s+");
                }
            }
        } else if (detail == DT_MUSIC) {
            float R2 = W - 24f, gap = 16f, pw = (R2 - L - gap) / 2f;
            float rx0 = L + pw + gap;
            float[] rects = musicKeyRects(rx0 + 10f, pw - 20f, 316, 52, 8f);
            String[] keys = {"mu_prev", "mu_toggle", "mu_next", "mu_fav", "mu_side"};
            for (int i = 0; i < 5; i++) {
                if (inRect(x, y, rects[i * 3], rects[i * 3 + 1], rects[i * 3 + 2], 52)) return keys[i];
            }
        }
        return null;
    }

    /** returns {x0, y0, width} * 5 for the music control keys. */
    private float[] musicKeyRects(float x0, float w, float y, float h, float gap) {
        float avail = w - 4 * gap;
        float[] fr = {0.19f, 0.27f, 0.19f, 0.19f, 0.16f};
        float[] out = new float[15];
        float kx = x0;
        for (int i = 0; i < 5; i++) {
            float kw = avail * fr[i];
            out[i * 3] = kx;
            out[i * 3 + 1] = y;
            out[i * 3 + 2] = kw;
            kx += kw + gap;
        }
        return out;
    }

    private void onDetailTap(String t) {
        if (t == null) return;
        if (t.equals("loc_open")) {
            openLocationDialog();
            return;
        }
        if (t.equals("dt_back")) {
            detailChanged(DT_NONE);
            invalidate();
            return;
        }
        if (t.startsWith("dt_tab:")) {
            try { timeTab = clamp(Integer.parseInt(t.substring(7)), 0, 2); } catch (Exception ignored) { }
            alarmEditing = false;
            alarmEditId = "";
            invalidate();
            return;
        }
        if (detail == DT_TIME) {
            if (t.startsWith("al_edit:")) {
                int idx;
                try { idx = Integer.parseInt(t.substring(8)); } catch (Exception ex) { idx = -1; }
                if (idx >= 0 && idx < alarms.size()) {
                    Alrm a = alarms.get(idx);
                    alarmEditId = a.id;
                    aeHour = a.hour;
                    aeMin = a.minute;
                    aeDaily = "daily".equals(a.repeat);
                    alarmEditing = true;
                    invalidate();
                }
            } else if (t.startsWith("al_toggle:")) {
                int idx;
                try { idx = Integer.parseInt(t.substring(10)); } catch (Exception ex) { idx = -1; }
                if (idx >= 0 && idx < alarms.size()) {
                    Alrm a = alarms.get(idx);
                    a.enabled = !a.enabled;
                    JSONObject o = new JSONObject();
                    try {
                        o.put("type", "alarm_toggle");
                        o.put("id", a.id);
                        o.put("enabled", a.enabled);
                    } catch (Exception ignored) { }
                    sendCmd(o);
                    invalidate();
                }
            } else if (t.startsWith("al_del:")) {
                int idx;
                try { idx = Integer.parseInt(t.substring(7)); } catch (Exception ex) { idx = -1; }
                if (idx >= 0 && idx < alarms.size()) {
                    String id = alarms.get(idx).id;
                    sendCmdId("alarm_delete", id);
                    if (id.equals(alarmEditId)) {
                        alarmEditId = "";
                        alarmEditing = false;
                    }
                    invalidate();
                }
            } else if (t.equals("al_add")) {
                alarmEditId = "";
                aeHour = 7;
                aeMin = 30;
                aeDaily = true;
                alarmEditing = true;
                invalidate();
            } else if (t.equals("ae_h-")) { aeHour = (aeHour + 23) % 24; invalidate(); }
            else if (t.equals("ae_h+")) { aeHour = (aeHour + 1) % 24; invalidate(); }
            else if (t.equals("ae_m-")) { aeMin = (aeMin + 59) % 60; invalidate(); }
            else if (t.equals("ae_m+")) { aeMin = (aeMin + 1) % 60; invalidate(); }
            else if (t.equals("ae_rep")) { aeDaily = !aeDaily; invalidate(); }
            else if (t.equals("ae_cancel")) {
                alarmEditId = "";
                alarmEditing = false;
                aeHour = 7;
                aeMin = 30;
                aeDaily = true;
                invalidate();
            } else if (t.equals("ae_save")) {
                JSONObject o = new JSONObject();
                try {
                    if (alarmEditId.isEmpty()) {
                        o.put("type", "alarm_add");
                        o.put("hour", aeHour);
                        o.put("minute", aeMin);
                        o.put("repeat", aeDaily ? "daily" : "once");
                        if (alarms.size() >= 3) {
                            if (cb != null) cb.onToast("最多 3 个闹钟");
                            return;
                        }
                    } else {
                        o.put("type", "alarm_update");
                        o.put("id", alarmEditId);
                        o.put("hour", aeHour);
                        o.put("minute", aeMin);
                        o.put("repeat", aeDaily ? "daily" : "once");
                    }
                } catch (Exception ignored) { }
                sendCmd(o);
                alarmEditId = "";
                alarmEditing = false;
                invalidate();
            } else if (t.startsWith("cd_pre:")) {
                int idx;
                try { idx = Integer.parseInt(t.substring(7)); } catch (Exception ex) { idx = -1; }
                if (idx >= 0 && idx < CD_PRESETS.length) {
                    customSec = CD_PRESETS[idx];
                    invalidate();
                }
            } else if (t.equals("cd_h-")) { adjustCustom(0, -1); invalidate(); }
            else if (t.equals("cd_h+")) { adjustCustom(0, 1); invalidate(); }
            else if (t.equals("cd_m-")) { adjustCustom(1, -1); invalidate(); }
            else if (t.equals("cd_m+")) { adjustCustom(1, 1); invalidate(); }
            else if (t.equals("cd_s-")) { adjustCustom(2, -1); invalidate(); }
            else if (t.equals("cd_s+")) { adjustCustom(2, 1); invalidate(); }
            else if (t.equals("cd_start")) {
                if (!cdRunning && cdTotal > 0 && cdRemain > 0 && cdRemain < cdTotal) {
                    sendCmdType("countdown_start");
                } else {
                    JSONObject o = new JSONObject();
                    try {
                        o.put("type", "countdown_set");
                        o.put("seconds", customSec);
                        o.put("start", true);
                    } catch (Exception ignored) { }
                    sendCmd(o);
                }
                invalidate();
            } else if (t.equals("cd_pause")) {
                sendCmdType("countdown_pause");
                invalidate();
            } else if (t.equals("cd_reset")) {
                sendCmdType("countdown_reset");
                invalidate();
            }
        } else if (detail == DT_MUSIC) {
            if (t.equals("mu_prev")) sendCmdType("media_prev");
            else if (t.equals("mu_toggle")) sendCmdType("media_toggle");
            else if (t.equals("mu_next")) sendCmdType("media_next");
            else if (t.equals("mu_fav")) sendCmdType("media_like");
            else if (t.equals("mu_side")) { abSide = !abSide; }
            invalidate();
        }
    }

    // ---------------- weather location picker ----------------
    private RectF locWinRect() {
        float w = Math.min(440f, LW - 24f);
        float h = 270f;
        return new RectF((LW - w) / 2f, 8f, (LW + w) / 2f, 8f + h);
    }

    private RectF locCloseRect() {
        RectF w = locWinRect();
        return new RectF(w.right - 40f, w.top + 4f, w.right - 8f, w.top + 30f);
    }

    private RectF locSearchRect() {
        RectF w = locWinRect();
        return new RectF(w.left + 14f, w.top + 34f, w.right - 14f, w.top + 72f);
    }

    private RectF locAutoRect() {
        RectF w = locWinRect();
        return new RectF(w.left + 14f, w.bottom - 42f, w.right - 14f, w.bottom - 10f);
    }

    private RectF locResultRect(int i) {
        RectF w = locWinRect();
        return new RectF(w.left + 14f, w.top + 80f + i * 29f, w.right - 14f, w.top + 107f + i * 29f);
    }

    public boolean locationDialogOpen() { return locOpen; }

    /** 搜索输入框在 View 像素坐标系里的矩形（供原生 EditText 叠加定位）。 */
    public RectF locationInputRect() {
        RectF r = locSearchRect();
        float il = r.left + 2f, it = r.top + 2f, ir = r.right - 2f, ib = r.bottom - 2f;
        return new RectF(ox + il * scale, oy + it * scale, ox + ir * scale, oy + ib * scale);
    }

    private String hitLocDialog(float x, float y) {
        if (locCloseRect().contains(x, y)) return "loc_close";
        if (locSearchRect().contains(x, y) ||
                inRect(x, y, locWinRect().left + 14f, locWinRect().top + 34f,
                        locWinRect().width() - 28f, 38f)) return "loc_input";
        if (locAutoRect().contains(x, y)) return "loc_auto";
        if (!locResults.isEmpty() && !locLoading) {
            for (int i = 0; i < Math.min(4, locResults.size()); i++) {
                if (locResultRect(i).contains(x, y)) return "loc_pick:" + i;
            }
        }
        return null;
    }

    private void pushLocInputRect() {
        if (cb == null || !locOpen) return;
        RectF r = locationInputRect();
        cb.onLocationInputShow(locQuery, Math.round(r.left), Math.round(r.top),
                Math.round(r.width()), Math.round(r.height()));
    }

    private void openLocationDialog() {
        locOpen = true;
        locQuery = "";
        locLastQuery = "";
        locResults = new ArrayList<>();
        locError = "";
        locLoading = false;
        pushLocInputRect();
        invalidate();
    }

    private void closeLocationDialog() {
        if (!locOpen) return;
        locOpen = false;
        locLoading = false;
        locQuery = "";
        locLastQuery = "";
        locResults = new ArrayList<>();
        if (locSearchRunnable != null) {
            handler.removeCallbacks(locSearchRunnable);
            locSearchRunnable = null;
        }
        if (cb != null) cb.onLocationInputHide();
        invalidate();
    }

    public void onLocationQueryChanged(String text) {
        if (!locOpen) return;
        locQuery = text == null ? "" : text;
        final String q = locQuery.trim();
        if (locSearchRunnable != null) {
            handler.removeCallbacks(locSearchRunnable);
            locSearchRunnable = null;
        }
        if (q.isEmpty()) {
            locResults = new ArrayList<>();
            locError = "";
            locLoading = false;
            invalidate();
            return;
        }
        locSearchRunnable = new Runnable() {
            @Override public void run() {
                if (!locOpen) return;
                if (q.equals(locLastQuery)) return;
                locLastQuery = q;
                locSeq++;
                locLoading = true;
                locError = "";
                locResults = new ArrayList<>();
                if (client != null) client.fetchWeatherSearch(q, locSeq);
                invalidate();
            }
        };
        handler.postDelayed(locSearchRunnable, 260);
    }

    private void drawLocDialog(Canvas c) {
        dim(c, 0.55f);
        RectF w = locWinRect();
        float x = w.left, y = w.top, ww = w.width(), hh = w.height();
        rectFill(c, x, y, ww, hh, 0xFF050E09);
        rectStroke(c, x, y, ww, hh, MID, 1);
        corner(c, x, y, 1, 1, 14, BRIGHT, 2);
        corner(c, x + ww, y, -1, 1, 14, BRIGHT, 2);
        corner(c, x, y + hh, 1, -1, 14, BRIGHT, 2);
        corner(c, x + ww, y + hh, -1, -1, 14, BRIGHT, 2);
        text(c, "选择位置", x + 16f, y + 24f, 12, GREEN, true, 0);
        RectF cr = locCloseRect();
        float ccx = cr.centerX(), ccy = cr.centerY(), rr = 6f;
        line(c, ccx - rr, ccy - rr, ccx + rr, ccy + rr, MID, 1.5f);
        line(c, ccx - rr, ccy + rr, ccx + rr, ccy - rr, MID, 1.5f);
        RectF sr = locSearchRect();
        rectStroke(c, sr.left, sr.top, sr.width(), sr.height(), MID, 1);
        // 结果区
        float ry = y + 80f;
        if (locLoading) {
            text(c, "搜索中 . . .", x + ww / 2f, ry + 34f, 11, MID, false, 1);
        } else if (!locError.isEmpty()) {
            text(c, locError, x + ww / 2f, ry + 34f, 10.5f, MID, false, 1);
        } else if (locResults.isEmpty()) {
            text(c, locQuery.trim().isEmpty() ? "输入城市或区县名开始搜索" : "输入更多字继续搜索",
                    x + ww / 2f, ry + 34f, 10.5f, DIM, false, 1);
        } else {
            for (int i = 0; i < Math.min(4, locResults.size()); i++) {
                RectF rowR = locResultRect(i);
                String pressed = "loc_pick:" + i;
                if (pressed.equals(detailTarget)) rectFill(c, rowR.left, rowR.top, rowR.width(), rowR.height(), 0x1A56FF8A);
                text(c, fit(locResults.get(i).label, rowR.width() - 30f, 11.5f, false), rowR.left + 8f,
                        rowR.top + 19f, 11.5f, BRIGHT, false, 0);
                line(c, rowR.left, rowR.bottom, rowR.right, rowR.bottom, GRID_C, 1);
            }
        }
        text(c, "点候选切换位置 · 自动定位=恢复电脑定位", x + ww / 2f, y + hh - 50f, 9, DIM, false, 1);
        RectF ar = locAutoRect();
        drawABtn(c, ar.left, ar.top, ar.width(), ar.height(), "自动定位", false, 12);
    }

    private void onLocTap(String t) {
        if (t == null) return;
        if (t.equals("loc_close")) {
            closeLocationDialog();
            return;
        }
        if (t.equals("loc_input")) {
            pushLocInputRect();
            return;
        }
        if (t.equals("loc_auto")) {
            JSONObject o = new JSONObject();
            try {
                o.put("type", "weather_set_location");
                o.put("auto", true);
            } catch (Exception ignored) { }
            sendCmd(o);
            closeLocationDialog();
            return;
        }
        if (t.startsWith("loc_pick:")) {
            int idx;
            try { idx = Integer.parseInt(t.substring(9)); } catch (Exception e) { idx = -1; }
            if (idx >= 0 && idx < locResults.size()) {
                LocItem it = locResults.get(idx);
                JSONObject o = new JSONObject();
                try {
                    o.put("type", "weather_set_location");
                    o.put("name", it.city.isEmpty() ? it.label : it.city);
                    o.put("lat", it.lat);
                    o.put("lon", it.lon);
                } catch (Exception ignored) { }
                sendCmd(o);
                closeLocationDialog();
            }
        }
    }

    // ---------------- timer popup (alarm / countdown ring) ----------------
    private RectF tpWinRect() {
        return new RectF((LW - 370f) / 2f, (LH - 204f) / 2f, (LW + 370f) / 2f, (LH + 204f) / 2f);
    }

    private boolean tpopAlarm() { return "alarm".equals(tpKind); }

    private boolean tpopSnoozeShown() { return tpopAlarm() && tpSnooze; }

    private RectF tpStopRect() {
        RectF w = tpWinRect();
        if (tpopSnoozeShown()) return new RectF(w.left + 198, w.top + 144, w.left + 352, w.top + 186);
        return new RectF(w.left + 85, w.top + 144, w.left + 285, w.top + 186);
    }

    private RectF tpSnoozeRect() {
        RectF w = tpWinRect();
        return new RectF(w.left + 18, w.top + 144, w.left + 172, w.top + 186);
    }

    private void drawTimerPopup(Canvas c) {
        dim(c, 0.5f);
        RectF w = tpWinRect();
        float x = w.left, y = w.top, ww = w.width(), hh = w.height();
        rectFill(c, x, y, ww, hh, 0xFF050E09);
        rectStroke(c, x, y, ww, hh, MID, 1);
        corner(c, x, y, 1, 1, 14, BRIGHT, 2);
        corner(c, x + ww, y, -1, 1, 14, BRIGHT, 2);
        corner(c, x, y + hh, 1, -1, 14, BRIGHT, 2);
        corner(c, x + ww, y + hh, -1, -1, 14, BRIGHT, 2);
        boolean alarm = tpopAlarm();
        text(c, alarm ? "// ALARM" : "// COUNTDOWN", x + 16, y + 26, 10.5f, MID, false, 0);
        text(c, alarm ? "电脑端闹钟" : "电脑端倒计时", x + ww - 16, y + 26, 9, DIM, false, 2);
        line(c, x + 14, y + 38, x + ww - 14, y + 38, LINE, 1);
        if (alarm) {
            text(c, "闹钟 " + tpTime, x + ww / 2f, y + 92, 26, BRIGHT, true, 1);
            String sub = (tpText == null || tpText.isEmpty()) ? "时间到了" : tpText;
            text(c, fit(sub, ww - 40, 12, false), x + ww / 2f, y + 120, 12, MID, false, 1);
        } else {
            text(c, "倒计时结束", x + ww / 2f, y + 92, 25, BRIGHT, true, 1);
            String sub = (tpText == null || tpText.isEmpty()) ? "" : tpText;
            text(c, fit(sub, ww - 40, 12, false), x + ww / 2f, y + 120, 12, MID, false, 1);
        }
        if (tpopSnoozeShown()) {
            RectF sr = tpSnoozeRect();
            rectStroke(c, sr.left, sr.top, sr.width(), sr.height(), MID, 1);
            corner(c, sr.left, sr.top, 1, 1, 9, BRIGHT, 2);
            text(c, "稍后 5 分钟", sr.centerX(), sr.centerY() + 4.5f, 13, BRIGHT, true, 1);
        }
        RectF st = tpStopRect();
        rectFill(c, st.left, st.top, st.width(), st.height(), GREEN);
        text(c, "停止", st.centerX(), st.centerY() + 5f, 14, BG, true, 1);
    }

    private void drawScanlines(Canvas c) {
        fp.setStyle(Paint.Style.FILL);
        fp.setColor(0x26000000);
        for (float y = 0; y < LH; y += 2f) {
            c.drawRect(0, y, LW, y + 1f, fp);
        }
    }

    // ======================================================================
    // onDraw
    // ======================================================================

    @Override
    protected void onDraw(Canvas canvas) {
        canvas.drawColor(BG);
        canvas.save();
        canvas.translate(ox, oy);
        canvas.scale(scale, scale);
        canvas.clipRect(0, 0, LW, LH);
        rectFill(canvas, 0, 0, LW, LH, BG);

        if (booting) {
            long elapsed = SystemClock.uptimeMillis() - bootStart;
            if (elapsed < BOOT_MS) {
                drawBoot(canvas);
                drawScanlines(canvas);
                canvas.restore();
                postInvalidateOnAnimation();
                return;
            }
            booting = false;
            page = 0;
        }

        if (detail != DT_NONE) drawDetail(canvas);
        else if (page == 0) drawDashboard(canvas);
        else drawApps(canvas);
        if (detail == DT_NONE && page == 0) drawDashPress(canvas);

        if (ctrlOpen) drawCtrl(canvas);
        if (msgsOpen) drawMsgs(canvas);
        if (confirmOpen) drawConfirm(canvas);
        if (popupActive()) drawNotify(canvas);
        if (locOpen) drawLocDialog(canvas);
        if (haveCall) drawCall(canvas);
        if (haveTimerPop && !tpId.equals(tpClosedId)) drawTimerPopup(canvas);

        drawScanlines(canvas);
        canvas.restore();
        ensureTicker();
    }

    // ======================================================================
    // touch
    // ======================================================================

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        float lx = (e.getX() - ox) / scale;
        float ly = (e.getY() - oy) / scale;
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) onDown(lx, ly);
        else if (action == MotionEvent.ACTION_MOVE) onMove(lx, ly);
        else if (action == MotionEvent.ACTION_UP) onUp(lx, ly);
        else if (action == MotionEvent.ACTION_CANCEL) onCancel();
        return true;
    }

    private float sliderValue(float[] range, float lx) {
        float pct = (lx - range[0]) / (range[1] - range[0]) * 100f;
        return Math.round(clampF(pct, 0f, 100f));
    }

    private void onDown(float lx, float ly) {
        target = null;
        pressedTarget = null;
        downX = lx;
        downY = ly;
        if (haveCall) {
            float k = callOvK();
            lx = ovX(lx, k);
            ly = ovY(ly, k);
            long now = SystemClock.uptimeMillis();
            if (callAnswerRect().contains(lx, ly)) {
                if (now >= callBusyUntil) {
                    callBusyUntil = now + 1200;
                    haptic();
                    sendCmdId("call_answer", cId);
                }
            } else if (callHangupRect().contains(lx, ly)) {
                if (now >= callBusyUntil) {
                    callBusyUntil = now + 1200;
                    haptic();
                    sendCmdId("call_hangup", cId);
                }
            } else if (callCardRect().contains(lx, ly)) {
                if (now >= callBusyUntil) {
                    callBusyUntil = now + 400;
                    haptic();
                    sendCmdId("call_click", cId);
                }
            }
            return;
        }
        if (haveTimerPop && !tpId.equals(tpClosedId)) {
            long now = SystemClock.uptimeMillis();
            if (tpopSnoozeShown() && tpSnoozeRect().contains(lx, ly)) {
                tpClosedId = tpId;
                tpClosedAt = now;
                haptic();
                sendCmdId("timer_snooze", tpId);
                target = "timer_ack";
                invalidate();
                return;
            }
            if (tpStopRect().contains(lx, ly)) {
                tpClosedId = tpId;
                tpClosedAt = now;
                haptic();
                sendCmdId("timer_dismiss", tpId);
                target = "timer_ack";
                invalidate();
                return;
            }
            target = "timer_none";
            return;
        }
        if (locOpen) {
            String lt = hitLocDialog(lx, ly);
            if (lt != null) {
                target = lt;
                detailTarget = lt;
                haptic();
                invalidate();
            } else {
                target = "loc_none";
            }
            return;
        }
        if (detail != DT_NONE) {
            float dx = tdX(lx), dy = tdY(ly);
            String t = hitDetail(dx, dy);
            if (t != null) {
                target = t;
                detailTarget = t;
                haptic();
                invalidate();
            } else {
                target = "dt_none";
            }
            return;
        }
        if (msgsOpen) { float k = winOvK(); onDownMsgs(ovX(lx, k), ovY(ly, k)); return; }
        if (ctrlOpen) { float k = winOvK(); onDownCtrl(ovX(lx, k), ovY(ly, k)); return; }
        if (confirmOpen) { float k = confOvK(); onDownConfirm(ovX(lx, k), ovY(ly, k)); return; }
        if (popupActive() && notifyHit(lx, ly)) {
            pLocalClosed = true;
            haptic();
            sendCmdId("popup_click", pId);
            target = "consumed";
            invalidate();
            return;
        }
        if (page == 0) {
            String t = hitDashboard(lx, ly);
            if (t != null) {
                target = t;
                pressedTarget = t;
                haptic();
                invalidate();
            }
        } else {
            String t = hitApps(lx, ly);
            if (t != null) {
                target = t;
                pressedTarget = t;
                invalidate();
                if ("apps_swipe".equals(t)) {
                    swipeStartX = lx;
                    swipeStartY = ly;
                    appsOffset = 0f;
                    appsDragging = false;
                    appPressSlot = appSlotAt(lx, ly);
                    if (appPressSlot >= 0) haptic();
                } else {
                    haptic();
                }
            }
        }
    }

    private void onDownMsgs(float lx, float ly) {
        RectF w = winRect();
        if (!w.contains(lx, ly)) { target = "msgs_outside"; haptic(); return; }
        if (expand(msgsReadAll(), 8).contains(lx, ly)) {
            target = "msgs_readall";
            pressedTarget = "msgs_readall";
            haptic();
            invalidate();
            return;
        }
        if (expand(msgsClose(), 8).contains(lx, ly)) { target = "msgs_close"; haptic(); return; }
        if (msgsListView().contains(lx, ly)) {
            target = "msgs_list";
            scrollStartY = ly;
            scrollStartScroll = clampF(msgScroll, 0, maxMsgScroll());
            scrollMoved = false;
            return;
        }
        target = "msgs_none";
    }

    private void onDownCtrl(float lx, float ly) {
        RectF w = winRect();
        if (!w.contains(lx, ly)) { target = "ctrl_outside"; haptic(); return; }
        if (expand(ctrlClose(), 10).contains(lx, ly)) { target = "ctrl_close"; haptic(); return; }
        float[] vr = ctrlVolRange();
        float[] br = ctrlBrightRange();
        if (lx >= vr[0] - 12 && lx <= vr[1] + 12 && Math.abs(ly - vr[2]) <= 28) {
            target = "ctrl_vol";
            activeSlider = 1;
            volume = (int) sliderValue(vr, lx);
            ctrlOverrideUntil = SystemClock.uptimeMillis() + 60000;
            haptic();
            invalidate();
            return;
        }
        if (lx >= br[0] - 12 && lx <= br[1] + 12 && Math.abs(ly - br[2]) <= 28) {
            target = "ctrl_bright";
            activeSlider = 2;
            brightness = (int) sliderValue(br, lx);
            ctrlOverrideUntil = SystemClock.uptimeMillis() + 60000;
            haptic();
            invalidate();
            return;
        }
        for (int i = 0; i < 5; i++) {
            RectF r = ctrlBtnRect(i);
            if (r.contains(lx, ly)) {
                target = "ctrl_btn:" + i;
                pressedTarget = target;
                haptic();
                if (i >= 3) {
                    holdBtn = (i == 3) ? "restart" : "shutdown";
                    holdStart = SystemClock.uptimeMillis();
                    holdFired = false;
                    ensureTicker();
                }
                invalidate();
                return;
            }
        }
        target = "ctrl_none";
    }

    private void onDownConfirm(float lx, float ly) {
        RectF w = confirmWin();
        if (!w.contains(lx, ly)) { target = "conf_none"; return; }
        if (expand(confirmUploadRect(), 4).contains(lx, ly)) {
            target = "conf_upload";
            pressedTarget = "conf_upload";
            haptic();
            return;
        }
        if (expand(confirmCancelRect(), 4).contains(lx, ly)) {
            target = "conf_cancel";
            pressedTarget = "conf_cancel";
            haptic();
            return;
        }
        target = "conf_none";
    }

    private void onMove(float lx, float ly) {
        if (haveCall) return;
        if (haveTimerPop && !tpId.equals(tpClosedId)) return;
        if (locOpen) return;
        if (detail != DT_NONE) return;
        if (msgsOpen) {
            float k = winOvK();
            lx = ovX(lx, k); ly = ovY(ly, k);
            if ("msgs_list".equals(target)) {
                float dy = ly - scrollStartY;
                if (Math.abs(dy) > 8) scrollMoved = true;
                if (scrollMoved) {
                    msgScroll = clampF(scrollStartScroll - dy, 0, maxMsgScroll());
                    invalidate();
                }
            }
            return;
        }
        if (ctrlOpen) {
            float k = winOvK();
            lx = ovX(lx, k); ly = ovY(ly, k);
            if ("ctrl_vol".equals(target)) {
                volume = (int) sliderValue(ctrlVolRange(), lx);
                long nowv = SystemClock.uptimeMillis();
                if (nowv - lastSliderSendAt >= 100) {
                    lastSliderSendAt = nowv;
                    sendSetValue("set_volume", volume);
                    ctrlOverrideUntil = nowv + 1500;
                }
                invalidate();
            } else if ("ctrl_bright".equals(target)) {
                brightness = (int) sliderValue(ctrlBrightRange(), lx);
                long nowb = SystemClock.uptimeMillis();
                if (nowb - lastSliderSendAt >= 280) {
                    lastSliderSendAt = nowb;
                    sendSetValue("set_brightness", brightness);
                    ctrlOverrideUntil = nowb + 1500;
                }
                invalidate();
            } else if (holdBtn != null && !holdFired) {
                RectF br = ctrlBtnRect("restart".equals(holdBtn) ? 3 : 4);
                if (!(lx >= br.left - 40 && lx <= br.right + 40 && ly >= br.top - 40 && ly <= br.bottom + 40)) {
                    holdBtn = null;
                    holdFired = false;
                    invalidate();
                }
            }
            return;
        }
        if (confirmOpen) return;
        if (page == 1 && "apps_swipe".equals(target)) {
            float dx = lx - swipeStartX;
            float dy = ly - swipeStartY;
            if (!appsDragging && Math.abs(dx) > 14 && Math.abs(dx) > Math.abs(dy)) {
                appsDragging = true;
                appPressSlot = -1;
            }
            if (appsDragging) {
                appsOffset = clampF(dx, -LW * 0.55f, LW * 0.55f);
                invalidate();
            }
        }
    }

    private void onUp(float lx, float ly) {
        String t = target;
        if (haveCall) { target = null; pressedTarget = null; return; }
        if ("timer_ack".equals(t) || "timer_none".equals(t)) {
            target = null;
            detailTarget = null;
            invalidate();
            return;
        }
        if (locOpen && t != null && t.startsWith("loc_")) {
            if (t.equals(hitLocDialog(lx, ly))) onLocTap(t);
            target = null;
            detailTarget = null;
            invalidate();
            return;
        }
        if (detail != DT_NONE && t != null
                && (t.startsWith("dt_") || t.startsWith("al_") || t.startsWith("ae_")
                || t.startsWith("cd_") || t.startsWith("mu_") || t.equals("loc_open"))) {
            float dx = tdX(lx), dy = tdY(ly);
            if (t.equals(hitDetail(dx, dy))) {
                onDetailTap(t);
            }
            target = null;
            detailTarget = null;
            invalidate();
            return;
        }
        if (msgsOpen) {
            float k = winOvK();
            lx = ovX(lx, k); ly = ovY(ly, k);
            if ("msgs_list".equals(t)) {
                if (!scrollMoved) {
                    int idx = msgIndexAt(lx, ly);
                    if (idx >= 0 && idx < msgs.size()) {
                        haptic();
                        sendCmdId("msg_click", msgs.get(idx).id);
                    }
                }
            } else if ("msgs_readall".equals(t)) {
                sendCmdType("msg_read_all");
            } else if ("msgs_close".equals(t) || "msgs_outside".equals(t)) {
                msgsOpen = false;
            }
            target = null; pressedTarget = null; scrollMoved = false;
            invalidate();
            return;
        }
        if (ctrlOpen) {
            float k = winOvK();
            lx = ovX(lx, k); ly = ovY(ly, k);
            if ("ctrl_close".equals(t) || "ctrl_outside".equals(t)) {
                ctrlOpen = false;
            } else if ("ctrl_vol".equals(t)) {
                sendSetValue("set_volume", volume);
                ctrlOverrideUntil = SystemClock.uptimeMillis() + 1500;
                activeSlider = 0;
            } else if ("ctrl_bright".equals(t)) {
                sendSetValue("set_brightness", brightness);
                ctrlOverrideUntil = SystemClock.uptimeMillis() + 1500;
                activeSlider = 0;
            } else if (t != null && t.startsWith("ctrl_btn:")) {
                int idx;
                try { idx = Integer.parseInt(t.substring("ctrl_btn:".length())); } catch (Exception ex) { idx = -1; }
                if (idx >= 3) {
                    holdBtn = null;
                    holdFired = false;
                } else if (idx >= 0 && ctrlBtnRect(idx).contains(lx, ly)) {
                    if (idx == 0) sendCmdType("mute_toggle");
                    else if (idx == 1) sendCmdType("lock");
                    else if (idx == 2) sendCmdType("screen_off");
                }
            }
            holdBtn = null;
            holdFired = false;
            activeSlider = 0;
            target = null; pressedTarget = null;
            invalidate();
            return;
        }
        if (confirmOpen) {
            float k = confOvK();
            lx = ovX(lx, k); ly = ovY(ly, k);
            if ("conf_upload".equals(t)) {
                startUpload();
            } else if ("conf_cancel".equals(t)) {
                cancelConfirm();
            }
            target = null; pressedTarget = null;
            invalidate();
            return;
        }
        if ("consumed".equals(t)) {
            target = null; pressedTarget = null;
            return;
        }
        if (page == 0) {
            if (t != null && t.equals(hitDashboard(lx, ly))) {
                if ("db_msgbox".equals(t)) { msgsOpen = true; msgScroll = 0f; }
                else if ("db_cam".equals(t)) { if (cb != null) cb.onRequestCamera(); }
                else if ("db_prev".equals(t)) sendCmdType("media_prev");
                else if ("db_toggle".equals(t)) sendCmdType("media_toggle");
                else if ("db_next".equals(t)) sendCmdType("media_next");
                else if ("db_like".equals(t)) sendCmdType("media_like");
                else if ("db_ctrl".equals(t)) ctrlOpen = true;
                else if ("db_switch".equals(t)) { page = 1; appsCurPage = 0; appsOffset = 0f; }
                else if ("db_time".equals(t)) { detailChanged(DT_TIME); }
                else if ("db_system".equals(t)) { detailChanged(DT_SYSTEM); }
                else if ("db_fps".equals(t)) { detailChanged(DT_FPS); }
                else if ("db_music".equals(t)) { detailChanged(DT_MUSIC); }
            }
        } else {
            if ("apps_switch".equals(t) && dbSwitchRect().contains(lx, ly)) {
                page = 0;
            } else if ("apps_cam".equals(t) && dbCamRect().contains(lx, ly)) {
                if (cb != null) cb.onRequestCamera();
            } else if ("apps_swipe".equals(t)) {
                int dir = 0;
                if (appsDragging) {
                    if (appsOffset < -60 && appsCurPage < appsPageCount - 1) dir = 1;
                    else if (appsOffset > 60 && appsCurPage > 0) dir = -1;
                }
                if (dir == 0 && !appsDragging) {
                    // 单击有应用的格子 → 启动/激活电脑端对应应用
                    int slot = appSlotAt(lx, ly);
                    if (slot >= 0) {
                        appFlashPage = appsCurPage;
                        appFlashSlot = slot;
                        appFlashUntil = SystemClock.uptimeMillis() + 360;
                        ensureTicker();
                        sendCmdLaunch(appsCurPage, slot);
                    }
                }
                appsCurPage = clamp(appsCurPage + dir, 0, appsPageCount - 1);
                appsOffset = 0f;
                appsDragging = false;
            }
        }
        target = null;
        pressedTarget = null;
        appPressSlot = -1;
        invalidate();
    }

    private void onCancel() {
        target = null;
        pressedTarget = null;
        activeSlider = 0;
        holdBtn = null;
        holdFired = false;
        appsOffset = 0f;
        appsDragging = false;
        appPressSlot = -1;
        scrollMoved = false;
        invalidate();
    }

    // ======================================================================
    // commands
    // ======================================================================

    private void sendCmd(JSONObject cmd) {
        if (client != null) client.sendCmd(cmd);
    }

    private void sendCmdType(String type) {
        try {
            JSONObject o = new JSONObject();
            o.put("type", type);
            sendCmd(o);
        } catch (Exception ignored) { }
    }

    private void sendCmdId(String type, String id) {
        try {
            JSONObject o = new JSONObject();
            o.put("type", type);
            o.put("id", id == null ? "" : id);
            sendCmd(o);
        } catch (Exception ignored) { }
    }

    private void sendSetValue(String type, int value) {
        try {
            JSONObject o = new JSONObject();
            o.put("type", type);
            o.put("value", value);
            sendCmd(o);
        } catch (Exception ignored) { }
    }

    private void sendCmdLaunch(int pageIdx, int slot) {
        try {
            JSONObject o = new JSONObject();
            o.put("type", "launch_app");
            o.put("page", pageIdx);
            o.put("slot", slot);
            sendCmd(o);
        } catch (Exception ignored) { }
    }

    /** 当前页某逻辑坐标落在哪个有应用的槽位（0..7），空格返回 -1。 */
    private int appSlotAt(float lx, float ly) {
        if (appsCurPage < 0 || appsCurPage >= appIcons.size()) return -1;
        ArrayList<Bitmap> icons = appIcons.get(appsCurPage);
        ArrayList<String> names = appsCurPage < appNames.size() ? appNames.get(appsCurPage) : null;
        for (int s = 0; s < 8; s++) {
            if (!appCell(s).contains(lx, ly)) continue;
            boolean has = (icons != null && s < icons.size() && icons.get(s) != null)
                    || (names != null && s < names.size() && names.get(s) != null && !names.get(s).isEmpty());
            return has ? s : -1;
        }
        return -1;
    }
}
