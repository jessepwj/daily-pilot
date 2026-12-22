package app.dailypilot.companion;

import android.annotation.SuppressLint;
import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothDevice;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.IntentFilter;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.location.Location;
import android.location.LocationManager;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;

import org.json.JSONObject;

import java.util.Calendar;

/**
 * 眼镜定时拍照服务：按规则（时间窗、在家、在动）每隔几分钟发一次拍照命令，
 * 每次连上先校时，攒够一批或到点就让眼镜开热点、把新文件取回手机。Mac 用 adb 读写 files/ 下的文件。
 */
@SuppressLint("MissingPermission")
public class CamService extends Service {
    private static final String CHANNEL = "glasscam_status";
    private static final long FAR = Long.MAX_VALUE / 4;

    private HandlerThread ht;
    private Handler h;
    private Link link;
    private PowerManager.WakeLock wl;
    private SharedPreferences sp;
    private AlarmManager am;
    private SensorManager sm;
    private volatile long lastStep;
    private ShotPolicy policy;
    private ShotPolicy.Decision lastDecision;
    private String uiPolicy = "";
    private int connectFails = 0;
    private int noAck = 0;
    private int xferFails = 0;
    private long lastXferTry = 0;
    private long lastSync = 0;
    private int battery = -1, charging = 0;
    private String lastReason = "";
    private volatile String glassMac = "";
    private volatile long aclLastMs = 0;                 // 眼镜上一次自己来找手机（手机没连着它时）的时刻
    private volatile boolean wantLink = false;           // 现在是否希望连着眼镜（允许拍照，或停拍但很快就开拍/眼镜刚醒）
    private long nextFindAt = 0;                         // 上次没扫到的话，到这个时刻才再扫（只在 h 线程上用）
    private boolean askedFind = false;                   // 这一轮就是专门来找眼镜的（它刚醒、刚断开，或蓝牙刚打开）
    private long holdLogMs = 0;
    private static final long HOLD_NIGHT_MS = 90 * 60_000L;   // 夜间停拍：离开拍不到 90 分钟就不断开
    private static final long HOLD_PAUSE_MS = 60 * 60_000L;   // 暂停：剩余不到 60 分钟就不断开
    private static final long HOLD_WAKE_MS = 60 * 60_000L;    // 停拍期间眼镜自己醒来连上来：挂着等 60 分钟（在家出门前戴上也算）

    /**
     * 眼镜开机或被拿起时，会先用经典蓝牙主动连一下手机（手机侧日志 ACL「Remote initiated」，A2DP/耳机策略禁了所以几百毫秒就断），
     * 几秒后才开始 BLE 广播。这一下是最早、最省电的「眼镜醒了」信号：收到就马上去连，并在广播出现前每 3 秒多试几次。
     * 实测 2026-10-15：20:16:12、20:44:47、20:47:58、21:09:14 都是这样；低功耗 PendingIntent 扫描盯广播反而一次没触发。
     */
    private final BroadcastReceiver aclRx = new BroadcastReceiver() {
        @Override public void onReceive(Context ctx, Intent i) {
            try {
                if (android.bluetooth.BluetoothAdapter.ACTION_STATE_CHANGED.equals(i.getAction())) {
                    // 蓝牙被关了又打开：马上去找眼镜，不等下一轮闹钟
                    if (i.getIntExtra(android.bluetooth.BluetoothAdapter.EXTRA_STATE, 0) == android.bluetooth.BluetoothAdapter.STATE_ON) {
                        Store.log(CamService.this, "蓝牙打开了，去找眼镜");
                        h.postDelayed(new Runnable() { @Override public void run() { connectFails = 0; seekGlasses(0); } }, 2_000);
                    }
                    return;
                }
                BluetoothDevice d = i.getParcelableExtra(BluetoothDevice.EXTRA_DEVICE);
                if (d == null) return;
                if (!glassMac.equalsIgnoreCase(d.getAddress())) { onOtherAcl(i, d); return; }
                if (BluetoothDevice.ACTION_ACL_DISCONNECTED.equals(i.getAction())) return;
                if (i.getIntExtra(BluetoothDevice.EXTRA_TRANSPORT, 0) == BluetoothDevice.TRANSPORT_LE) return;   // 自己连 GATT 产生的 LE 连接不算
                if (link.isReady()) return;   // 已经连着（我们刚连上它也会跟着来这一下），不用处理
                long now = System.currentTimeMillis();
                if (now - aclLastMs < 5_000) return;
                aclLastMs = now;
                sawGlasses(now);
                Store.log(CamService.this, "眼镜主动来找手机（经典蓝牙），马上去连");
                Timeline.add(CamService.this, "glasses", "acl_wake", null);
                h.post(new Runnable() { @Override public void run() { connectFails = 0; seekGlasses(5); } });
            } catch (Throwable t) { Store.log(CamService.this, "aclRx 异常 " + t); }
        }
    };

    /**
     * 停拍期间要不要让眼镜保持连着（空闲挂着，不拍照）。眼镜断开后几分钟就休眠、不再广播，
     * 08:00 开拍时手机就找不到它了（2026-10-16 07:46 本人开机，07:46:13 因夜间断开，08:00 一张没拍）。
     *   夜间：离开拍不到 90 分钟；暂停：剩余不到 60 分钟；在家/夜间/暂停：眼镜 60 分钟内自己醒来连过来。
     * 其余（深夜、到家、关闭拍照）照旧断开，让眼镜休眠省电；之后眼镜被戴上/拿起会自己来找手机（见 aclRx）。
     */
    private boolean holdWhileBlocked(Cfg c, String block, long now) {
        if ("disabled".equals(block)) return false;
        if ("night".equals(block) && untilWindowOpen(c, now) <= HOLD_NIGHT_MS) return true;
        if ("paused".equals(block) && c.pauseUntilMs - now <= HOLD_PAUSE_MS) return true;
        return aclLastMs > 0 && now - aclLastMs < HOLD_WAKE_MS;
    }

    // ---------- 车（连车的时候手机蓝牙一般会连上车机，可以辅助判断在车上；没配 car_bt_names 就不判断）----------
    // 两路判断：①经典蓝牙（BR/EDR）连接/断开广播里设备名含 car_bt_names；LE 连接不算（有的车的手机钥匙一直在用 LE）。
    // ②每轮查系统当前的蓝牙音频输出设备（A2DP/SCO）名字里有没有车。任一为真 = 在车上。其他经典蓝牙设备的连接/断开也记一笔，方便核对车的真实表现。
    private volatile boolean carAcl;
    private volatile long carAclMs;
    private String lastBtAudio = "";

    private static boolean nameHas(java.util.List<String> keys, String name) {
        if (name == null) return false;
        String n = name.toLowerCase();
        for (String k : keys) if (!k.isEmpty() && n.contains(k.toLowerCase())) return true;
        return false;
    }

