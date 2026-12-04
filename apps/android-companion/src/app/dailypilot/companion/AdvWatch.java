package app.dailypilot.companion;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;

import java.util.ArrayList;
import java.util.List;

/**
 * 诊断工具：高频扫描一段时间，记录眼镜每次被听到的时间和信号强度（排查「眼镜什么时候在广播」用）。
 * 结论（2026-10-15 实测）：眼镜放着不动会休眠、不广播；开机或被拿起时先主动用经典蓝牙连手机，几秒后才广播 BLE。
 * 低功耗 PendingIntent 扫描（LOW_POWER+FIRST_MATCH）对这种稀疏广播一次都没触发，已弃用；自动连接改用 CamService 里的 ACL 信号。
 */
@SuppressLint("MissingPermission")
final class AdvWatch {
    private static volatile ScanCallback probeCb;
    private static volatile long probeLastLog = 0;

    /**
     * 诊断：持续高频扫描 sec 秒，把眼镜每次被听到的时间、信号强度、是否可连接记进 glasscam.log（同一秒内合并，最多每 3 秒一条）。
     * 用来回答「眼镜关机再开机、断开之后，它到底什么时候在广播」。只在排查时用（app.py adv_probe 秒数），用完自己会停。
     */
    static String probe(final Context c, final String mac, final int sec) {
        try {
            BluetoothManager bm = (BluetoothManager) c.getSystemService(Context.BLUETOOTH_SERVICE);
            BluetoothAdapter ad = bm == null ? null : bm.getAdapter();
            if (ad == null || !ad.isEnabled()) return "蓝牙没开";
            final BluetoothLeScanner sc = ad.getBluetoothLeScanner();
            if (sc == null) return "没有扫描器";
            if (probeCb != null) { try { sc.stopScan(probeCb); } catch (Throwable ignored) { } probeCb = null; }
            final int secs = Math.max(10, Math.min(1800, sec));
            probeCb = new ScanCallback() {
                @Override public void onScanResult(int type, ScanResult r) {
                    long now = System.currentTimeMillis();
                    if (now - probeLastLog < 3000) return;
                    probeLastLog = now;
                    Store.log(c, "adv_probe 听到眼镜 rssi=" + r.getRssi() + " connectable=" + (android.os.Build.VERSION.SDK_INT >= 26 && r.isConnectable()));
                }
                @Override public void onScanFailed(int code) { Store.log(c, "adv_probe 扫描失败 code=" + code); }
            };
            List<ScanFilter> fl = new ArrayList<>();
            fl.add(new ScanFilter.Builder().setDeviceAddress(mac).build());
            sc.startScan(fl, new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), probeCb);
            Store.log(c, "adv_probe 开始，持续 " + secs + " 秒");
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {
                @Override public void run() {
                    ScanCallback cb = probeCb;
                    if (cb != null) { try { sc.stopScan(cb); } catch (Throwable ignored) { } probeCb = null; Store.log(c, "adv_probe 结束"); }
                }
            }, secs * 1000L);
            return "ok，" + secs + " 秒";
        } catch (Throwable t) { return "异常 " + t; }
    }
}
