package com.terminaldeck;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;

import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * 只在 USB 连接电脑（而非普通充电头 AC）时拉起终端面板。
 *
 * 注意：本机（ALLTUU X / T58_VE）插电脑时 BatteryManager 报的是 AC powered，
 * 不是 USB powered，所以不能只看电池 plugged 类型，优先级：
 *  1) sticky 广播 android.hardware.usb.action.USB_STATE 的 configured=true（真正被 USB 主机枚举配置）
 *  2) BatteryManager EXTRA_PLUGGED 含 BATTERY_PLUGGED_USB（标准设备）
 *  3) 兜底：电脑端 adb reverse 隧道（127.0.0.1:8765）可达
 * 充电头不会枚举成 configured，也没有 adb reverse，所以不会误拉起。
 *
 * 注意广播 action 的官方字面量是 "android.intent.action.ACTION_POWER_CONNECTED"
 * （带 ACTION_ 前缀），Java 用 Intent.ACTION_POWER_CONNECTED 常量即可。
 */
public class UsbPowerReceiver extends BroadcastReceiver {

    @Override
    public void onReceive(final Context context, Intent intent) {
        if (intent == null) return;
        if (!Intent.ACTION_POWER_CONNECTED.equals(intent.getAction())) return;
        final Context app = context.getApplicationContext();
        if (app == null) return;
        // 判断放在后台线程：插电脑时 USB 枚举可能晚于 POWER_CONNECTED 广播（轮询最多 ~6 秒）
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                for (int i = 0; i < 30; i++) {
                    if (isUsbPlugged(app)) {
                        launch(app);
                        return;
                    }
                    try { Thread.sleep(200); } catch (InterruptedException e) { return; }
                }
            }
        }, "deck-usb-probe");
        t.setDaemon(true);
        t.start();
    }

    private static void launch(Context context) {
        try {
            Intent i = new Intent(context, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            i.putExtra(MainActivity.EXTRA_FROM_USB, true);
            context.startActivity(i);
        } catch (Exception ignored) {
        }
    }

    /** 是否正连接着 USB 主机（电脑）。 */
    public static boolean isUsbPlugged(Context context) {
        if (context == null) return false;
        // 1) USB_STATE sticky 广播：被 USB 主机枚举配置才是 true
        try {
            Intent usb = context.registerReceiver(null, new IntentFilter("android.hardware.usb.action.USB_STATE"));
            if (usb != null && usb.getBooleanExtra("configured", false)) return true;
        } catch (Exception ignored) {
        }
        // 2) 标准电池 plugged 类型
        try {
            Intent sticky = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (sticky != null) {
                int plugged = sticky.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0);
                if ((plugged & BatteryManager.BATTERY_PLUGGED_USB) != 0) return true;
            }
        } catch (Exception ignored) {
        }
        // 3) 兜底：电脑端 adb reverse 隧道可达
        Socket s = null;
        try {
            s = new Socket();
            s.connect(new InetSocketAddress("127.0.0.1", 8765), 120);
            return true;
        } catch (Exception e) {
            return false;
        } finally {
            if (s != null) {
                try { s.close(); } catch (Exception ignored) { }
            }
        }
    }
}