    private void onOtherAcl(Intent i, BluetoothDevice d) {
        if (i.getIntExtra(BluetoothDevice.EXTRA_TRANSPORT, 0) == BluetoothDevice.TRANSPORT_LE) return;
        boolean up = BluetoothDevice.ACTION_ACL_CONNECTED.equals(i.getAction());
        String name = null;
        try { name = d.getName(); } catch (Throwable ignored) { }
        long now = System.currentTimeMillis();
        boolean car = nameHas(Cfg.load(this).carNames, name);
        if (car) { carAcl = up; carAclMs = now; }
        try {
            Store.log(this, "经典蓝牙" + (up ? "连上" : "断开") + "：" + name + (car ? "（车）" : ""));
            Store.append(this, "events", now, new JSONObject().put("ev", "bt_acl").put("up", up).put("name", name == null ? JSONObject.NULL : name).put("car", car));
            if (car) Timeline.add(this, "car", up ? "car_connect" : "car_disconnect", new JSONObject().put("name", name));
        } catch (Throwable ignored) { }
        if (car) h.postDelayed(new Runnable() { @Override public void run() { work(); } }, 3_000);   // 上车/下车马上过一遍策略，不等闹钟
        if (car && up) Loc.onCarConnected();   // 上车：定位按强证据进入密集取点，不等步数/位移（虚惊退避期间也进）
    }

    /**
     * 眼镜连不上时下一次去找的间隔：前 12 次每 10 秒（约 3 分钟，眼镜断开后只广播这么久），之后 30 秒、1、2、5、10 分钟，最长 15 分钟。
     * 眼镜不戴会自动休眠/关机，休眠时不广播，扫了也扫不到；它醒来（戴上、开机）会先用经典蓝牙主动连手机，aclRx 收到就马上去连并把计数清零，
     * 所以拉长间隔不影响重连，只是不再白扫（2026-10-16 一天白扫约 649 秒；原来最长 2 分钟一次，一天约 30 次/小时）。
     */
    static long findBackoffMs(int fails) {
        if (fails <= 12) return 10_000L;
        final long[] t = {30_000L, 60_000L, 120_000L, 300_000L, 600_000L};
        int i = fails - 13;
        return i < t.length ? t[i] : 900_000L;
    }

    private boolean inCar(Cfg c) {
        boolean audio = false;
        try {
            android.media.AudioManager am = (android.media.AudioManager) getSystemService(AUDIO_SERVICE);
            StringBuilder sb = new StringBuilder();
            for (android.media.AudioDeviceInfo di : am.getDevices(android.media.AudioManager.GET_DEVICES_OUTPUTS)) {
                int t = di.getType();
                if (t == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_A2DP || t == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO) {
                    String nm = String.valueOf(di.getProductName());
                    sb.append(t == android.media.AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ? "A2DP:" : "SCO:").append(nm).append(' ');
                    if (nameHas(c.carNames, nm)) audio = true;
                }
            }
            String cur = sb.toString().trim();
            if (!cur.equals(lastBtAudio)) { lastBtAudio = cur; Store.log(this, "蓝牙音频输出设备：" + (cur.isEmpty() ? "无" : cur)); }
        } catch (Throwable ignored) { }
        return carAcl || audio;
    }

    /** 马上去连眼镜；没连上隔 3 秒再试，最多再试 more 次（它醒来后要几秒才开始广播）。 */
    private void seekGlasses(final int more) {
        if (link.isReady()) return;
        askedFind = true;
        try { work(); } finally { askedFind = false; }
        if (more > 0 && !link.isReady() && wantLink) {
            h.postDelayed(new Runnable() { @Override public void run() { seekGlasses(more - 1); } }, 3_000);
        }
    }

    /** 记下见到眼镜的时刻（连着、刚断开、自己来找手机都算）；存盘，程序重启后还认得它刚才在。 */
    private void sawGlasses(long now) { sp.edit().putLong("glassSeen", now).apply(); }

    /** 眼镜按低权重处理（偶尔才用）又一小时没见过它：不去扫，等它醒来自己找手机（见 aclRx）。 */
    private boolean waitForGlasses(Cfg c, long now) {
        return c.glassesLowPriority && now - sp.getLong("glassSeen", 0) > HOLD_WAKE_MS;
    }

    /**
     * 这一轮要不要去扫眼镜。定位、看护这些模块每 2–5 分钟就把服务叫醒一次，不能每次都顺手扫一遍：
     * 2026-12 的账是 18 天扫了 5104 次、每天 72 分钟，一次都没扫到。
     */
    private boolean mayFind(Cfg c, long now) {
        return askedFind || (now >= nextFindAt && !waitForGlasses(c, now));
    }

    /** 没连着时，为了找它最早几点该醒；不打算找就不为它醒。 */
    private long nextFind(Cfg c, long now) {
        return waitForGlasses(c, now) ? FAR : Math.max(nextFindAt, now + 10_000);
    }

