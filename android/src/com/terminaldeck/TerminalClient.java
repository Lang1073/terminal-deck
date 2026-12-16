package com.terminaldeck;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;

/**
 * 电脑端后台服务的 HTTP 客户端：
 *  - 轮询 GET /state（约 1 秒一次）
 *  - apps_rev 变化时 GET /apps
 *  - POST /cmd (JSON)
 *  - POST /upload (raw image/jpeg)
 * 所有回调都投递到主线程。
 */
public class TerminalClient {

    public interface Listener {
        void onState(JSONObject state);
        void onOffline();
        void onApps(int rev, JSONArray pages);
        void onCmdResult(boolean ok, String msg);
        void onUploadResult(boolean ok, String msg);
        void onLyrics(JSONObject resp);
        void onCover(Bitmap bmp, String coverId);
        void onSpectrum(float[] bands);
        void onWeatherSearch(long seq, JSONObject resp);
    }

    public static final String HOST = "http://127.0.0.1:8765";

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;

    private volatile boolean running = false;
    private Thread pollThread;
    private ExecutorService cmdExec;
    private int lastRev = Integer.MIN_VALUE;
    private boolean appsLoaded = false;
    private boolean wasOnline = false;
    private volatile boolean spectrumWanted = false;
    private Thread spectrumThread = null;

    public TerminalClient(Listener l) {
        this.listener = l;
    }

    public synchronized void start() {
        if (running) return;
        running = true;
        lastRev = Integer.MIN_VALUE;
        appsLoaded = false;
        wasOnline = false;
        cmdExec = Executors.newFixedThreadPool(3);
        pollThread = new Thread(new Runnable() {
            @Override public void run() { pollLoop(); }
        }, "deck-poll");
        pollThread.setDaemon(true);
        pollThread.start();
        spectrumWanted = false;
        spectrumThread = new Thread(new Runnable() {
            @Override public void run() { spectrumLoop(); }
        }, "deck-spectrum");
        spectrumThread.setDaemon(true);
        spectrumThread.start();
    }

    public synchronized void stop() {
        running = false;
        if (pollThread != null) {
            pollThread.interrupt();
            pollThread = null;
        }
        if (cmdExec != null) {
            cmdExec.shutdownNow();
            cmdExec = null;
        }
        if (spectrumThread != null) {
            spectrumThread.interrupt();
            spectrumThread = null;
        }
        spectrumWanted = false;
    }

    /** 进入/离开音乐详情页时开关频谱高频轮询。 */
    public void setSpectrumWanted(boolean want) {
        spectrumWanted = want;
    }

    private void spectrumLoop() {
        while (running) {
            if (spectrumWanted) {
                try {
                    String body = httpGet("/spectrum", 400, 700);
                    JSONObject o = new JSONObject(body);
                    JSONArray arr = o.optJSONArray("bands");
                    if (arr != null) {
                        float[] bands = new float[arr.length()];
                        for (int i = 0; i < arr.length(); i++) {
                            bands[i] = (float) arr.optDouble(i, 0.0);
                        }
                        final float[] fb = bands;
                        main.post(new Runnable() {
                            @Override public void run() { listener.onSpectrum(fb); }
                        });
                    }
                } catch (Exception ignored) { }
                try { Thread.sleep(75); } catch (InterruptedException ie) { if (!running) break; }
            } else {
                try { Thread.sleep(120); } catch (InterruptedException ie) { if (!running) break; }
            }
        }
    }

