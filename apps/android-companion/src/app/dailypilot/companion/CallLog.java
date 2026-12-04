package app.dailypilot.companion;

import android.Manifest;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioManager;
import android.telephony.TelephonyCallback;
import android.telephony.TelephonyManager;

import org.json.JSONObject;

/**
 * 通话日志（E 模块之二）：蜂窝电话状态 + 微信等网络通话（靠系统音频模式）。
 * 全部事件写 Timeline（source=call）：
 * - phone {state:idle|ringing|offhook, dir?}；phone_call {start_ts,end_ts,dur_s,dir:in|out}；phone_missed {start_ts,end_ts,dur_s}
 * - audio_mode {mode,mode_i,prev}；voip_call {start_ts,end_ts,dur_s}（音频模式 IN_COMMUNICATION 的起止，不知道是哪个应用）
 * 隐私：不读号码、不读联系人（用不带号码的 CallStateListener），只记状态和起止时间。
 * 耗电：纯系统回调，没有轮询；tick 只做一次状态对账（getCallState/getMode，各一次 binder 调用）。
 * 参数 mod_calllog_cfg：{"voip_min_sec":3}（短于此的 IN_COMMUNICATION 不算网络通话，audio_mode 行仍会记）。
 * 进程被杀时通话起点存在 prefs，下次启动能接上（结束时刻按「现在」估，标 end_est）。
 */
final class CallLog implements Mod {
    private static final String PREFS = "gc_calllog";

    private Context app;
    private SharedPreferences sp;
    private TelephonyManager tm;
    private AudioManager am;
    private boolean started;

    private Object tcb;
    private boolean phoneFirst;
    private String phoneState = "未注册";
    private Object aml;

    // 状态（都在 synchronized(this) 里改）
    private int lastPhone = -1;
    private long ringStart, callStart;
    private String callDir = "";
    private boolean callStartEst;
    private int lastMode = -1;
    private long vStart;
    private boolean vStartEst;
    private volatile long lastCbMs = 0;
    private long voipMinMs = 3000;

    // 统计
    private int callsN, missedN, voipN;
    private long lastCallEnd, lastVoipEnd;

    @Override public String name() { return "calllog"; }

    @Override public boolean defaultOn() { return true; }

    @Override public void start(Context ctx, Cfg cfg) {
        synchronized (this) {
            app = ctx.getApplicationContext();
            sp = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            tm = (TelephonyManager) app.getSystemService(Context.TELEPHONY_SERVICE);
            am = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
            started = true;
            lastPhone = -1;
            lastMode = -1;
            ringStart = 0;
            callStart = sp.getLong("call_start", 0);
            callDir = sp.getString("call_dir", "");
            callStartEst = sp.getBoolean("call_est", false);
            vStart = sp.getLong("voip_start", 0);
            vStartEst = sp.getBoolean("voip_est", false);
        }
        Events.exec();
        voipMinMs = Math.max(0, cfg.modCfg("calllog").optLong("voip_min_sec", 3)) * 1000L;
        registerAudio();
        registerPhone();
    }

    @Override public void stop() {
        synchronized (this) {
            started = false;
            if (tcb != null && tm != null && android.os.Build.VERSION.SDK_INT >= 31) { try { tm.unregisterTelephonyCallback((TelephonyCallback) tcb); } catch (Throwable ignored) { } }
            tcb = null;
            if (aml != null && am != null && android.os.Build.VERSION.SDK_INT >= 31) { try { am.removeOnModeChangedListener((AudioManager.OnModeChangedListener) aml); } catch (Throwable ignored) { } }
            aml = null;
            phoneState = "已停止";
        }
    }

    @Override public long wantNext(long now) { return 0; }