    @Override public void onCreate() {
        super.onCreate();
        Migrate.run(this);   // 升级后只做一次的调整（见 Migrate）
        sp = getSharedPreferences("gc", MODE_PRIVATE);
        policy = new ShotPolicy(sp);
        am = (AlarmManager) getSystemService(ALARM_SERVICE);
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "glasscam:work");
        wl.setReferenceCounted(false);
        link = new Link(this);
        battery = sp.getInt("batt", -1);
        charging = sp.getInt("battCh", 0);
        ht = new HandlerThread("glasscam");
        ht.start();
        h = new Handler(ht.getLooper());
        lastCnt = sp.getInt("cnt", -1);
        link.report = (act, p) -> onGlassReport(act, p);
        link.onDrop = new Runnable() {
            @Override public void run() {
                // 眼镜断开后会广播一小段时间再休眠：马上去重连，不等下一个闹钟
                Store.log(CamService.this, "眼镜突然断开，马上去重连");
                sawGlasses(System.currentTimeMillis());
                h.post(new Runnable() { @Override public void run() { connectFails = 0; seekGlasses(5); } });
            }
        };
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.deleteNotificationChannel("glasscam");   // 旧的静默渠道（常驻通知被折叠看不见）
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "眼镜拍照状态", NotificationManager.IMPORTANCE_LOW));
        goForeground();
        sm = (SensorManager) getSystemService(SENSOR_SERVICE);
        Sensor step = sm.getDefaultSensor(Sensor.TYPE_STEP_DETECTOR);
        if (step != null) {
            stepListener = new SensorEventListener() {
                @Override public void onSensorChanged(SensorEvent e) { lastStep = System.currentTimeMillis(); ModHost.lastStepMs = lastStep; policy.onStep(lastStep); }
                @Override public void onAccuracyChanged(Sensor s, int a) { }
            };
            sm.registerListener(stepListener, step, SensorManager.SENSOR_DELAY_NORMAL);
        }
        IntentFilter af = new IntentFilter(BluetoothDevice.ACTION_ACL_CONNECTED);
        af.addAction(BluetoothDevice.ACTION_ACL_DISCONNECTED);
        af.addAction(android.bluetooth.BluetoothAdapter.ACTION_STATE_CHANGED);
        if (android.os.Build.VERSION.SDK_INT >= 33) registerReceiver(aclRx, af, Context.RECEIVER_EXPORTED);
        else registerReceiver(aclRx, af);
        PcBridge.sync(this);
        AiReplyWatch.resumePending(this);   // 装完新版或重启后，还在等的 AI 回复接着等（夜里不录音时，录音服务不会起来）
        Store.log(this, "服务启动 v1.1.0");
    }

    private SensorEventListener stepListener;
    private String uiBlock = null;
    private boolean uiMoving = false;
    private int uiWindowStartMin = 420;
    private long uiPauseUntil = 0;
    private int uiBatteryFloor = 25;

    private Notification buildNotif(String title, String line1, String line2) {
        PendingIntent open = PendingIntent.getActivity(this, 2, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this, CHANNEL).setContentTitle(title).setContentText(line1)
                .setStyle(new Notification.BigTextStyle().bigText(line1 + (line2.isEmpty() ? "" : "\n" + line2)))
                .setSmallIcon(Notifs.statIcon(this)).setOngoing(true).setOnlyAlertOnce(true)
                .setShowWhen(true).setWhen(System.currentTimeMillis()).setContentIntent(open).build();
    }

    private Notification lastNotif;
    private String shownStatus = "";

    /** 常驻通知：说的话和上次一样就不重发（每发一次，系统和所有听通知的软件都要醒一次）。 */
    private void showStatus(String title, String l1, String l2) {
        String said = title + "\n" + l1 + "\n" + l2;
        if (said.equals(shownStatus)) return;
        shownStatus = said;
        lastNotif = buildNotif(title, l1, l2);
        ((NotificationManager) getSystemService(NOTIFICATION_SERVICE)).notify(1, lastNotif);
    }

    private void goForeground() {
        if (lastNotif == null) lastNotif = buildNotif("Daily Pilot 正在帮你记着今天", "通知和去过的地方都在记", "");
        if (android.os.Build.VERSION.SDK_INT >= 29) {
            try {
                Cfg cur = Cfg.load(this);
                boolean btOk = android.os.Build.VERSION.SDK_INT < 31
                        || checkSelfPermission("android.permission.BLUETOOTH_CONNECT") == android.content.pm.PackageManager.PERMISSION_GRANTED;
                int fgsType = (cur != null && cur.glassOn() && btOk)
                        ? ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE
                        : ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC;
                startForeground(1, lastNotif, fgsType);
            } catch (Throwable t) {
                Store.log(this, "CamService startForeground 失败: " + t);
                stopSelf();
            }
            return;
        }
        startForeground(1, lastNotif);
    }

    private static String hm(long t) { return new java.text.SimpleDateFormat("HH:mm").format(new java.util.Date(t)); }

    private String batText() {
        if (battery < 0) return "眼镜电量未知";
        long at = sp.getLong("battAt", 0);
        String t = "眼镜 " + battery + "%" + (charging != 0 ? "（充电中）" : "");
        return link.isReady() || at == 0 ? t : t + "（读于 " + hm(at) + "）";
    }

    /** 每轮结束刷新常驻通知：标题行就是「状态 · 眼镜电量 · 连接」，正文第二层写细节；同样的话写进 summary.txt 给界面看。 */
    private void updateStatusNotification(long next) {
        try {
            Cfg cur = null;
            try { cur = Cfg.load(this); } catch (Throwable ignored) { }
            if (cur == null || !cur.glassOn() || (cur.glassesLowPriority && !link.isReady())) { plainStatusNotification(); return; }   // 没接眼镜，或低权重且当前未连上：常驻通知以录音/日常记录为主
            long now = System.currentTimeMillis();
            long lastShot = sp.getLong("lastShot", 0);
            String state, why;
            if (uiBlock != null) {
                switch (uiBlock) {
                    case "night": state = "夜间停拍"; why = String.format("夜间停拍中，%02d:%02d 自动恢复", uiWindowStartMin / 60, uiWindowStartMin % 60); break;
                    case "home": state = "在家停拍"; why = "在家，已停拍，离开家后自动恢复"; break;
                    case "paused": state = "已暂停"; why = "已暂停到 " + hm(uiPauseUntil); break;
                    default: state = "拍照已关"; why = "拍照已关闭（配置里 enabled=false）";
                }
            } else if (link.isReady()) {
                boolean low = battery >= 0 && battery < uiBatteryFloor && charging == 0;
                state = low ? "电量低停拍" : "运行中";
                why = low ? "眼镜电量低于 " + uiBatteryFloor + "% 暂停拍照，请充电" : "运行中，眼镜已连接" + (uiPolicy.isEmpty() ? (uiMoving ? "（在动）" : "（没动）") : "（" + uiPolicy + "）");
            } else {
                long gap = Math.max(1, (next - now) / 60_000);
                state = "眼镜未连接";
                why = "眼镜未连接（可能没开机或离得远），约 " + gap + " 分钟后重试";
            }
            String title = state + " · " + batText() + (link.isReady() && uiBlock == null ? " · 已连接" : "");
            String l1 = why;
            String l2 = (lastShot == 0 ? "还没拍过" : "上次拍照 " + hm(lastShot)) + " · 今天拍 " + sp.getInt("shots_" + Store.day(now), 0)
                    + " 张 · 待传 " + sp.getInt("pending", 0) + " 张 · 下次检查 " + hm(next);
            long lt = sp.getLong("lastTransfer", 0);
            if (lt != 0) l2 += " · 上次传输 " + hm(lt);
            showStatus(title, l1, l2);
            try (java.io.FileOutputStream w = new java.io.FileOutputStream(new java.io.File(Store.root(this), "summary.txt"))) {
                w.write((hm(now) + " 更新\n" + title + "\n" + l1 + "\n" + l2 + "\n程序在后台正常运行，不是停了\n").getBytes("UTF-8"));
            }
        } catch (Throwable ignored) { }
    }

    /**
     * 没接眼镜时的常驻通知（绝大多数用户都是这种）：一句话说清现在在记什么，第二行放最新一篇连环画的名字，点开就是连环画页。
     * 不出现「眼镜」「拍照」「配置」这些词。
     */
    private void plainStatusNotification() {
        try {
            long now = System.currentTimeMillis();
            String l1 = "通知和去过的地方都在记";
            try {
                JSONObject rec = Rec.status(this);
                String st = rec == null ? "off" : rec.optString("state", "off");
                if ("recording".equals(st)) l1 = "正在录音 · 通知和去过的地方也在记";
                else if ("night".equals(st)) l1 = "夜里不录音 · 通知和去过的地方照常在记";
                else if ("starting".equals(st)) l1 = "录音正在启动 · 通知和去过的地方都在记";
                else if (!"off".equals(st)) l1 = "录音暂停中 · 通知和去过的地方照常在记";
            } catch (Throwable ignored) { }
            String l2 = StoryView.latestLine(this);
            showStatus("Daily Pilot 正在帮你记着今天", l1, l2);
            try (java.io.FileOutputStream w = new java.io.FileOutputStream(new java.io.File(Store.root(this), "summary.txt"))) {
                w.write((hm(now) + " 更新\n" + l1 + "\n" + l2 + "\n程序在后台正常运行，不是停了\n").getBytes("UTF-8"));
            }
        } catch (Throwable ignored) { }
    }

    /** 眼镜电量读到了：记下数值和读取时间；低于停拍线（25%）和停传线（20%）各提醒本人一次，充电或回到停拍线 +10% 以上才重新武装。 */
    private void onBattery(int pct, int chg, long now) {
        battery = pct;
        charging = chg;
        sp.edit().putInt("batt", pct).putInt("battCh", chg).putLong("battAt", now).apply();
        try {
            int floor = uiBatteryFloor;
            if (chg != 0 || pct >= floor + 10) { sp.edit().putBoolean("alert25", false).putBoolean("alert20", false).apply(); return; }
            if (pct < 20 && !sp.getBoolean("alert20", false)) {
                if (Notifs.remind(this, 11, "眼镜电量 " + pct + "%，已停止拍照和传输", "眼镜电量低于 20% 会暂停 Wi-Fi 传输，拍照也已停。请给眼镜充电，充到 " + floor + "% 以上自动恢复。", false))
                    sp.edit().putBoolean("alert20", true).putBoolean("alert25", true).apply();
            } else if (pct < floor && !sp.getBoolean("alert25", false)) {
                if (Notifs.remind(this, 10, "眼镜电量 " + pct + "%，已停拍", "眼镜电量低于 " + floor + "% 已停止拍照（低于 20% 还会停止传输）。请给眼镜充电，充到 " + floor + "% 以上自动恢复拍照。", false))
                    sp.edit().putBoolean("alert25", true).apply();
            }
        } catch (Throwable t) { Store.log(this, "电量提醒异常 " + t); }
    }

    private void readBattery() {
        byte[] b = link.ask(Proto.ACT_BATTERY, new byte[]{0, 0}, 3000, p -> p.length >= 2);
        if (b != null) onBattery(b[0] & 0xFF, b[1] & 0xFF, System.currentTimeMillis());
    }

    /** 固件版本：0x43 回包头 4 个 u16（大端）是各字符串长度，后面依次是字符串，第一个就是固件版本。读不到就不显示。 */
    private void readFirmware() {
        try {
            if (!sp.getString("fw", "").isEmpty()) return;
            byte[] r = link.ask(Proto.ACT_DEVINFO, new byte[0], 3000, null);
            if (r == null || r.length < 10) return;
            int n = ((r[0] & 0xFF) << 8) | (r[1] & 0xFF);
            if (n <= 0 || 9 + n > r.length) return;   // 头：4 个 u16 长度 + 1 个 0x00，之后才是字符串
            String fw = new String(r, 9, n, "US-ASCII");
            if (fw.matches("[ -~]+")) sp.edit().putString("fw", fw).apply();
        } catch (Throwable ignored) { }
    }

    @Override public int onStartCommand(Intent i, int flags, int startId) {
        goForeground();
        PcBridge.sync(this);
        h.post(this::work);
        return START_STICKY;
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public void onDestroy() {
        Store.log(this, "服务被停");
        try { if (sm != null && stepListener != null) { sm.unregisterListener(stepListener); stepListener = null; } } catch (Throwable ignored) { }
        try { PcBridge.stop(); } catch (Throwable ignored) { }
        try { unregisterReceiver(aclRx); } catch (Throwable ignored) { }
        try { ModHost.stopAll(this); } catch (Throwable ignored) { }
        link.close();
        ht.quit();
        super.onDestroy();
    }

    // ---------- 规则 ----------

    private String currentSsid() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
            WifiInfo wi = wm.getConnectionInfo();
            String s = wi == null ? null : wi.getSSID();
            if (s == null || s.contains("unknown ssid")) return null;
            if (s.startsWith("\"") && s.endsWith("\"") && s.length() >= 2) s = s.substring(1, s.length() - 1);
            return s;
        } catch (Exception e) { return null; }
    }

    private Location bestLoc() {
        Location best = null;
        try {
            LocationManager lm = (LocationManager) getSystemService(LOCATION_SERVICE);
            for (String p : new String[]{LocationManager.PASSIVE_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER}) {
                Location l = lm.getLastKnownLocation(p);
                if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
            }
        } catch (Exception ignored) { }
        return best;
    }

    private boolean isMoving(long now) {
        if (now - lastStep < 90_000) return true;
        Location l = bestLoc();
        return l != null && now - l.getTime() < 180_000 && l.hasSpeed() && l.getSpeed() >= 2.0f;
    }

    private String homeBasis = "none";

    /** 本人定：定位权重最高。定位够新就只看定位（离家不超过半径算在家）；没有新鲜定位才用 Wi-Fi 补（连着家里 Wi-Fi 算在家）。 */
    private boolean atHome(Cfg c, String ssid, long now) {
        Location l = bestLoc();
        if (c.homeLocSet() && l != null && now - l.getTime() < c.homeLocFreshSec * 1000L) {   // 没设家的位置就不按位置判断
            float[] d = new float[1];
            Location.distanceBetween(l.getLatitude(), l.getLongitude(), c.homeLat, c.homeLon, d);
            homeBasis = "loc:" + Math.round(d[0]) + "m";
            return d[0] <= c.homeRadius;
        }
        if (ssid != null && c.homeSsids.contains(ssid)) { homeBasis = "wifi"; return true; }
        homeBasis = l == null ? "none" : "stale_loc";
        return false;
    }

    private static int minuteOfDay(long t) {
        Calendar c = Calendar.getInstance();
        c.setTimeInMillis(t);
        return c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE);
    }

    private static boolean inWindow(Cfg c, long t) {
        int m = minuteOfDay(t);
        return c.windowStartMin <= c.windowEndMin ? (m >= c.windowStartMin && m < c.windowEndMin)
                : (m >= c.windowStartMin || m < c.windowEndMin);
    }

    private static long untilWindowOpen(Cfg c, long t) {
        int m = minuteOfDay(t);
        int d = c.windowStartMin - m;
        if (d <= 0) d += 24 * 60;
        return d * 60_000L;
    }

    private String blockReason(Cfg c, long now, boolean home) {
        if (!c.glassOn()) return "disabled";   // 总开关关了，或没配眼镜地址
        if (now < c.pauseUntilMs) return "paused";
        if (!inWindow(c, now)) return "night";
        if (c.atHomeStop && home) return "home";
        return null;
    }

    // ---------- 一轮 ----------

    private void work() {
        wl.acquire(150_000);
        Pw.on("wake_ms");
        long now = System.currentTimeMillis();
        final long workStart = android.os.SystemClock.elapsedRealtime();
        sp.edit().putInt("wk_" + Store.day(now), sp.getInt("wk_" + Store.day(now), 0) + 1).apply();
        long due = sp.getLong("schedAt", 0);
        if (due > 0 && now - due > 20_000) {
            // 闹钟迟到：系统（HyperOS）可能把精确闹钟对齐或延后，留证据看迟到多久
            try { Store.append(this, "events", now, new JSONObject().put("ev", "late").put("late_s", (now - due) / 1000)); } catch (Exception ignored) { }
        }
        long next = now + 300_000;
        JSONObject st = new JSONObject();
        Cfg modCfg = null;
        try {
            Cfg c = Cfg.load(this);
            modCfg = c;
            glassMac = c.mac;
            uiBatteryFloor = c.batteryFloor;
            String ssid = currentSsid();
            boolean home = atHome(c, ssid, now);
            boolean moving = c.forceMoving || isMoving(now);
            ShotPolicy.Decision dec = policy.decide(c, bestLoc(), ssid, now, home, battery, charging, inCar(c));
            lastDecision = dec;
            uiPolicy = dec.sec <= 0 ? dec.place + " · 自动拍照已关" : dec.why + " · 约每 " + minText(dec.sec) + "拍一张";
            glassTick(c, now);
            String block = blockReason(c, now, home);
            uiBlock = block; uiMoving = moving; uiWindowStartMin = c.windowStartMin; uiPauseUntil = c.pauseUntilMs;
            st.put("ssid", ssid == null ? JSONObject.NULL : ssid).put("home", home).put("home_basis", homeBasis).put("moving", moving);
            if (block != null) {
                boolean hold = holdWhileBlocked(c, block, now);
                wantLink = hold;
                // 眼镜醒着或快到开拍时间：连上并空闲挂着，到点直接拍。眼镜休眠时不整夜每 5 分钟去扫（10-15 夜里一晚扫了约 100 次），等它醒来自己来找手机
                if (hold && !link.isReady() && mayFind(c, now)) connect(c);
                // 到家或夜间前眼镜里可能还有没传的：收工前最后传一次（热点约 15 秒，传完立刻断开）
                if ((block.equals("home") || block.equals("night")) && link.isReady() && flushDue(now)) {
                    Store.log(this, "收工前补传：" + block);
                    transfer(c, now);
                }
                if (link.isReady()) {
                    if (!hold) { Store.log(this, "停拍：" + block + "，断开眼镜"); link.close(); }
                    else if (now - holdLogMs > 10 * 60_000L) { holdLogMs = now; Store.log(this, "停拍：" + block + "，眼镜保持连着（很快开拍或刚醒来）"); }
                }
                lastReason = block;
                if (block.equals("night")) next = now + Math.min(1_800_000L, untilWindowOpen(c, now));
                if (hold && !link.isReady()) next = Math.min(next, nextFind(c, now));
            } else {
                if (!"ok".equals(lastReason)) { connectFails = 0; nextFindAt = 0; }   // 刚从停拍/夜间/在家恢复：重新从「密集找」开始
                lastReason = "ok";
                wantLink = true;
                if (!link.isReady() && (c.shootNow || c.transferNow || mayFind(c, now))) connect(c);
                if (link.isReady()) {
                    if (now - lastSync > 3 * 3600_000L) syncTime(now);
                    boolean xnow = c.transferNow;
                    if (xnow) Cfg.clearOneShot(this, "transfer_now");
                    if (xnow || transferDue(c, now)) transfer(c, now);
                    long now2 = System.currentTimeMillis();
                    boolean forced = c.shootNow;
                    if (forced) Cfg.clearOneShot(this, "shoot_now");
                    String evt = null;
                    if (!forced) evt = policy.event(c, dec, now2, Math.max(sp.getLong("lastShot", 0), sp.getLong("lastShotTry", 0)), lastStep);
                    if (forced || evt != null || shotDue(c, dec.sec, now2)) shoot(c, dec, moving, now2, forced, evt);
                    next = computeNext(c, dec, System.currentTimeMillis());
                } else {
                    // 眼镜断开后只广播几分钟、之后休眠不广播：前 12 次每 10 秒找一次（约 3 分钟），再放慢，最长 15 分钟（见 findBackoffMs）
                    next = Math.min(now + 900_000, nextFind(c, now));
                    // 「拍一张」「传一次」只管点的这一下：没连上就作罢，免得几小时后眼镜连上了突然拍一张
                    if (c.shootNow) Cfg.clearOneShot(this, "shoot_now");
                    if (c.transferNow) Cfg.clearOneShot(this, "transfer_now");
                    if (c.shootNow || c.transferNow) Store.log(this, "没连上眼镜，这次的" + (c.shootNow ? "拍照" : "传图") + "作罢");
                }
            }
            if (link.isReady()) sawGlasses(System.currentTimeMillis());
            if (!lastReason.equals(sp.getString("stateReason", ""))) {
                // 状态变化记一笔，Mac 侧据此生成覆盖说明（几点到几点为什么没拍）
                sp.edit().putString("stateReason", lastReason).apply();
                Store.append(this, "events", now, new JSONObject().put("ev", "state").put("reason", lastReason)
                        .put("home", home).put("moving", moving).put("ssid", ssid == null ? JSONObject.NULL : ssid));
            }
            long lastShot = sp.getLong("lastShot", 0);
            st.put("now_iso", Store.iso(now)).put("allowed", block == null).put("reason", lastReason)
                    .put("connected", link.isReady()).put("battery", battery).put("charging", charging)
                    .put("pending", sp.getInt("pending", 0)).put("shots_today_ok", sp.getInt("shots_" + Store.day(now), 0))
                    .put("last_shot", lastShot == 0 ? JSONObject.NULL : Store.iso(lastShot))
                    .put("last_transfer", sp.getLong("lastTransfer", 0) == 0 ? JSONObject.NULL : Store.iso(sp.getLong("lastTransfer", 0)))
                    .put("recording", sp.getLong("recUntil", 0) > now ? sp.getString("recKind", "") : JSONObject.NULL)
                    .put("battery_at", sp.getLong("battAt", 0) == 0 ? JSONObject.NULL : (Object) sp.getLong("battAt", 0))
                    .put("fw", sp.getString("fw", ""))
                    .put("rssi", link.rssi)
                    .put("link_state", link.isReady() ? "connected" : (link.lastFail.isEmpty() ? "unknown" : link.lastFail))
                    .put("mode", block != null ? block : (battery >= 0 && battery < c.batteryFloor && charging == 0 ? "low_battery" : (moving ? "moving" : "still")))
                    .put("place", dec.place).put("place_kind", dec.kind).put("interval_sec", dec.sec).put("policy_why", dec.why)
                    .put("in_car", dec.inCar).put("walking", dec.walking).put("transit", dec.transit).put("talking", dec.talking)
                    .put("speech_ratio", dec.speech < 0 ? (Object) JSONObject.NULL : (Object) Double.valueOf(Math.round(dec.speech * 100) / 100.0))
                    .put("manual_today", sp.getInt("manual_" + Store.day(now), 0)).put("speech_floor", Speech.floorRms()).put("speech_muted", Speech.muted).put("speech_stat_s", new JSONObject().put("muted", Speech.statMutedMs / 1000).put("fed", Speech.statFedMs / 1000).put("voiced", Speech.statVoicedMs / 1000)).put("interval_factor", dec.factor)
                    .put("pause_until", c.pauseUntilMs)
                    .put("next_wake", Store.iso(next)).put("connect_fails", connectFails).put("xfer_fails", xferFails)
                    .put("version", appVersion());
        } catch (Throwable t) {
            Store.log(this, "work 异常 " + t);
            next = now + 60_000;
        } finally {
            // 功能模块放在眼镜流程之后，且各自 try/catch：它们出错不能耽误拍照
            try {
                long mn = System.currentTimeMillis();
                if (modCfg == null) modCfg = Cfg.load(this);
                ModHost.tick(this, modCfg, mn);
                long want = ModHost.wantNext(mn);
                if (want > 0 && want < next) { next = Math.max(want, mn + 30_000); st.put("next_wake", Store.iso(next)); }
            } catch (Throwable t) { Store.log(this, "ModHost 异常 " + t); }
            try {
                long wk = System.currentTimeMillis();
                String dk = Store.day(wk);
                sp.edit().putLong("wkms_" + dk, sp.getLong("wkms_" + dk, 0) + (android.os.SystemClock.elapsedRealtime() - workStart)).apply();
                st.put("wakes_today", sp.getInt("wk_" + dk, 0)).put("work_ms_today", sp.getLong("wkms_" + dk, 0))
                        .put("connect_ms_today", sp.getLong("conms_" + dk, 0)).put("hotspot_ms_today", sp.getLong("xfms_" + dk, 0));
            } catch (Throwable ignored) { }
            Store.writeStatus(this, st);
            updateStatusNotification(Math.max(next, System.currentTimeMillis() + 10_000));
            schedule(Math.max(next, System.currentTimeMillis() + 10_000));
            if (wl.isHeld()) wl.release();
            Pw.offAll("wake_ms");
        }
    }

    // ---------- 眼镜原有功能（本人 10-15：录像、录音做成开关，默认全关；要用时本人或 AI 打开）----------
    // 开关 glass_video / glass_audio（config.json，默认 false）；指令 glass_cmd = video_start|video_stop|audio_start|audio_stop（一次性，读后清除）。
    // 眼镜自己按它的录制时长（DZZ「录制设置」：录像 3 分钟、录音 30 分钟）自动结束，glass_video_sec / glass_audio_sec 只用来估结束时刻。
    // 录制期间不拍照；结束后把 pending 加一，下一次传输会把 mp4/wav 一起拿下来。

    private void glassTick(Cfg c, long now) {
        try {
            long ru = sp.getLong("recUntil", 0);
            if (ru > 0 && now > ru + 15_000) {   // 眼镜侧自己到时间停了
                sp.edit().putLong("recUntil", 0).putInt("pending", sp.getInt("pending", 0) + 1).apply();
                Timeline.add(this, "glasses", "rec_end", new JSONObject().put("kind", sp.getString("recKind", "")).put("by", "auto"));
            }
            String cmd = c.raw.optString("glass_cmd", "");
            if (cmd.isEmpty()) return;
            JSONObject clear = new JSONObject().put("glass_cmd", JSONObject.NULL);
            ConfigWatch.patchConfig(this, clear, "app", null);
            glassCmd(c, cmd, now);
        } catch (Throwable t) { Store.log(this, "glassTick 异常 " + t); }
    }

    private void glassCmd(Cfg c, String cmd, long now) throws Exception {
        if (cmd.equals("sync_time") || cmd.equals("read_battery")) {   // 无害的读写，不需要开关
            if (!link.isReady()) connect(c);
            if (!link.isReady()) { Timeline.add(this, "glasses", "cmd_fail", new JSONObject().put("cmd", cmd).put("err", "no_link")); return; }
            if (cmd.equals("sync_time")) syncTime(now); else readBattery();
            Timeline.add(this, "glasses", cmd, new JSONObject().put("ok", true).put("battery", battery));
            return;
        }
        if (cmd.equals("get_volume") || cmd.startsWith("set_volume:") || cmd.startsWith("speak:")) { glassSound(cmd, now); return; }
        boolean video = cmd.startsWith("video_"), audio = cmd.startsWith("audio_");
        boolean start = cmd.endsWith("_start"), stop = cmd.endsWith("_stop");
        if (!(video || audio) || !(start || stop)) { Timeline.add(this, "glasses", "cmd_bad", new JSONObject().put("cmd", cmd)); return; }
        String sw = video ? "glass_video" : "glass_audio";
        if (!c.raw.optBoolean(sw, false)) {
            Store.log(this, "眼镜指令 " + cmd + " 被拒：开关 " + sw + " 是关的");
            Timeline.add(this, "glasses", "cmd_denied", new JSONObject().put("cmd", cmd).put("switch", sw));
            return;
        }
        if (!link.isReady()) connect(c);
        if (!link.isReady()) { Timeline.add(this, "glasses", "cmd_fail", new JSONObject().put("cmd", cmd).put("err", "no_link")); return; }
        final int code = video ? (start ? 2 : 3) : (start ? 8 : 0x0c);
        long t1 = System.currentTimeMillis();
        byte[] r = link.ask(Proto.ACT_CONTROL, new byte[]{2, 1, (byte) code}, 6000, p -> p.length >= 3 && p[0] == 2 && p[1] == 1 && (p[2] & 0xFF) == code);
        boolean ack = r != null;
        JSONObject d = new JSONObject().put("cmd", cmd).put("ack", ack).put("reply", Proto.hex(r));
        Timeline.addAt(this, t1, "glasses", cmd, d);
        Store.append(this, "events", t1, new JSONObject().put("ev", cmd).put("ack", ack).put("reply", Proto.hex(r)));
        if (!ack) return;
        if (start) {
            int sec = c.raw.optInt(video ? "glass_video_sec" : "glass_audio_sec", video ? 180 : 1800);
            sp.edit().putLong("recUntil", t1 + sec * 1000L).putString("recKind", video ? "video" : "audio").apply();
        } else {
            sp.edit().putLong("recUntil", 0).putInt("pending", sp.getInt("pending", 0) + 1).apply();
        }
    }

    /**
     * 眼镜的提示音：音量（0x51，三组：音乐/电话/系统，每组 最小 最大 当前，加一个当前模式）和语音播报开关（0x52）。
     * 载荷布局来自厂家 SDK 反编译：设置 = 02 01 [音乐 min max cur] 02 [电话 min max cur] 03 [系统 min max cur] [模式]；读取 = 01。
     * get_volume 读出并记时间轴 glasses/volume；set_volume:音乐,电话,系统 设「当前」（-1 = 不改）；speak:on|off 开关语音播报。
     */
    private void glassSound(String cmd, long now) {
        try {
            if (!link.isReady()) connect(Cfg.load(this));
            if (!link.isReady()) { Timeline.add(this, "glasses", "cmd_fail", new JSONObject().put("cmd", cmd).put("err", "no_link")); return; }
            if (cmd.startsWith("speak:")) {
                boolean on = cmd.endsWith("on");
                byte[] r = link.ask(Proto.ACT_SPEAK, new byte[]{2, (byte) (on ? 2 : 1)}, 4000, p -> true);
                Store.log(this, "语音播报 " + (on ? "开" : "关") + " 回包=" + Proto.hex(r));
                Timeline.add(this, "glasses", "speak_sound", new JSONObject().put("on", on).put("reply", Proto.hex(r)));
                return;
            }
            byte[] r = link.ask(Proto.ACT_VOLUME, new byte[]{1}, 4000, p -> p.length >= 14);
            if (r == null || r.length < 14) {
                Store.log(this, "读音量没有回包 " + Proto.hex(r));
                Timeline.add(this, "glasses", "volume", new JSONObject().put("err", "no_reply"));
                return;
            }
            int[] v = new int[14];
            for (int i = 0; i < 14; i++) v[i] = r[i] & 0xFF;
            if (cmd.startsWith("set_volume:")) {
                String[] w = cmd.substring("set_volume:".length()).split(",");
                int[] want = {Integer.parseInt(w[0].trim()), Integer.parseInt(w[1].trim()), Integer.parseInt(w[2].trim())};
                int[] idx = {4, 8, 12};
                JSONObject before = new JSONObject().put("music", v[4]).put("call", v[8]).put("system", v[12]);
                byte[] pl = {2, 1, (byte) v[2], (byte) v[3], (byte) (want[0] >= 0 ? want[0] : v[4]), 2, (byte) v[6], (byte) v[7], (byte) (want[1] >= 0 ? want[1] : v[8]),
                        3, (byte) v[10], (byte) v[11], (byte) (want[2] >= 0 ? want[2] : v[12]), (byte) v[13]};
                byte[] ack = link.ask(Proto.ACT_VOLUME, pl, 4000, p -> true);
                Store.log(this, "设音量 " + cmd + " 之前=" + before + " 回包=" + Proto.hex(ack));
                r = link.ask(Proto.ACT_VOLUME, new byte[]{1}, 4000, p -> p.length >= 14);
                if (r == null || r.length < 14) { Timeline.add(this, "glasses", "volume", new JSONObject().put("set", cmd).put("before", before).put("err", "no_readback")); return; }
                for (int i = 0; i < 14; i++) v[i] = r[i] & 0xFF;
                Timeline.add(this, "glasses", "volume", new JSONObject().put("set", cmd).put("before", before).put("after", new JSONObject()
                        .put("music", v[4]).put("call", v[8]).put("system", v[12])).put("raw", Proto.hex(r)));
                return;
            }
            JSONObject o = new JSONObject()
                    .put("music", new JSONObject().put("min", v[2]).put("max", v[3]).put("cur", v[4]))
                    .put("call", new JSONObject().put("min", v[6]).put("max", v[7]).put("cur", v[8]))
                    .put("system", new JSONObject().put("min", v[10]).put("max", v[11]).put("cur", v[12]))
                    .put("type", v[13]).put("raw", Proto.hex(r));
            Store.log(this, "眼镜音量 " + o);
            Timeline.add(this, "glasses", "volume", o);
        } catch (Throwable t) {
            Store.log(this, "glassSound 异常 " + t);
        }
    }

    // ---------- 本人手动拍的照片（2026-10-16 本人：很重要，要单独理解）----------
    // 眼镜每多一个媒体文件就上报 `73 01 NN`（NN = 还没同步的数量）。我们自己拍的会在拍照成功回包后约 1.5 秒报一次 +1；
    // 其余的增量就是本人按快门拍的。眼镜没连着时拍的，等连上后第一次上报也会多出来，同样算。

    private final java.util.ArrayList<Long> ackTimes = new java.util.ArrayList<>();
    private int lastCnt = -1;

    private void onGlassReport(int act, byte[] p) {
        if (act != Proto.ACT_REPORT || p == null || p.length < 2 || p[0] != 1) return;
        final int n = p[1] & 0xFF;
        final long rt = System.currentTimeMillis();
        h.post(new Runnable() { @Override public void run() { countReport(n, rt); } });   // 回调线程里只转手
    }

    private void countReport(int n, long rt) {
        try {
            int prev = lastCnt;
            lastCnt = n;
            sp.edit().putInt("cnt", n).apply();
            if (prev < 0 || n <= prev) return;
            int delta = n - prev, mine = 0;
            synchronized (ackTimes) {
                while (!ackTimes.isEmpty() && rt - ackTimes.get(0) > 15_000) ackTimes.remove(0);
                while (mine < delta && !ackTimes.isEmpty()) { ackTimes.remove(0); mine++; }
            }
            int manual = delta - mine;
            if (manual <= 0) return;
            String dk = Store.day(rt);
            sp.edit().putInt("manual_" + dk, sp.getInt("manual_" + dk, 0) + manual)
                    .putInt("manualPending", sp.getInt("manualPending", 0) + manual).putLong("manualAt", rt)
                    .putInt("pending", sp.getInt("pending", 0) + manual).apply();
            JSONObject e = new JSONObject().put("ev", "manual_shot").put("count", n).put("delta", delta).put("manual", manual);
            Store.append(this, "events", rt, e);
            Timeline.add(this, "glasses", "manual_shot", e);
            Store.log(this, "本人手动拍照 +" + manual + "（眼镜未同步数 " + prev + "→" + n + "）");
        } catch (Throwable t) { Store.log(this, "countReport 异常 " + t); }
    }

    private void connect(Cfg c) {
        if (c.mac == null || c.mac.trim().isEmpty()) return;   // 没配眼镜：不扫描、不连接
        long t0 = System.currentTimeMillis();
        boolean ok = link.connect(c.mac, 20_000);
        String dk0 = Store.day(t0);
        sp.edit().putLong("conms_" + dk0, sp.getLong("conms_" + dk0, 0) + (System.currentTimeMillis() - t0)).apply();
        try {
            JSONObject e = new JSONObject().put("ev", ok ? "connect" : "connect_fail").put("ms", System.currentTimeMillis() - t0);
            Store.append(this, "events", t0, e);
        } catch (Exception ignored) { }
        if (ok) {
            connectFails = 0;
            nextFindAt = 0;
            noAck = 0;
            syncTime(System.currentTimeMillis());
            readBattery();
            readFirmware();
        } else nextFindAt = System.currentTimeMillis() + findBackoffMs(++connectFails);
    }

    private void syncTime(long now) {
        byte[] r = link.ask(Proto.ACT_SYNC_TIME, Proto.timePayload(Calendar.getInstance()), 3000, null);
        lastSync = now;
        Store.log(this, "校时 回包=" + Proto.hex(r));
        try { Store.append(this, "events", now, new JSONObject().put("ev", "sync_time").put("ok", r != null)); } catch (Exception ignored) { }
    }

    /** App 版本号（取自 AndroidManifest 的 versionName，只在一处维护）。 */
    private String appVersion() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Throwable t) { return "?"; }
    }

    private static String minText(int sec) {
        if (sec < 120) return sec + " 秒";
        return (sec % 60 == 0 ? String.valueOf(sec / 60) : String.format("%.1f", sec / 60.0)) + " 分钟";
    }

    private boolean shotDue(Cfg c, int iv, long now) {
        if (iv <= 0) return false;
        if (now < sp.getLong("recUntil", 0)) return false;   // 眼镜正在录像或录音，拍照会撞车
        long last = Math.max(sp.getLong("lastShot", 0), sp.getLong("lastShotTry", 0));
        return now - last >= iv * 1000L - 2000;
    }

    private boolean transferDue(Cfg c, long now) {
        if (PcRemoteActivity.isActive) return false;   // 远程电脑进行中：眼镜热点传图一律让路
        int pending = sp.getInt("pending", 0);
        if (pending <= 0) return false;
        long backoff = xferFails == 0 ? 0 : Math.min(1_800_000L, 300_000L << Math.min(xferFails - 1, 3));
        if (now - lastXferTry < backoff) return false;
        long last = sp.getLong("lastTransfer", 0);
        if (battery >= 0 && battery < 20 && charging == 0) return false;   // 眼镜低于 20% 暂停传输
        // 本人正在用手机（亮屏）时尽量不抢 Wi-Fi：推迟，最多再推迟 transferDeferSec
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm.isInteractive() && now - last < (c.transferSec + c.transferDeferSec) * 1000L && pending < c.transferMin * 3) return false;
        boolean manualDue = sp.getInt("manualPending", 0) > 0 && now - sp.getLong("manualAt", 0) >= 10 * 60_000L;   // 本人手动拍的，攒 10 分钟就传
        return pending >= c.transferMin || now - last >= c.transferSec * 1000L || manualDue;
    }

    /** 停拍前的补传：有没传的、距上次传输超过 10 分钟、没在退避、眼镜电量够。 */
    private boolean flushDue(long now) {
        if (PcRemoteActivity.isActive) return false;   // 远程电脑进行中：收工前补传也让路
        if (sp.getInt("pending", 0) <= 0) return false;
        long backoff = xferFails == 0 ? 0 : Math.min(1_800_000L, 300_000L << Math.min(xferFails - 1, 3));
        if (now - lastXferTry < backoff) return false;
        if (battery >= 0 && battery < 20 && charging == 0) return false;
        return now - sp.getLong("lastTransfer", 0) >= 10 * 60_000L;
    }

    private long computeNext(Cfg c, ShotPolicy.Decision d, long now) {
        int iv = d.sec;
        long next = now + 300_000;
        // 户外/定位不明时走路、说话都会改变间隔，3 分钟看一次就够及时；标记点里最多 5 分钟
        if (d.kind.equals("out") || d.kind.equals("unknown") || d.kind.equals("car")) next = now + 180_000;
        if (iv > 0) {
            long last = Math.max(sp.getLong("lastShot", 0), sp.getLong("lastShotTry", 0));
            next = Math.min(next, last + iv * 1000L);
        }
        if (sp.getInt("pending", 0) > 0) {
            long backoff = xferFails == 0 ? 0 : Math.min(1_800_000L, 300_000L << Math.min(xferFails - 1, 3));
            next = Math.min(next, Math.max(sp.getLong("lastTransfer", 0) + c.transferSec * 1000L, lastXferTry + backoff));
        }
        long ru = sp.getLong("recUntil", 0);
        if (ru > now) next = Math.min(next, ru + 20_000);
        return Math.max(next, now + 10_000);
    }

    private void shoot(Cfg c, ShotPolicy.Decision d, boolean moving, long now, boolean forced, String evt) {
        try {
            byte[] b = link.ask(Proto.ACT_BATTERY, new byte[]{0, 0}, 3000, p -> p.length >= 2);
            if (b != null) onBattery(b[0] & 0xFF, b[1] & 0xFF, System.currentTimeMillis());
            JSONObject o = new JSONObject().put("moving", moving).put("forced", forced).put("battery", battery)
                    .put("place", d.place).put("sec", d.sec).put("why", d.why);
            if (evt != null) { o.put("evt", evt); Store.log(this, "事件加拍：" + evt + "（" + d.why + "）"); }
            sp.edit().putLong("lastShotTry", now).apply();
            if (battery >= 0 && battery < c.batteryFloor && charging == 0) {
                Store.append(this, "shots", now, o.put("ack", false).put("skip", "glasses_low"));
                return;
            }
            long t1 = System.currentTimeMillis();
            byte[] r = link.ask(Proto.ACT_CONTROL, new byte[]{2, 1, 1}, 6000, p -> p.length >= 3 && p[0] == 2 && p[1] == 1 && p[2] == 1);
            // 成功回包尾部是 ff ff；眼镜还在传输模式或忙时回 00 04 / 00 01，照片没拍成，不能算
            boolean busy = r != null && r.length >= 5 && !((r[3] & 0xFF) == 0xFF && (r[4] & 0xFF) == 0xFF);
            boolean ack = r != null && !busy;
            o.put("ack", ack).put("reply", Proto.hex(r)).put("req_ms", t1).put("ack_ms", System.currentTimeMillis());
            if (busy) o.put("skip", "glasses_busy");
            Store.append(this, "shots", t1, o);
            if (ack) {
                noAck = 0;
                Pw.inc("shots");
                synchronized (ackTimes) { ackTimes.add(System.currentTimeMillis()); }
                sp.edit().putLong("lastShot", t1).putInt("pending", sp.getInt("pending", 0) + 1)
                        .putInt("shots_" + Store.day(t1), sp.getInt("shots_" + Store.day(t1), 0) + 1).apply();
            } else if (busy) {
                noAck = 0;
                long iv = d.sec * 1000L;
                sp.edit().putLong("lastShotTry", now - Math.max(0, iv - 35_000)).apply();   // 眼镜还在退出传输模式，约 35 秒后重试
            } else if (++noAck >= 3) {
                Store.log(this, "连续 3 次拍照无回包，断开重连");
                link.close();
                noAck = 0;
            }
        } catch (Exception e) { Store.log(this, "shoot 异常 " + e); }
    }

    private void transfer(Cfg c, long now) {
        if (PcRemoteActivity.isActive) {
            Store.log(this, "远程电脑进行中，眼镜热点传图让路");
            return;
        }
        lastXferTry = now;
        final int pendBefore = sp.getInt("pending", 0), manualBefore = sp.getInt("manualPending", 0);
        Store.log(this, "开始传输，待传约 " + pendBefore + (manualBefore > 0 ? "（其中本人手动拍 " + manualBefore + "）" : ""));
        String before = currentSsid();
        Transfer.Result r = Transfer.run(this, link, c.wifiTimeoutSec);
        String dkx = Store.day(now);
        sp.edit().putLong("xfms_" + dkx, sp.getLong("xfms_" + dkx, 0) + r.ms).apply();
        Pw.addMs("xfer_ms", r.ms);
        Pw.addMs("xfer_bytes", r.bytes);
        long backMs = -1;
        boolean backSame = false;
        if (before != null) {
            long tEnd = System.currentTimeMillis();
            StringBuilder tr = new StringBuilder();
            String prevS = "?";
            for (int i = 0; i < 150; i++) {   // 每 300ms 看一次，最多 45 秒，记下 SSID 变化过程
                String cur = currentSsid();
                String key = cur == null ? "null" : cur;
                if (!key.equals(prevS)) { tr.append(System.currentTimeMillis() - tEnd).append("ms:").append(key).append(' '); prevS = key; }
                // 回到任何一个正常 Wi-Fi 就算切回（附近有多个已保存网络时，系统可能选另一个，不一定是原来那个）
                if (cur != null && !cur.startsWith("AIMB-")) { backMs = System.currentTimeMillis() - tEnd; backSame = before.equals(cur); break; }
                try { Thread.sleep(300); } catch (InterruptedException ignored) { }
            }
            Store.log(this, "Wi-Fi 切回 " + before + " 用时 " + backMs + "ms 同一个=" + backSame + " 过程 " + tr);
        }
        Store.log(this, "传输结束 ok=" + r.ok + " files=" + r.files + " bytes=" + r.bytes + " listed=" + r.listed + " err=" + r.err + " ms=" + r.ms);
        try {
            Store.append(this, "events", now, new JSONObject().put("ev", "transfer").put("ok", r.ok).put("files", r.files)
                    .put("bytes", r.bytes).put("listed", r.listed).put("err", r.err).put("ms", r.ms).put("ip", r.ip)
                    .put("pending_before", pendBefore).put("manual_before", manualBefore)
                    .put("wifi_before", before == null ? JSONObject.NULL : before).put("wifi_back_ms", backMs).put("wifi_back_same", backSame));
        } catch (Exception ignored) { }
        if (r.ok) {
            xferFails = 0;
            // 还在传输模式时查到的未同步数是旧的（眼镜约 30 秒后退出传输模式才清零），不用；传完就当清空，之后每拍一张再加一
            sp.edit().putLong("lastTransfer", System.currentTimeMillis()).putInt("pending", 0).putInt("manualPending", 0).apply();
        } else if ("no_media_config".equals(r.err)) {
            // 眼镜没有待传的新文件（计数是旧的）：不算失败，别反复开热点
            xferFails = 0;
            sp.edit().putLong("lastTransfer", System.currentTimeMillis()).putInt("pending", 0).putInt("manualPending", 0).apply();
        } else {
            xferFails++;
            if (!link.isReady()) connectFails++;
        }
    }

    private static int u16(byte[] b, int i) { return (b[i] & 0xFF) | ((b[i + 1] & 0xFF) << 8); }

    private void schedule(long at) {
        sp.edit().putLong("schedAt", at).apply();
        PendingIntent pi = PendingIntent.getBroadcast(this, 1, new Intent(this, Tick.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        try {
            if (android.os.Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        } catch (Exception e) { Store.log(this, "定闹钟失败 " + e); }
    }
}
