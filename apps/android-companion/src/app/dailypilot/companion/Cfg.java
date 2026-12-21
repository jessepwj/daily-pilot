package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.util.ArrayList;
import java.util.List;

/** 规则配置：files/config.json，Mac 用 adb push 改，每次循环重读。缺的字段用默认值。 */
final class Cfg {
    boolean enabled = false;
    boolean glassesLowPriority = false;
    String mac = "";                  // 眼镜蓝牙地址；空 = 没配眼镜，整套眼镜拍照不启用（只做录音、定位、通知这些手机侧记录）
    int windowStartMin = 7 * 60;      // 07:00 起拍（和全天录音一起开，本人 2026-10-16 定）
    int windowEndMin = 22 * 60;       // 22:00 止
    // ---- 拍照间隔（2026-10-16 起按地点、走动、周围说话、眼镜电量综合决定，见 ShotPolicy；秒数都是基础值，最后乘 ivlScale、不低于 ivlMinSec）----
    double ivlScale = 1.0;            // 整体快慢：1 标准，大于 1 更省电，小于 1 更密；0 = 不自动拍
    int ivlFixedSec = 0;              // 大于 0 = 调试：不管在哪、动不动，一律这个间隔
    int ivlWorkSec = 900;             // 在公司没怎么动：15 分钟
    int ivlWorkMoveSec = 600;         // 在公司走动：10 分钟
    int ivlKnownSec = 600;            // 在其他标记点（医院等）：10 分钟
    int ivlOutSec = 300;              // 不在任何标记点（户外）没怎么动：5 分钟（本人定的上限）
    int ivlOutMoveSec = 120;          // 户外走路：2 分钟
    int ivlOutTalkSec = 120;          // 户外周围有人持续说话：2 分钟
    int ivlOutBothSec = 100;          // 户外边走边聊：100 秒
    int ivlTransitSec = 180;          // 户外在车上（定位速度 ≥ 4 米/秒）：3 分钟
    int ivlUnknownSec = 420;          // 定位太旧又没连标记点 Wi-Fi：7 分钟
    int ivlUnknownMoveSec = 180;      // 同上但在走：3 分钟
    int ivlMinSec = 90;               // 任何情况都不比这更密（本人定：不小于 1.5 分钟）
    int battSlowPct = 60;             // 眼镜电量低于此：间隔 ×1.3
    int battSlow2Pct = 40;            // 眼镜电量低于此：间隔 ×1.8
    java.util.List<String> carNames = new ArrayList<>();   // 蓝牙名含这些字就是自己的车，连着 = 在车上；空 = 不判断
    boolean evtOn = true;             // 事件加拍：到/离标记点、户外走完停下来
    int evtCooldownSec = 600;         // 事件加拍之间至少隔这么久（本人怕太频繁，口述操作电脑很多）
    java.util.List<ShotPolicy.Place> places = new ArrayList<>();   // 标记点（公司、医院等；家另有一套）
    int transferSec = 7200;           // 每 2 小时传一次（本人：热点只能临时占用手机 Wi-Fi，几个小时一次可以）
    int transferMin = 120;            // 攒够 120 张也传（2 分钟一张时基本由时间触发）
    int batteryFloor = 25;            // 眼镜电量低于此不拍（说明书：低于 20% 眼镜暂停传输）
    boolean atHomeStop = true;
    List<String> homeSsids = new ArrayList<>();
    double homeLat = 0, homeLon = 0;   // 家的位置；0,0 = 没设（不按位置判断在不在家，只看 home_ssids；两个都没设就当作永远不在家）
    int homeRadius = 300;
    int homeLocFreshSec = 1200;       // 定位不超过这么久算新鲜（20 分钟）
    long pauseUntilMs = 0;
    boolean forceMoving = false;      // 调试：当作一直在动
    boolean transferNow = false;      // Mac 写 true 立即传一次，程序读后改回 false
    boolean shootNow = false;         // 同上，立即拍一张
    int wifiTimeoutSec = 40;          // 等眼镜热点连上的最长时间（第一次要人点确认，临时调大）
    int transferDeferSec = 1800;      // 亮屏（本人在用手机）时，传输最多再推迟这么久
    JSONObject raw = new JSONObject(); // 整份 config.json，模块读自己的开关和参数

    /** 设了家的位置没有（经纬度不是 0,0）。 */
    boolean homeLocSet() { return !Double.isNaN(homeLat) && !Double.isNaN(homeLon) && (homeLat != 0 || homeLon != 0); }

    /** 眼镜拍照是否启用：总开关开着，并且配了眼镜的蓝牙地址。 */
    boolean glassOn() { return enabled && mac != null && !mac.trim().isEmpty(); }

    /** 模块开关：config.json 里 mod_<name>，缺省 def。 */
    boolean modOn(String name, boolean def) { return raw.optBoolean("mod_" + name, def); }

    /** 模块参数：config.json 里 mod_<name>_cfg（对象），没有就返回空对象。 */
    JSONObject modCfg(String name) {
        JSONObject o = raw.optJSONObject("mod_" + name + "_cfg");
        return o == null ? new JSONObject() : o;
    }