    @Override public void tick(Context ctx, Cfg cfg, long now) {
        if (!started) return;
        voipMinMs = Math.max(0, cfg.modCfg("calllog").optLong("voip_min_sec", 3)) * 1000L;
        if (tcb == null) registerPhone();        // 权限后来才给的，补注册
        if (aml == null) registerAudio();
        // 对账：回调万一漏了，按系统当前真实状态补一条
        if (now - lastCbMs > 10_000) {
            try {
                if (tcb != null && tm != null) {
                    @SuppressWarnings("deprecation") int st = tm.getCallState();
                    synchronized (this) {
                        if (lastPhone >= 0 && st != lastPhone) onPhone(st, now, false, true);
                    }
                }
            } catch (Throwable ignored) { }
            try {
                if (aml != null && am != null) {
                    int m = am.getMode();
                    synchronized (this) {
                        if (lastMode >= 0 && m != lastMode) onMode(m, now, false, true);
                    }
                }
            } catch (Throwable ignored) { }
        }
    }

    @Override public JSONObject health() {
        JSONObject h = new JSONObject();
        synchronized (this) {
            try {
                if (app == null) return h;
                h.put("phone", phoneState);
                h.put("phone_perm", app.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED);
                h.put("phone_now", phoneName(lastPhone));
                h.put("audio_listener", aml != null);
                h.put("audio_mode_now", modeName(lastMode));
                h.put("calls", callsN);
                h.put("missed", missedN);
                h.put("voip_calls", voipN);
                h.put("last_call_end", lastCallEnd);
                h.put("last_voip_end", lastVoipEnd);
                h.put("in_call_since", callStart);
                h.put("in_voip_since", vStart);
            } catch (Exception ignored) { }
        }
        return h;
    }

    // ---------- 注册 ----------

    private void registerPhone() {
        synchronized (this) {
            if (android.os.Build.VERSION.SDK_INT < 31) {
                phoneState = "低版本降级轮询";
                return;
            }
            if (tcb != null || tm == null || app == null) return;
            if (app.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
                phoneState = "未授权 READ_PHONE_STATE";
                return;
            }
            try {
                PhoneCb cb = new PhoneCb();
                phoneFirst = true;
                tm.registerTelephonyCallback(Events.exec(), cb);
                tcb = cb;
                phoneState = "已注册";
            } catch (Throwable t) {
                phoneState = "注册失败: " + t;
                Store.log(app, "calllog 注册电话回调失败 " + t);
            }
        }
    }

    private void registerAudio() {
        synchronized (this) {
            if (android.os.Build.VERSION.SDK_INT < 31) return;
            if (aml != null || am == null || app == null) return;
            try {
                AudioManager.OnModeChangedListener l = new AudioManager.OnModeChangedListener() {
                    @Override public void onModeChanged(int mode) {
                        final long ts = System.currentTimeMillis();
                        try {
                            synchronized (CallLog.this) {
                                lastCbMs = ts;
                                onMode(mode, ts, false, false);
                            }
                        } catch (Throwable t) { Store.log(app, "calllog 音频模式回调异常 " + t); }
                    }
                };
                am.addOnModeChangedListener(Events.exec(), l);
                aml = l;
                // 基线：当前模式（回调不会主动给初始值）
                onMode(am.getMode(), System.currentTimeMillis(), true, false);
            } catch (Throwable t) {
                Store.log(app, "calllog 注册音频模式监听失败 " + t);
            }
        }
    }

    private final class PhoneCb extends TelephonyCallback implements TelephonyCallback.CallStateListener {
        @Override public void onCallStateChanged(int state) {
            final long ts = System.currentTimeMillis();
            try {
                synchronized (CallLog.this) {
                    boolean first = phoneFirst;
                    phoneFirst = false;
                    lastCbMs = ts;
                    onPhone(state, ts, first, false);
                }
            } catch (Throwable t) { Store.log(app, "calllog 电话回调异常 " + t); }
        }
    }

    // ---------- 状态机（调用方已持有 this 锁） ----------

    private static String phoneName(int s) {
        return s == TelephonyManager.CALL_STATE_IDLE ? "idle" : s == TelephonyManager.CALL_STATE_RINGING ? "ringing"
                : s == TelephonyManager.CALL_STATE_OFFHOOK ? "offhook" : s < 0 ? "unknown" : "other" + s;
    }

