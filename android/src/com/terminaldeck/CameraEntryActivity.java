package com.terminaldeck;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.os.Bundle;
import android.provider.MediaStore;

/**
 * 系统「自定义按键（实体相机键）」入口（custom_key_pkgname/custom_key_clsname 指向这里）。
 *  - 插着 USB（终端面板模式）：转给 MainActivity 并触发面板的拍照→确认→上传流程
 *  - 拔线（普通手机）：照常启动原厂相机，行为与原系统一致
 */
public class CameraEntryActivity extends Activity {
    private static final String STOCK_CAM_PKG = "org.codeaurora.snapcam";
    private static final String STOCK_CAM_CLS = "com.android.camera.CameraLauncher";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        boolean plugged = UsbPowerReceiver.isUsbPlugged(this);
        if (plugged) {
            Intent i = new Intent(this, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK
                    | Intent.FLAG_ACTIVITY_CLEAR_TOP
                    | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            i.putExtra(MainActivity.EXTRA_OPEN_CAMERA, true);
            try {
                startActivity(i);
            } catch (Exception ignored) {
            }
        } else {
            launchStockCamera();
        }
        finish();
    }

    private void launchStockCamera() {
        try {
            Intent i = new Intent();
            i.setComponent(new ComponentName(STOCK_CAM_PKG, STOCK_CAM_CLS));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
            return;
        } catch (Exception ignored) {
        }
        try {
            Intent i = new Intent(MediaStore.INTENT_ACTION_STILL_IMAGE_CAMERA);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
        } catch (Exception ignored) {
        }
    }
}
