package com.terminaldeck;

import android.app.Application;
import android.os.Build;

import java.io.File;
import java.io.FileOutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.text.SimpleDateFormat;
import java.util.Comparator;
import java.util.Date;
import java.util.Locale;

/**
 * 应用入口：安装全局未捕获异常处理器，崩溃时把堆栈和设备信息写到
 * 外部应用目录 crash_*.txt（adb 可直接取出，配合 pc\collect_logs.ps1 反馈问题）。
 */
public class DeckApp extends Application {

    @Override
    public void onCreate() {
        super.onCreate();
        final Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler(new Thread.UncaughtExceptionHandler() {
            @Override
            public void uncaughtException(Thread t, Throwable e) {
                try {
                    File dir = getExternalFilesDir(null);
                    if (dir != null) {
                        if (!dir.exists()) dir.mkdirs();
                        File f = new File(dir, "crash_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date()) + ".txt");
                        StringWriter sw = new StringWriter();
                        PrintWriter pw = new PrintWriter(sw);
                        pw.println("time: " + new Date());
                        pw.println("thread: " + (t == null ? "?" : t.getName()));
                        pw.println("device: " + Build.MANUFACTURER + " " + Build.MODEL
                                + " / Android " + Build.VERSION.RELEASE + " (API " + Build.VERSION.SDK_INT + ")");
                        pw.println("build: " + Build.DISPLAY);
                        pw.flush();
                        if (e != null) e.printStackTrace(pw);
                        pw.flush();
                        FileOutputStream fos = new FileOutputStream(f);
                        try {
                            fos.write(sw.toString().getBytes("UTF-8"));
                        } finally {
                            try { fos.close(); } catch (Exception ignored) { }
                        }
                        keepRecent(dir, 5);
                    }
                } catch (Throwable ignored) {
                }
                if (prev != null) prev.uncaughtException(t, e);
            }
        });
    }

    /** 只保留最近 keep 个崩溃文件。 */
    private static void keepRecent(File dir, int keep) {
        try {
            File[] fs = dir.listFiles();
            if (fs == null) return;
            java.util.ArrayList<File> crashes = new java.util.ArrayList<File>();
            for (File f : fs) {
                String n = f.getName();
                if (n.startsWith("crash_") && n.endsWith(".txt")) crashes.add(f);
            }
            if (crashes.size() <= keep) return;
            java.util.Collections.sort(crashes, new Comparator<File>() {
                @Override public int compare(File a, File b) {
                    return Long.compare(b.lastModified(), a.lastModified());
                }
            });
            for (int i = keep; i < crashes.size(); i++) {
                try { crashes.get(i).delete(); } catch (Exception ignored) { }
            }
        } catch (Throwable ignored) {
        }
    }
}
