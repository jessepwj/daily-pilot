package app.dailypilot.companion;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** 到眼镜的蓝牙连接：连上、发帧、等回包。所有 ask 调用都在工作线程里，不能在 GATT 回调线程里调。 */
@SuppressLint("MissingPermission")
final class Link {
    static final UUID SVC = UUID.fromString("de5bf728-d711-4e47-af26-65e3012a5dc7");
    static final UUID CH_NOTIFY = UUID.fromString("de5bf729-d711-4e47-af26-65e3012a5dc7");
    static final UUID CH_WRITE = UUID.fromString("de5bf72a-d711-4e47-af26-65e3012a5dc7");
    static final UUID CCCD = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");

    interface Match { boolean ok(byte[] payload); }

    private static final class Waiter {
        final int act; final Match m; final CountDownLatch latch = new CountDownLatch(1); volatile byte[] result;
        Waiter(int act, Match m) { this.act = act; this.m = m; }
    }

    interface Report { void onReport(int act, byte[] payload); }

    private final Context ctx;
    private final Proto.Parser parser = new Proto.Parser();
    private final List<Waiter> waiters = Collections.synchronizedList(new ArrayList<>());
    private volatile BluetoothGatt gatt;
    private volatile BluetoothGattCharacteristic wch;
    private volatile boolean ready;
    private volatile CountDownLatch readyLatch;
    volatile Runnable onDrop;                     // 连着的时候突然断了（不是我们自己 close）时回调，在 GATT 回调线程里，只能转手去做
    volatile Report report;                       // 收到无人等待的帧（眼镜主动上报）时回调
    volatile long lastFrameMs;
    volatile String lastFail = "";                // 最近一次连接失败的原因：bt_off / no_scan / gatt_timeout / no_service
    volatile int rssi = 0;                        // 最近一次扫描到眼镜的信号强度（dBm），0 = 没有

    Link(Context c) { ctx = c.getApplicationContext(); }

    boolean isReady() { return ready && gatt != null; }

    /** ready 变化时给耗电记录（Pw）开/关「眼镜连着」计时。 */
    private void setReady(boolean v) {
        if (v && !ready) Pw.on("conn_ms");
        else if (!v && ready) Pw.offAll("conn_ms");
        ready = v;
    }

    /** 扫描加连接；成功返回 true。DZZ 或别的设备占着眼镜时扫不到，返回 false。 */
    boolean connect(String mac, long timeoutMs) {
        close();
        BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter ad = bm.getAdapter();
        if (ad == null || !ad.isEnabled()) { lastFail = "bt_off"; Store.log(ctx, "蓝牙未开"); return false; }
        BluetoothDevice dev = scan(ad, mac, 6000);
        if (dev == null) { lastFail = "no_scan"; Store.log(ctx, "没扫到眼镜（被 DZZ 占着，或眼镜没开机/太远）"); return false; }
        readyLatch = new CountDownLatch(1);
        parser.reset();
        gatt = dev.connectGatt(ctx, false, cb, BluetoothDevice.TRANSPORT_LE);
        try {
            if (!readyLatch.await(timeoutMs, TimeUnit.MILLISECONDS)) {
                lastFail = "gatt_timeout";
                Store.log(ctx, "GATT 连接超时");
                close();
                return false;
            }
        } catch (InterruptedException e) { close(); return false; }
        if (ready) lastFail = "";
        return ready;
    }

