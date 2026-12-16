package com.terminaldeck;

import android.Manifest;
import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.RectF;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.util.TypedValue;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 终端面板 主 Activity：
 *  - 沉浸式全屏、屏幕常亮、不修改系统亮度
 *  - 跟随系统自动旋转（不锁方向，configChanges 自己处理尺寸变化）
 *  - USB 插拔：插 USB 拉起并播启动动画，拔 USB finish 回桌面
 *  - 物理相机键：前台拦截触发原厂相机拍照
 */
public class MainActivity extends Activity implements DeckView.Callback {

    static final String EXTRA_FROM_USB = "from_usb";
    static final String EXTRA_OPEN_CAMERA = "open_camera";
    static final int REQ_CAPTURE = 101;
    static final int REQ_CAM_PERM = 102;

    private DeckView deck;
    private boolean usbSession = false;
    private boolean pendingCamera = false;
    private File captureFile;
    private boolean rxRegistered = false;
    private int captureSeq = 0;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private FrameLayout rootLayout;
    private EditText locInput;
    private boolean locInputSyncing = false;

    private final BroadcastReceiver usbRx = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (intent == null || intent.getAction() == null) return;
            String action = intent.getAction();
            if (Intent.ACTION_POWER_DISCONNECTED.equals(action)) {
                if (usbSession) {
                    usbSession = false;
                    finish();
                }
            }
            // POWER_CONNECTED 的拉起/重播启动动画由 AndroidManifest 里的 UsbPowerReceiver 负责
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED);
        deck = new DeckView(this);
        deck.setCallback(this);
        setupLocationInput();
        applyImmersive();

        usbSession = UsbPowerReceiver.isUsbPlugged(this);

        IntentFilter f = new IntentFilter();
        f.addAction(Intent.ACTION_POWER_CONNECTED);
        f.addAction(Intent.ACTION_POWER_DISCONNECTED);
        registerReceiver(usbRx, f);
        rxRegistered = true;

        handleIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent);
    }

    private void handleIntent(Intent intent) {
        if (intent != null && intent.getBooleanExtra(EXTRA_FROM_USB, false)) {
            usbSession = true;
            // 电脑端 adb 的 am start 与手机侧插电广播可能前后脚都到：已经在前台/正在播启动动画时不重播
            if (deck != null && !deck.isBootShowing() && !hasWindowFocus()) deck.replayBoot();
        }
        if (intent != null && intent.getBooleanExtra(EXTRA_OPEN_CAMERA, false)) {
            intent.removeExtra(EXTRA_OPEN_CAMERA);
            ui.postDelayed(new Runnable() {
                @Override public void run() { triggerCamera(); }
            }, 200);
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        applyImmersive();
        if (deck != null) deck.startClient();
    }

    @Override
    protected void onResume() {
        super.onResume();
        applyImmersive();
    }

    @Override
    protected void onStop() {
        if (deck != null) deck.stopClient();
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        if (rxRegistered) {
            try { unregisterReceiver(usbRx); } catch (Exception ignored) { }
            rxRegistered = false;
        }
        ui.removeCallbacksAndMessages(null);
        if (deck != null) deck.destroyView();
        super.onDestroy();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) applyImmersive();
    }

    @SuppressWarnings("deprecation")
    private void applyImmersive() {
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_CAMERA || keyCode == KeyEvent.KEYCODE_FOCUS) {
            if (event.getRepeatCount() == 0) {
                triggerCamera();
            }
            return true;
        }
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (deck != null && deck.handleBack()) return true;
            return true; // 面板常驻，防止误触返回退出（拔线才退出）
        }
        if (keyCode == KeyEvent.KEYCODE_VOLUME_UP || keyCode == KeyEvent.KEYCODE_VOLUME_DOWN) {
            // 保留系统音量键行为
            return super.onKeyDown(keyCode, event);
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    public boolean onKeyUp(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_CAMERA || keyCode == KeyEvent.KEYCODE_FOCUS) {
            return true;
        }
        return super.onKeyUp(keyCode, event);
    }

    // ---------------- DeckView.Callback ----------------

    @Override
    public void onRequestCamera() {
        triggerCamera();
    }

    @Override
    public void onToast(String msg) {
        if (msg == null) return;
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }

    // ---------------- weather location search input ----------------

    private void setupLocationInput() {
        rootLayout = new FrameLayout(this);
        rootLayout.addView(deck, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        locInput = new EditText(this);
        locInput.setSingleLine(true);
        locInput.setHint("输入城市 / 区县，如 雁塔");
        locInput.setTextColor(0xFF56FF8A);
        locInput.setHintTextColor(0xFF2EA85C);
        locInput.setBackgroundColor(0xFF040B07);
        locInput.setPadding(14, 0, 10, 0);
        locInput.setImeOptions(EditorInfo.IME_ACTION_SEARCH);
        locInput.setInputType(InputType.TYPE_CLASS_TEXT);
        locInput.setVisibility(View.GONE);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(10, 10);
        lp.leftMargin = 10;
        lp.topMargin = 10;
        rootLayout.addView(locInput, lp);
        locInput.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) { }
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) { }
            @Override public void afterTextChanged(Editable s) {
                if (locInputSyncing) return;
                if (deck != null) deck.onLocationQueryChanged(s == null ? "" : s.toString());
            }
        });
        locInput.setOnEditorActionListener(new TextView.OnEditorActionListener() {
            @Override public boolean onEditorAction(TextView v, int actionId, KeyEvent event) {
                hideLocationKeyboard();
                return true;
            }
        });
        deck.addOnLayoutChangeListener(new View.OnLayoutChangeListener() {
            @Override public void onLayoutChange(View v, int l, int t, int r, int b,
                                                 int ol, int ot, int or, int ob) {
                if (locInput != null && locInput.getVisibility() == View.VISIBLE && deck != null) {
                    applyLocInputRect(deck.locationInputRect());
                }
            }
        });
        setContentView(rootLayout);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING
                | WindowManager.LayoutParams.SOFT_INPUT_STATE_UNCHANGED);
    }

    private void applyLocInputRect(RectF rc) {
        if (locInput == null || rc == null) return;
        int left = Math.max(0, Math.round(rc.left));
        int top = Math.max(0, Math.round(rc.top));
        int w = Math.max(40, Math.round(rc.width()));
        int h = Math.max(24, Math.round(rc.height()));
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) locInput.getLayoutParams();
        lp.width = w;
        lp.height = h;
        lp.leftMargin = left;
        lp.topMargin = top;
        locInput.setLayoutParams(lp);
        locInput.setPadding(Math.round(h * 0.26f), 0, Math.round(h * 0.18f), 0);
        locInput.setTextSize(TypedValue.COMPLEX_UNIT_PX, Math.max(18f, h * 0.46f));
    }

    private void showLocationKeyboard() {
        if (locInput == null) return;
        try {
            locInput.requestFocus();
            InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
            if (imm != null) imm.showSoftInput(locInput, InputMethodManager.SHOW_IMPLICIT);
            locInput.postDelayed(new Runnable() {
                @Override public void run() {
                    try {
                        InputMethodManager imm2 = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
                        if (imm2 != null) imm2.showSoftInput(locInput, InputMethodManager.SHOW_IMPLICIT);
                    } catch (Exception ignored) { }
                }
            }, 120);
        } catch (Exception ignored) { }
    }

    private void hideLocationKeyboard() {
        try {
            if (locInput != null) {
                InputMethodManager imm = (InputMethodManager) getSystemService(INPUT_METHOD_SERVICE);
                if (imm != null) imm.hideSoftInputFromWindow(locInput.getWindowToken(), 0);
                locInput.clearFocus();
            }
        } catch (Exception ignored) { }
    }

    @Override
    public void onLocationInputShow(String text, int left, int top, int width, int height) {
        if (locInput == null) return;
        locInputSyncing = true;
        String t = text == null ? "" : text;
        if (!t.equals(locInput.getText() == null ? "" : locInput.getText().toString())) {
            locInput.setText(t);
        }
        try { locInput.setSelection(locInput.getText().length()); } catch (Exception ignored) { }
        locInputSyncing = false;
        applyLocInputRect(new RectF(left, top, left + width, top + height));
        locInput.setVisibility(View.VISIBLE);
        locInput.post(new Runnable() {
            @Override public void run() { showLocationKeyboard(); }
        });
    }

    @Override
    public void onLocationInputHide() {
        hideLocationKeyboard();
        if (locInput != null) locInput.setVisibility(View.GONE);
    }

    // ---------------- camera ----------------

    private void triggerCamera() {
        if (deck != null && deck.isConfirmOpen()) return;
        if (Build.VERSION.SDK_INT >= 23) {
            if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                pendingCamera = true;
                requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAM_PERM);
                return;
            }
        }
        launchCamera();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_CAM_PERM) {
            boolean granted = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            if (granted) {
                if (pendingCamera) {
                    pendingCamera = false;
                    launchCamera();
                }
            } else {
                pendingCamera = false;
                onToast("需要相机权限");
            }
        }
    }

    private File captureDir() {
        File d = new File(getExternalFilesDir(null), "capture");
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private String stampName() {
        return "snap_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date()) + ".jpg";
    }

    private void launchCamera() {
        if (deck != null && deck.isConfirmOpen()) return;
        try {
            Intent ci = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            if (ci.resolveActivity(getPackageManager()) == null) {
                onToast("未找到相机应用");
                return;
            }
            String name = stampName();
            File f = new File(captureDir(), name);
            final Uri uri = Uri.parse("content://" + CaptureProvider.AUTHORITY + "/capture/" + name);
            captureFile = f;
            captureSeq++;
            ci.putExtra(MediaStore.EXTRA_OUTPUT, uri);
            ci.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            ci.setClipData(ClipData.newRawUri("output", uri));
            startActivityForResult(ci, REQ_CAPTURE);
        } catch (Exception ex) {
            captureFile = null;
            onToast("无法启动相机：" + (ex.getMessage() == null ? ex.getClass().getSimpleName() : ex.getMessage()));
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode != REQ_CAPTURE) {
            super.onActivityResult(requestCode, resultCode, data);
            return;
        }
        File f = captureFile;
        captureFile = null;
        if (resultCode != RESULT_OK) {
            if (f != null) f.delete();
            onToast("已取消拍照");
            return;
        }
        // 兜底：某些相机不写 EXTRA_OUTPUT，只回传缩略图
        Bitmap thumb = null;
        if (data != null) {
            Bundle ex = data.getExtras();
            Object o = ex == null ? null : ex.get("data");
            if (o instanceof Bitmap) thumb = (Bitmap) o;
        }
        finishCapture(f, thumb, captureSeq, 0);
    }

    /** 真实图片判定：能解析出宽高才算（190 字节的相机元数据 stub 不算）。 */
    private static boolean isDecodableImage(File f) {
        if (f == null || !f.exists() || f.length() <= 0) return false;
        try {
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            BitmapFactory.decodeFile(f.getAbsolutePath(), o);
            return o.outWidth > 0 && o.outHeight > 0;
        } catch (Exception e) {
            return false;
        }
    }

    private boolean saveThumbnail(Bitmap thumb, File f) {
        if (thumb == null || f == null) return false;
        try {
            File dir = f.getParentFile();
            if (dir != null && !dir.exists()) dir.mkdirs();
            FileOutputStream fos = new FileOutputStream(f);
            thumb.compress(Bitmap.CompressFormat.JPEG, 92, fos);
            fos.close();
            return isDecodableImage(f);
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * 等相机把照片真正写完再确认：有的相机 onActivityResult 返回时还在后台写文件，
     * 所以最多轮询约 1 秒；仍无效再用缩略图兜底，都不行才报失败（绝不上传坏文件）。
     */
    private void finishCapture(final File file, final Bitmap fallbackThumb, final int seq, final int attempt) {
        if (seq != captureSeq) return;
        if (isDecodableImage(file)) {
            if (deck != null) deck.showPhotoConfirm(file);
            return;
        }
        if (attempt < 7) {
            ui.postDelayed(new Runnable() {
                @Override public void run() { finishCapture(file, fallbackThumb, seq, attempt + 1); }
            }, 150);
            return;
        }
        if (fallbackThumb != null) {
            File out = file != null ? file : new File(captureDir(), stampName());
            if (saveThumbnail(fallbackThumb, out)) {
                if (seq == captureSeq && deck != null) deck.showPhotoConfirm(out);
                return;
            }
        }
        if (file != null) file.delete();
        if (deck != null) deck.hideConfirmDirect();
        onToast("拍照失败：相机未写入照片");
    }
}
