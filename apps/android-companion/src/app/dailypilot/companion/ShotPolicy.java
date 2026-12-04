package app.dailypilot.companion;

import android.content.SharedPreferences;
import android.location.Location;

import java.util.ArrayList;
import java.util.List;

/**
 * 拍照间隔策略（本人 2026-10-16 定）：在哪、动不动、周围有没有人在说话、眼镜还剩多少电，综合出「现在多久拍一张」。
 *
 * 地点：标记点（公司、医院等，来自 config 的 places，由电脑 scripts/sync_places.py 从 profile.json 同步）→ 慢；
 *   户外（有新鲜定位且不在任何标记点内）→ 密；定位太旧又没连标记点 Wi-Fi → 不确定，取中间。家另有一套（在家停拍，见 CamService.blockReason）。
 * 动：走路（2 分钟里步数 ≥ 30，或定位速度 ≥ 1 米/秒）加密；在车上（速度 ≥ 4 米/秒）3 分钟。
 * 声：只在户外才看周围说话（过去 3 分钟有声占比 ≥ 35%）；标记点里本人口述操作电脑很多，不能触发。
 * 电：眼镜电量低就放慢（&lt;60% ×1.3，&lt;40% ×1.8）。
 * 事件加拍：到/离标记点、户外走了 3 分钟以上停下来；两次事件加拍之间至少隔 evtCooldownSec（默认 10 分钟），不会连着拍。
 * 所有间隔最后乘 ivlScale，不低于 ivlMinSec（90 秒）。
 */
final class ShotPolicy {
    static final class Place {
        String name, kind = "known";   // kind: work（公司，慢）/ known（其他标记点）
        double lat, lon;
        int radius = 300;
        List<String> ssids = new ArrayList<>();
    }

    static final class Decision {
        String place = "位置不明";
        String kind = "unknown";       // work / known / out / unknown / home
        boolean walking, transit, talking, inCar;
        int sec;                       // 现在的拍照间隔（秒），0 = 不自动拍
        double speech = -1;            // 过去 3 分钟有声占比，-1 = 没有数据
        int dist = -1;                 // 到命中标记点的距离（米）
        double factor = 1;             // 电量放慢系数
        String why = "";
    }

    private final SharedPreferences sp;
    private final long[] stepMin = new long[20];
    private final int[] stepCnt = new int[20];
    private volatile long lastStepMs;
    private long walkAccumMs, lastTickMs;

    ShotPolicy(SharedPreferences sp) { this.sp = sp; }

    /** 计步器每走一步回调一次（传感器线程）。 */
    synchronized void onStep(long now) {
        lastStepMs = now;
        long m = now / 60_000;
        int k = (int) (m % stepMin.length);
        if (stepMin[k] != m) { stepMin[k] = m; stepCnt[k] = 0; }
        stepCnt[k]++;
    }

    private synchronized int stepsIn(int sec, long now) {
        long end = now / 60_000, start = (now - sec * 1000L) / 60_000;
        int n = 0;
        for (long m = start; m <= end; m++) {
            int k = (int) (m % stepMin.length);
            if (stepMin[k] == m) n += stepCnt[k];
        }
        return n;
    }