    private static String modeName(int m) {
        switch (m) {
            case AudioManager.MODE_NORMAL: return "normal";
            case AudioManager.MODE_RINGTONE: return "ringtone";
            case AudioManager.MODE_IN_CALL: return "in_call";
            case AudioManager.MODE_IN_COMMUNICATION: return "in_communication";
            case AudioManager.MODE_CALL_SCREENING: return "call_screening";
            case 5: return "call_redirect";
            case 6: return "communication_redirect";
            default: return m < 0 ? "unknown" : "mode" + m;
        }
    }

    private void onPhone(int st, long ts, boolean initial, boolean inferred) {
        if (st == lastPhone) return;
        lastPhone = st;
        if (initial && st == TelephonyManager.CALL_STATE_IDLE && callStart == 0) return;   // 启动时空闲且没有未结束的通话：不记
        JSONObject d = Events.jo("state", phoneName(st), "init", initial ? Boolean.TRUE : null, "inferred", inferred ? Boolean.TRUE : null);
        if (st == TelephonyManager.CALL_STATE_RINGING) {
            if (callStart == 0) ringStart = ts;
        } else if (st == TelephonyManager.CALL_STATE_OFFHOOK) {
            if (callStart == 0) {
                callStart = ts;
                callDir = ringStart > 0 ? "in" : "out";
                callStartEst = initial || inferred;
                sp.edit().putLong("call_start", callStart).putString("call_dir", callDir).putBoolean("call_est", callStartEst).apply();
            }
            try { d.put("dir", callDir); } catch (Exception ignored) { }
        }
        Timeline.addAt(app, ts, "call", "phone", d);
        if (st == TelephonyManager.CALL_STATE_IDLE) {
            if (callStart > 0) {
                Timeline.addAt(app, ts, "call", "phone_call", Events.jo("start_ts", callStart, "end_ts", ts, "dur_s", Math.max(0, (ts - callStart) / 1000),
                        "dir", callDir, "start_est", callStartEst ? Boolean.TRUE : null, "end_est", initial || inferred ? Boolean.TRUE : null));
                callsN++;
                lastCallEnd = ts;
            } else if (ringStart > 0) {
                Timeline.addAt(app, ts, "call", "phone_missed", Events.jo("start_ts", ringStart, "end_ts", ts, "dur_s", Math.max(0, (ts - ringStart) / 1000)));
                missedN++;
            }
            callStart = 0;
            ringStart = 0;
            callDir = "";
            sp.edit().remove("call_start").remove("call_dir").remove("call_est").apply();
        }
    }

    private void onMode(int mode, long ts, boolean initial, boolean inferred) {
        if (mode == lastMode) return;
        int prev = lastMode;
        lastMode = mode;
        boolean isV = mode == AudioManager.MODE_IN_COMMUNICATION;
        if (initial && mode == AudioManager.MODE_NORMAL && vStart == 0) return;        // 启动时普通模式且没有未结束的网络通话：不记
        if (initial && isV && vStart > 0) return;                                       // 接上进程被杀前开始的网络通话，不重复记
        Timeline.addAt(app, ts, "call", "audio_mode", Events.jo("mode", modeName(mode), "mode_i", mode, "prev", modeName(prev),
                "init", initial ? Boolean.TRUE : null, "inferred", inferred ? Boolean.TRUE : null));
        if (isV && vStart == 0) {
            vStart = ts;
            vStartEst = initial || inferred;
            sp.edit().putLong("voip_start", vStart).putBoolean("voip_est", vStartEst).apply();
        } else if (!isV && vStart > 0) {
            long dur = ts - vStart;
            if (dur >= voipMinMs) {
                Timeline.addAt(app, ts, "call", "voip_call", Events.jo("start_ts", vStart, "end_ts", ts, "dur_s", dur / 1000,
                        "start_est", vStartEst ? Boolean.TRUE : null, "end_est", initial || inferred ? Boolean.TRUE : null));
                voipN++;
                lastVoipEnd = ts;
            }
            vStart = 0;
            sp.edit().remove("voip_start").remove("voip_est").apply();
        }
    }
}
