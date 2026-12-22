package app.dailypilot.companion;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.pm.ActivityInfo;
import android.database.ContentObserver;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Surface;

/**
 * 动态跟随系统「自动旋转 / 方向锁定」开关：
 * - 系统开启自动旋转（accelerometer_rotation == 1）：使用 SCREEN_ORIENTATION_USER，自由横竖屏自动旋转；
 * - 系统开启方向锁定（accelerometer_rotation == 0）：按 USER_ROTATION 锁定方向（默认竖屏），
 *   避免横握时 Android/HyperOS 在左下角弹出浮动旋转建议按钮误触。
 * 远程桌面页仍可通过 setManual(...) 临时手动切换横竖屏，一旦用户改动系统旋转开关即恢复跟随系统。
 */
final class OrientationGuard {
    private final Activity act;
    private final ContentResolver cr;
    private final ContentObserver observer;
    private boolean registered;
    private boolean manualOverride;

    private OrientationGuard(Activity act) {
        this.act = act;
        this.cr = act.getContentResolver();
        this.observer = new ContentObserver(new Handler(Looper.getMainLooper())) {
            @Override public void onChange(boolean selfChange, Uri uri) {
                manualOverride = false;
                apply();
            }
        };
    }

    static OrientationGuard attach(Activity act) {
        OrientationGuard g = new OrientationGuard(act);
        g.apply();
        try {
            Uri autoUri = Settings.System.getUriFor(Settings.System.ACCELEROMETER_ROTATION);
            Uri userUri = Settings.System.getUriFor(Settings.System.USER_ROTATION);
            if (autoUri != null) g.cr.registerContentObserver(autoUri, false, g.observer);
            if (userUri != null) g.cr.registerContentObserver(userUri, false, g.observer);
            g.registered = true;
        } catch (Throwable ignored) { }
        return g;
    }

    void onResume() {
        if (!manualOverride) apply();
    }

    void setManual(int orientation) {
        manualOverride = true;
        try {
            if (act.getRequestedOrientation() != orientation) {
                act.setRequestedOrientation(orientation);
            }
        } catch (Throwable ignored) { }
    }

    void apply() {
        try {
            int autoRot = Settings.System.getInt(cr, Settings.System.ACCELEROMETER_ROTATION, 0);
            int want;
            if (autoRot == 1) {
                want = ActivityInfo.SCREEN_ORIENTATION_USER;
            } else {
                int urot = Settings.System.getInt(cr, Settings.System.USER_ROTATION, Surface.ROTATION_0);
                if (urot == Surface.ROTATION_90) want = ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE;
                else if (urot == Surface.ROTATION_270) want = ActivityInfo.SCREEN_ORIENTATION_REVERSE_LANDSCAPE;
                else want = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT;
            }
            if (act.getRequestedOrientation() != want) {
                act.setRequestedOrientation(want);
            }
        } catch (Throwable ignored) { }
    }

    void detach() {
        if (!registered) return;
        registered = false;
        try { cr.unregisterContentObserver(observer); } catch (Throwable ignored) { }
    }
}