    Decision decide(Cfg c, Location loc, String ssid, long now, boolean home, int battery, int charging, boolean inCar) {
        Decision d = new Decision();
        String prev = sp.getString("plc_name", "");
        boolean fresh = loc != null && now - loc.getTime() < c.homeLocFreshSec * 1000L;
        Place hit = null;
        // 连着标记点自己的 Wi-Fi 就是在那儿（办公室里网络定位常偏几百米，不能因此判成户外）
        if (ssid != null) for (Place p : c.places) if (p.ssids.contains(ssid)) { hit = p; break; }
        if (hit == null && fresh) {
            float best = Float.MAX_VALUE;
            for (Place p : c.places) {
                float[] dist = new float[1];
                Location.distanceBetween(loc.getLatitude(), loc.getLongitude(), p.lat, p.lon, dist);
                int r = p.name.equals(prev) ? (int) (p.radius * 1.3) : p.radius;   // 已在里面时出界要多走 30%，免得边界上来回跳
                if (dist[0] <= r && dist[0] < best) { best = dist[0]; hit = p; }
            }
            if (hit != null) d.dist = (int) best;
        }
        float speed = loc != null && loc.hasSpeed() && now - loc.getTime() < 180_000 ? loc.getSpeed() : -1;
        if (home) { d.kind = "home"; d.place = "家"; }
        else if (hit != null) { d.kind = "work".equals(hit.kind) ? "work" : "known"; d.place = hit.name; }
        else if (fresh && !(loc.hasAccuracy() && loc.getAccuracy() > 250)) { d.kind = "out"; d.place = "户外"; }
        else { d.kind = "unknown"; d.place = "位置不明"; }   // 定位旧了、或精度差到分不清在不在标记点里：不当成户外
        // 手机连着车的蓝牙 = 在车上（本人 2026-10-16 补充）；已落在标记点里（停车场、送人的医院门口）仍按标记点算
        d.inCar = inCar;
        if (inCar && (d.kind.equals("out") || d.kind.equals("unknown"))) { d.kind = "car"; d.place = "车上"; }

        d.transit = speed >= 4.0f || d.kind.equals("car");
        d.walking = !d.transit && (stepsIn(120, now) >= 30 || speed >= 1.0f);
        d.speech = Speech.ratio(180, now);
        d.talking = (d.kind.equals("out") || d.kind.equals("car")) && d.speech >= 0.35;

        int sec;
        switch (d.kind) {
            case "work": sec = d.walking ? c.ivlWorkMoveSec : c.ivlWorkSec; break;
            case "known": case "home": sec = c.ivlKnownSec; break;
            case "out":
                if (d.transit) sec = c.ivlTransitSec;
                else if (d.walking && d.talking) sec = c.ivlOutBothSec;
                else if (d.walking) sec = c.ivlOutMoveSec;
                else if (d.talking) sec = c.ivlOutTalkSec;
                else sec = c.ivlOutSec;
                break;
            case "car": sec = d.talking ? c.ivlOutTalkSec : c.ivlTransitSec; break;
            default: sec = d.walking || d.transit ? c.ivlUnknownMoveSec : c.ivlUnknownSec;
        }
        if (battery >= 0 && charging == 0) {
            if (battery < c.battSlow2Pct) d.factor = 1.8;
            else if (battery < c.battSlowPct) d.factor = 1.3;
        }
        if (c.ivlFixedSec > 0) {
            sec = c.ivlFixedSec;
        } else if (c.ivlScale <= 0) {
            sec = 0;
        } else {
            sec = (int) Math.round(sec * d.factor * c.ivlScale);
            sec = Math.max(sec, c.ivlMinSec);
        }
        d.sec = sec;
        StringBuilder w = new StringBuilder(d.place).append(" · ");
        w.append(d.transit ? "在车上" : d.walking && d.talking ? "边走边聊" : d.walking ? "走动" : d.talking ? "周围在说话" : "没怎么动");
        if (d.factor > 1) w.append(" · 眼镜电量低放慢");
        d.why = w.toString();
        return d;
    }

    /**
     * 事件加拍：返回原因（要立刻加拍一张）或 null。每次 work() 调用一次（拍照时段内、眼镜连着时）。
     * 到/离标记点：标记点名换了（户外也算一个「点」；定位不确定时不算换）。户外走路累计 ≥ 3 分钟后停下 ≥ 60 秒：认为到了某处。
     * 两次事件加拍至少隔 evtCooldownSec；换点事件被冷却挡住后保留 15 分钟，冷却过了再补。
     */
    String event(Cfg c, Decision d, long now, long lastShotMs, long lastStepGlobal) {
        long dt = lastTickMs == 0 ? 0 : Math.min(now - lastTickMs, 300_000L);
        lastTickMs = now;
        if (d.kind.equals("out") && d.walking) walkAccumMs += dt;
        else if (!d.walking && now - Math.max(lastStepMs, lastStepGlobal) > 10 * 60_000L) walkAccumMs = 0;

        String prevKey = sp.getString("plc_key", "");
        String key = d.kind.equals("unknown") ? prevKey : d.kind.equals("out") ? "户外" : d.place;   // 车上的 place 就叫「车上」，上车下车算换点
        boolean named = d.kind.equals("work") || d.kind.equals("known");
        SharedPreferences.Editor ed = sp.edit().putString("plc_key", key).putString("plc_name", named ? d.place : "");
        String pendWhy = sp.getString("evt_pend", "");
        long pendAt = sp.getLong("evt_pend_at", 0);
        if (!prevKey.isEmpty() && !prevKey.equals(key) && !d.kind.equals("home")) {
            pendWhy = "place:" + prevKey + "->" + key;
            pendAt = now;
            ed.putString("evt_pend", pendWhy).putLong("evt_pend_at", pendAt);
        }
        ed.apply();
        if (!c.evtOn || c.ivlScale <= 0 || c.ivlFixedSec > 0) return null;
        String why = null;
        boolean fromPend = false;
        if (!pendWhy.isEmpty() && now - pendAt < 15 * 60_000L) { why = pendWhy; fromPend = true; }
        else if (d.kind.equals("out") && walkAccumMs >= 180_000L && !d.walking && now - Math.max(lastStepMs, lastStepGlobal) >= 60_000L) why = "settle";
        if (why == null) return null;
        if (now - sp.getLong("evt_last", 0) < c.evtCooldownSec * 1000L) return null;
        if (now - lastShotMs < c.ivlMinSec * 1000L) return null;
        SharedPreferences.Editor e2 = sp.edit().putLong("evt_last", now);
        if (fromPend) e2.remove("evt_pend").remove("evt_pend_at");
        else walkAccumMs = 0;
        e2.apply();
        return why;
    }
}