    private BluetoothDevice scan(BluetoothAdapter ad, String mac, long ms) {
        BluetoothLeScanner sc = ad.getBluetoothLeScanner();
        if (sc == null) return null;
        final BluetoothDevice[] found = new BluetoothDevice[1];
        final CountDownLatch l = new CountDownLatch(1);
        ScanCallback scb = new ScanCallback() {
            @Override public void onScanResult(int type, ScanResult r) { found[0] = r.getDevice(); rssi = r.getRssi(); l.countDown(); }
        };
        List<ScanFilter> fl = new ArrayList<>();
        fl.add(new ScanFilter.Builder().setDeviceAddress(mac).build());
        long scanT0 = System.currentTimeMillis();
        try {
            sc.startScan(fl, new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), scb);
            l.await(ms, TimeUnit.MILLISECONDS);
        } catch (Exception e) { Store.log(ctx, "扫描失败 " + e); }
        finally { try { sc.stopScan(scb); } catch (Exception ignored) { } Pw.addMs("scan_ms", System.currentTimeMillis() - scanT0); }
        return found[0];
    }

    void close() {
        setReady(false);
        BluetoothGatt g = gatt;
        gatt = null;
        wch = null;
        if (g != null) { try { g.disconnect(); } catch (Exception ignored) { } try { g.close(); } catch (Exception ignored) { } }
        synchronized (waiters) { for (Waiter w : waiters) w.latch.countDown(); waiters.clear(); }
    }

    private final BluetoothGattCallback cb = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            Store.log(ctx, "GATT 状态 status=" + status + " state=" + newState);
            if (newState == 2) {
                g.requestMtu(185);
            } else {
                boolean wasReady = ready;
                setReady(false);
                CountDownLatch l = readyLatch;
                if (l != null) l.countDown();
                synchronized (waiters) { for (Waiter w : waiters) w.latch.countDown(); }
                try { g.close(); } catch (Exception ignored) { }
                if (gatt == g) gatt = null;
                Runnable od = onDrop;
                if (wasReady && od != null) { try { od.run(); } catch (Throwable ignored) { } }
            }
        }

        @Override public void onMtuChanged(BluetoothGatt g, int mtu, int status) {
            Store.log(ctx, "MTU " + mtu);
            g.discoverServices();
        }

        @Override public void onServicesDiscovered(BluetoothGatt g, int status) {
            BluetoothGattService s = g.getService(SVC);
            if (s == null) { lastFail = "no_service"; Store.log(ctx, "没找到眼镜服务"); g.disconnect(); return; }
            BluetoothGattCharacteristic n = s.getCharacteristic(CH_NOTIFY);
            wch = s.getCharacteristic(CH_WRITE);
            if (n == null || wch == null) { Store.log(ctx, "没找到特征"); g.disconnect(); return; }
            g.setCharacteristicNotification(n, true);
            BluetoothGattDescriptor d = n.getDescriptor(CCCD);
            d.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
            g.writeDescriptor(d);
        }

        @Override public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor d, int status) {
            setReady(status == 0);
            CountDownLatch l = readyLatch;
            if (l != null) l.countDown();
        }

        @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c) {
            feed(c.getValue());
        }

        @Override public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic c, byte[] value) {
            feed(value);
        }
    };

    private void feed(byte[] v) {
        if (v == null) return;
        lastFrameMs = System.currentTimeMillis();
        parser.feed(v, (act, p) -> {
            Store.log(ctx, "<- " + Integer.toHexString(act) + " " + Proto.hex(p));
            Waiter hit = null;
            synchronized (waiters) {
                for (Waiter w : waiters) {
                    if (w.act == act && (w.m == null || w.m.ok(p))) { hit = w; break; }
                }
                if (hit != null) waiters.remove(hit);
            }
            if (hit != null) { hit.result = p; hit.latch.countDown(); }
            else { Report r = report; if (r != null) r.onReport(act, p); }
        });
    }

    boolean send(int act, byte[] payload) {
        BluetoothGatt g = gatt;
        BluetoothGattCharacteristic c = wch;
        if (g == null || c == null || !ready) return false;
        c.setWriteType(BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE);
        Store.log(ctx, "-> " + Integer.toHexString(act) + " " + Proto.hex(payload));
        c.setValue(Proto.frame(act, payload));
        return g.writeCharacteristic(c);
    }

    /** 发一帧并等同动作的回包（match 为真才算）；超时返回 null。 */
    byte[] ask(int act, byte[] payload, long timeoutMs, Match m) {
        Waiter w = new Waiter(act, m);
        waiters.add(w);
        if (!send(act, payload)) { waiters.remove(w); return null; }
        try { w.latch.await(timeoutMs, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) { }
        waiters.remove(w);
        return w.result;
    }
}