    public void fetchLyrics(final String id) {
        final ExecutorService ex = cmdExec;
        if (ex == null || !running) return;
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    try {
                        String body = httpGet("/lyrics", 900, 2500);
                        final JSONObject o = new JSONObject(body);
                        main.post(new Runnable() {
                            @Override public void run() { listener.onLyrics(o); }
                        });
                    } catch (Exception ignored) { }
                }
            });
        } catch (RejectedExecutionException ignored) { }
    }

    public void fetchCover(final String id) {
        final ExecutorService ex = cmdExec;
        if (ex == null || !running || id == null || id.isEmpty()) return;
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    try {
                        byte[] data = httpGetBytes("/cover?id=" + id, 900, 4000);
                        if (data == null || data.length < 100) return;
                        final Bitmap bmp = BitmapFactory.decodeByteArray(data, 0, data.length);
                        if (bmp == null) return;
                        main.post(new Runnable() {
                            @Override public void run() { listener.onCover(bmp, id); }
                        });
                    } catch (Exception ignored) { }
                }
            });
        } catch (RejectedExecutionException ignored) { }
    }

    public void fetchWeatherSearch(final String query, final long seq) {
        final ExecutorService ex = cmdExec;
        if (ex == null || !running) return;
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    try {
                        String q = URLEncoder.encode(query == null ? "" : query, "UTF-8");
                        String body = httpGet("/weather/search?q=" + q, 900, 3000);
                        final JSONObject o = new JSONObject(body);
                        main.post(new Runnable() {
                            @Override public void run() { listener.onWeatherSearch(seq, o); }
                        });
                    } catch (Exception ignored) { }
                }
            });
        } catch (RejectedExecutionException ignored) { }
    }

    private void pollLoop() {
        while (running) {
            long t0 = SystemClock.uptimeMillis();
            try {
                String body = httpGet("/state", 700, 1200);
                final JSONObject st = new JSONObject(body);
                if (!wasOnline) wasOnline = true;
                main.post(new Runnable() {
                    @Override public void run() { listener.onState(st); }
                });

                int rev = st.optInt("apps_rev", Integer.MIN_VALUE);
                if (!appsLoaded || rev != lastRev) {
                    try {
                        String ab = httpGet("/apps", 700, 1500);
                        JSONObject ao = new JSONObject(ab);
                        int arev = ao.optInt("rev", rev);
                        JSONArray pages = ao.optJSONArray("pages");
                        if (pages == null) pages = new JSONArray();
                        final int fr = arev;
                        final JSONArray fp = pages;
                        main.post(new Runnable() {
                            @Override public void run() { listener.onApps(fr, fp); }
                        });
                        lastRev = arev;
                        appsLoaded = true;
                    } catch (Exception e) {
                        // 下一轮再试
                    }
                }
            } catch (Exception e) {
                if (wasOnline) {
                    wasOnline = false;
                    main.post(new Runnable() {
                        @Override public void run() { listener.onOffline(); }
                    });
                }
            }
            long elapsed = SystemClock.uptimeMillis() - t0;
            long sleep = Math.max(150, 1000 - elapsed);
            try {
                Thread.sleep(sleep);
            } catch (InterruptedException ie) {
                if (!running) break;
            }
        }
    }

    public void sendCmd(final JSONObject cmd) {
        final ExecutorService ex = cmdExec;
        if (ex == null || !running) {
            postCmd(false, "未连接电脑服务");
            return;
        }
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    boolean ok = false;
                    String msg = "连接失败";
                    HttpURLConnection c = null;
                    try {
                        c = (HttpURLConnection) new URL(HOST + "/cmd").openConnection();
                        c.setConnectTimeout(1000);
                        c.setReadTimeout(2500);
                        c.setRequestMethod("POST");
                        c.setDoOutput(true);
                        c.setUseCaches(false);
                        c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                        byte[] body = cmd.toString().getBytes("UTF-8");
                        c.setFixedLengthStreamingMode(body.length);
                        OutputStream os = c.getOutputStream();
                        os.write(body);
                        os.close();
                        int code = c.getResponseCode();
                        String s = readAll(code >= 400 ? c.getErrorStream() : c.getInputStream());
                        if (code >= 200 && code < 300) {
                            try {
                                JSONObject r = new JSONObject(s);
                                ok = r.optBoolean("ok", true);
                                msg = str(r, "msg", "");
                            } catch (Exception pe) {
                                ok = true;
                                msg = "";
                            }
                        } else {
                            msg = "HTTP " + code;
                        }
                    } catch (Exception e) {
                        msg = e.getMessage() == null ? "连接失败" : e.getMessage();
                    } finally {
                        if (c != null) c.disconnect();
                    }
                    postCmd(ok, msg);
                }
            });
        } catch (RejectedExecutionException ree) {
            postCmd(false, "已断开");
        }
    }

    public void upload(final File file) {
        final ExecutorService ex = cmdExec;
        if (ex == null || !running) {
            postUpload(false, "未连接电脑服务");
            return;
        }
        try {
            ex.execute(new Runnable() {
                @Override public void run() {
                    boolean ok = false;
                    String msg = "上传失败";
                    HttpURLConnection c = null;
                    try {
                        c = (HttpURLConnection) new URL(HOST + "/upload").openConnection();
                        c.setConnectTimeout(1500);
                        c.setReadTimeout(20000);
                        c.setRequestMethod("POST");
                        c.setDoOutput(true);
                        c.setUseCaches(false);
                        c.setRequestProperty("Content-Type", "image/jpeg");
                        String fn = file.getName();
                        if (fn == null || fn.isEmpty()) fn = "snap.jpg";
                        c.setRequestProperty("X-Filename", fn);
                        long len = file.length();
                        c.setFixedLengthStreamingMode((int) len);
                        OutputStream os = c.getOutputStream();
                        FileInputStream fis = new FileInputStream(file);
                        byte[] buf = new byte[16384];
                        int n;
                        while ((n = fis.read(buf)) > 0) os.write(buf, 0, n);
                        fis.close();
                        os.close();
                        int code = c.getResponseCode();
                        String s = readAll(code >= 400 ? c.getErrorStream() : c.getInputStream());
                        if (code >= 200 && code < 300) {
                            try {
                                JSONObject r = new JSONObject(s);
                                ok = r.optBoolean("ok", false);
                                msg = ok ? str(r, "path", "") : str(r, "msg", "服务端拒绝");
                            } catch (Exception pe) {
                                ok = true;
                                msg = "";
                            }
                        } else {
                            msg = "HTTP " + code;
                        }
                    } catch (Exception e) {
                        msg = e.getMessage() == null ? "连接失败" : e.getMessage();
                    } finally {
                        if (c != null) c.disconnect();
                    }
                    postUpload(ok, msg);
                }
            });
        } catch (RejectedExecutionException ree) {
            postUpload(false, "已断开");
        }
    }

    private void postCmd(final boolean ok, final String msg) {
        main.post(new Runnable() {
            @Override public void run() { listener.onCmdResult(ok, msg); }
        });
    }

    private void postUpload(final boolean ok, final String msg) {
        main.post(new Runnable() {
            @Override public void run() { listener.onUploadResult(ok, msg); }
        });
    }

    static String str(JSONObject o, String key, String def) {
        if (o == null || o.isNull(key)) return def;
        String s = o.optString(key, def);
        return s == null ? def : s;
    }

    static String httpGet(String path, int connectTimeout, int readTimeout) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(HOST + path).openConnection();
        c.setConnectTimeout(connectTimeout);
        c.setReadTimeout(readTimeout);
        c.setUseCaches(false);
        c.setRequestProperty("Accept", "application/json");
        try {
            int code = c.getResponseCode();
            InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
            String s = readAll(is);
            if (code < 200 || code >= 300) throw new IOException("HTTP " + code);
            return s;
        } finally {
            c.disconnect();
        }
    }

    static byte[] httpGetBytes(String path, int connectTimeout, int readTimeout) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(HOST + path).openConnection();
        c.setConnectTimeout(connectTimeout);
        c.setReadTimeout(readTimeout);
        c.setUseCaches(false);
        try {
            int code = c.getResponseCode();
            if (code < 200 || code >= 300) return null;
            InputStream is = c.getInputStream();
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8128];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            is.close();
            return bos.toByteArray();
        } finally {
            c.disconnect();
        }
    }

    static String readAll(InputStream is) throws IOException {
        if (is == null) return "";
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
        is.close();
        return new String(bos.toByteArray(), "UTF-8");
    }
}