    static Cfg load(Context c) {
        Cfg g = new Cfg();
        File f = new File(Store.root(c), "config.json");
        if (!f.exists()) return g;
        try {
            byte[] b = readAllBytes(f);
            JSONObject o = new JSONObject(new String(b, "UTF-8"));
            g.raw = o;
            g.enabled = o.optBoolean("enabled", g.enabled);
            g.glassesLowPriority = o.optBoolean("glasses_low_priority", g.glassesLowPriority);
            g.mac = o.optString("mac", g.mac);
            g.windowStartMin = hm(o.optString("window_start", "07:00"));
            g.windowEndMin = hm(o.optString("window_end", "22:00"));
            g.ivlScale = o.optDouble("ivl_scale", g.ivlScale);
            g.ivlFixedSec = o.optInt("ivl_fixed_sec", g.ivlFixedSec);
            g.ivlWorkSec = o.optInt("ivl_work_sec", g.ivlWorkSec);
            g.ivlWorkMoveSec = o.optInt("ivl_work_move_sec", g.ivlWorkMoveSec);
            g.ivlKnownSec = o.optInt("ivl_known_sec", g.ivlKnownSec);
            g.ivlOutSec = o.optInt("ivl_out_sec", g.ivlOutSec);
            g.ivlOutMoveSec = o.optInt("ivl_out_move_sec", g.ivlOutMoveSec);
            g.ivlOutTalkSec = o.optInt("ivl_out_talk_sec", g.ivlOutTalkSec);
            g.ivlOutBothSec = o.optInt("ivl_out_both_sec", g.ivlOutBothSec);
            g.ivlTransitSec = o.optInt("ivl_transit_sec", g.ivlTransitSec);
            g.ivlUnknownSec = o.optInt("ivl_unknown_sec", g.ivlUnknownSec);
            g.ivlUnknownMoveSec = o.optInt("ivl_unknown_move_sec", g.ivlUnknownMoveSec);
            g.ivlMinSec = o.optInt("ivl_min_sec", g.ivlMinSec);
            g.battSlowPct = o.optInt("batt_slow_pct", g.battSlowPct);
            g.battSlow2Pct = o.optInt("batt_slow2_pct", g.battSlow2Pct);
            g.evtOn = o.optBoolean("evt_on", g.evtOn);
            g.evtCooldownSec = o.optInt("evt_cooldown_sec", g.evtCooldownSec);
            JSONArray ca = o.optJSONArray("car_bt_names");
            if (ca != null) { g.carNames.clear(); for (int i = 0; i < ca.length(); i++) g.carNames.add(ca.optString(i)); }
            JSONArray pa = o.optJSONArray("places");
            if (pa != null) for (int i = 0; i < pa.length(); i++) {
                JSONObject po = pa.optJSONObject(i);
                if (po == null) continue;
                ShotPolicy.Place pl = new ShotPolicy.Place();
                pl.name = po.optString("name", "标记点" + i);
                pl.kind = po.optString("kind", "known");
                pl.lat = po.optDouble("lat", Double.NaN);
                pl.lon = po.optDouble("lon", Double.NaN);
                pl.radius = po.optInt("radius", 300);
                JSONArray sa = po.optJSONArray("ssids");
                if (sa != null) for (int j = 0; j < sa.length(); j++) pl.ssids.add(sa.optString(j));
                if (!Double.isNaN(pl.lat) && !Double.isNaN(pl.lon)) g.places.add(pl);
            }
            g.transferSec = o.optInt("transfer_sec", g.transferSec);
            g.transferMin = o.optInt("transfer_min", g.transferMin);
            g.batteryFloor = o.optInt("battery_floor", g.batteryFloor);
            g.atHomeStop = o.optBoolean("at_home_stop", g.atHomeStop);
            JSONArray a = o.optJSONArray("home_ssids");
            if (a != null) for (int i = 0; i < a.length(); i++) g.homeSsids.add(a.getString(i));
            g.homeLat = o.optDouble("home_lat", g.homeLat);
            g.homeLon = o.optDouble("home_lon", g.homeLon);
            g.homeRadius = o.optInt("home_radius", g.homeRadius);
            g.homeLocFreshSec = o.optInt("home_loc_fresh_sec", g.homeLocFreshSec);
            g.pauseUntilMs = o.optLong("pause_until_ms", 0);
            g.forceMoving = o.optBoolean("force_moving", false);
            g.transferNow = o.optBoolean("transfer_now", false);
            g.shootNow = o.optBoolean("shoot_now", false);
            g.wifiTimeoutSec = o.optInt("wifi_timeout_sec", g.wifiTimeoutSec);
            g.transferDeferSec = o.optInt("transfer_defer_sec", g.transferDeferSec);
        } catch (Exception e) {
            Store.log(c, "config.json 解析失败，用默认值: " + e);
        }
        return g;
    }

    private static byte[] readAllBytes(File f) throws java.io.IOException {
        try (FileInputStream in = new FileInputStream(f);
             java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream()) {
            byte[] chunk = new byte[4096];
            int n;
            while ((n = in.read(chunk)) >= 0) bos.write(chunk, 0, n);
            return bos.toByteArray();
        }
    }

    /** 一次性开关（transfer_now、shoot_now）读后改回 false（加锁 + 原子替换）。 */
    static void clearOneShot(Context c, String key) {
        try {
            JSONObject patch = new JSONObject();
            patch.put(key, false);
            ConfigWatch.patchConfig(c, patch, "app", null);
        } catch (Exception ignored) { }
    }

    private static int hm(String s) {
        try {
            String[] p = s.split(":");
            return Integer.parseInt(p[0].trim()) * 60 + Integer.parseInt(p[1].trim());
        } catch (Exception e) { return 0; }
    }
}
