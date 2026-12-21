package app.dailypilot.companion;

import org.json.JSONArray;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 设置项默认值表（给设置页用）：键 → (分组, 中文名, 说明, 缺省值, 类型)。
 * 顶层键直接写键名；模块参数写成「mod_xxx_cfg.子键」（点号分隔，设置页会把改动合并回 mod_xxx_cfg 这个对象）。
 * 缺省值必须和各模块代码里的缺省保持一致（来源：Cfg.java、CamService.java、Care/Events/Loc/CallLog/Notif/Cleanup 的读配置处，
 * Alerts 来自 MODULES2.md）；代码里有下限/上限的（比如 Care 的 heartbeat_sec 至少 60）写在说明里。
 * 类型：b 开关  i 整数  d 小数  s 字符串  j JSON（数组或对象）。
 */
final class Defaults {
    static final class Item {
        String key, group, label, desc;
        Object def;
        char type;   // b 开关  i 整数  d 小数  s 字符串  j JSON
        String[] options, optionLabels;   // 非空 = 选择项（type 仍是 's'）：设置页点一下弹单选列表，options 是真正写进 config 的值
        String regex;                     // 非空 = 字符串必须整串匹配它，设置页保存前校验（比如 HH:MM）
    }

    // 分组名（设置页按这个顺序显示）
    static final String G_GLASS = "眼镜拍照";
    static final String G_HOME = "在家";
    static final String G_XFER = "传输";
    static final String G_OLD = "眼镜原有功能";
    static final String G_DEBUG = "暂停与调试";
    static final String G_CARE = "看护 care";
    static final String G_EVENTS = "事件 events";
    static final String G_CALL = "通话 calllog";
    static final String G_LOC = "定位 loc";
    static final String G_REC = "全天录音";
    static final String G_NOTIF = "通知 notif";
    static final String G_CLEAN = "清理 cleanup";
    static final String G_ALERTS = "提醒 alerts";
    static final String G_POWER = "耗电记录 power";
    static final String G_WEB = "时间线";
    static final String G_OTHER = "其他";

    private static final String[] GROUPS = {G_GLASS, G_HOME, G_XFER, G_OLD, G_DEBUG, G_CARE, G_EVENTS, G_CALL, G_LOC, G_REC, G_NOTIF, G_CLEAN, G_ALERTS, G_POWER, G_WEB};

    /** HH:MM 或留空（留空 = 没设）。 */
    private static final String HHMM_OR_EMPTY = "|([01]?\\d|2[0-3]):[0-5]\\d";

    private static final List<Item> ALL = new ArrayList<>();
    private static final Map<String, Item> INDEX = new HashMap<>();

    static List<Item> all() { return Collections.unmodifiableList(ALL); }

    static Item find(String key) { return key == null ? null : INDEX.get(key); }

    /** 分组顺序（不含「其他」，它由设置页给没归类的键用）。 */
    static List<String> groups() { return Arrays.asList(GROUPS); }

    /** 某个分组下的全部项（保持登记顺序）。 */
    static List<Item> inGroup(String group) {
        List<Item> r = new ArrayList<>();
        for (Item it : ALL) if (it.group.equals(group)) r.add(it);
        return r;
    }

    private static void add(String group, String key, char type, Object def, String label, String desc) {
        addItem(group, key, type, def, label, desc);
    }

    private static Item addItem(String group, String key, char type, Object def, String label, String desc) {
        Item it = new Item();
        it.group = group;
        it.key = key;
        it.type = type;
        it.def = def;
        it.label = label;
        it.desc = desc;
        ALL.add(it);
        INDEX.put(key, it);
        return it;
    }

    /** 选择项：values 是写进 config 的值，labels 是界面上显示的中文。 */
    private static void addChoice(String group, String key, String def, String label, String desc, String[] values, String[] labels) {
        Item it = addItem(group, key, 's', def, label, desc);
        it.options = values;
        it.optionLabels = labels;
    }

    /** 带格式校验的字符串项（regex 要整串匹配）。 */
    private static void addPattern(String group, String key, String def, String label, String desc, String regex) {
        addItem(group, key, 's', def, label, desc).regex = regex;
    }

    private static JSONArray arr(Object... v) { return new JSONArray(Arrays.asList(v)); }

    static {
        // ---------- 眼镜拍照（Cfg.java）----------
        add(G_GLASS, "enabled", 'b', false, "眼镜拍照", "总开关。关了就不再给眼镜发拍照指令。");
        add(G_GLASS, "glasses_low_priority", 'b', false, "眼镜按低权重处理（偶尔才用）", "照常能自动连眼镜拍照；但没连上不算异常、不发断连提醒、常驻通知以录音为主，状态页眼镜卡片移到下方。");
        add(G_GLASS, "mac", 's', "", "眼镜蓝牙地址", "眼镜的蓝牙地址，形如 AA:BB:CC:DD:EE:FF。留空 = 不使用眼镜，眼镜拍照整体不启用（录音、定位、通知等手机侧记录照常）；换眼镜才改。");
        add(G_GLASS, "window_start", 's', "07:00", "每天几点开始拍", "格式 HH:MM。这之前不拍。");
        add(G_GLASS, "window_end", 's', "22:00", "每天几点停止拍", "格式 HH:MM。这之后不拍。");
        // 拍照间隔（ShotPolicy.java，2026-10-16 起）：不再是「走动/静止」两个数，而是按 地点 × 动不动 × 周围是否在说话 × 眼镜电量 综合
        add(G_GLASS, "ivl_scale", 'd', 1.0, "整体快慢倍数", "下面所有基础间隔最后乘这个数：1 标准，1.6 省电，0.75 更密；0 = 不自动拍照（调试用）。");
        add(G_GLASS, "ivl_fixed_sec", 'i', 0, "调试：固定间隔（秒）", "大于 0 就不管在哪、动不动，一律按这个间隔拍（也不再事件加拍）；0 = 用下面的智能间隔。");
        add(G_GLASS, "ivl_work_sec", 'i', 900, "在公司没怎么动（秒）", "公司（places 里 kind=work 的标记点）里没怎么动时，10 到 20 分钟一张。");
        add(G_GLASS, "ivl_work_move_sec", 'i', 600, "在公司走动（秒）", "公司里走动时。");
        add(G_GLASS, "ivl_known_sec", 'i', 600, "在其他标记点（秒）", "医院等 places 里的非公司标记点。");
        add(G_GLASS, "ivl_out_sec", 'i', 300, "户外没怎么动（秒）", "不在任何标记点：最多 5 分钟一张。");
        add(G_GLASS, "ivl_out_move_sec", 'i', 120, "户外走路（秒）", "走路时画面变化多，密一点。");
        add(G_GLASS, "ivl_out_talk_sec", 'i', 120, "户外周围有人持续说话（秒）", "过去 3 分钟里有声占比 ≥ 35%。手机自己在外放声音时不算。只在户外生效，标记点里（口述操作电脑）不触发。");
        add(G_GLASS, "ivl_out_both_sec", 'i', 100, "户外边走边聊（秒）", "走路加说话同时成立。");
        add(G_GLASS, "ivl_transit_sec", 'i', 180, "户外在车上（秒）", "定位速度 ≥ 4 米/秒。");
        add(G_GLASS, "ivl_unknown_sec", 'i', 420, "位置不确定没怎么动（秒）", "定位太旧或精度差，又没连标记点 Wi-Fi：不确定在不在标记点里。");
        add(G_GLASS, "ivl_unknown_move_sec", 'i', 180, "位置不确定在走（秒）", "同上但在走。");
        add(G_GLASS, "ivl_min_sec", 'i', 90, "任何情况的最短间隔（秒）", "不小于 1.5 分钟。");
        add(G_GLASS, "batt_slow_pct", 'i', 60, "眼镜电量低于几 % 放慢到 1.3 倍", "不在充电时。");
        add(G_GLASS, "batt_slow2_pct", 'i', 40, "眼镜电量低于几 % 放慢到 1.8 倍", "不在充电时。再低到 battery_floor 就停拍。");
        add(G_GLASS, "car_bt_names", 'j', arr(), "车的蓝牙名称", "JSON 数组，蓝牙设备名里含其中任一个字就当作自己的车（比如车机的蓝牙名）。手机连着它 = 在车上，户外/位置不明时按在车上的间隔拍。留空 = 不判断在车上。");
        add(G_GLASS, "evt_on", 'b', true, "事件加拍", "到/离标记点、户外走了 3 分钟以上停下来时，马上多拍一张。");
        add(G_GLASS, "evt_cooldown_sec", 'i', 600, "事件加拍最短间隔（秒）", "两次事件加拍之间至少隔这么久，免得太频繁。");
        add(G_GLASS, "places", 'j', arr(), "标记点", "JSON 数组：{name, kind(work 公司 / known 其他), lat, lon, radius, ssids}。可由电脑端按用户的常去地点写入，一般不手改。家另有一套（见「在家」）。缺省为空 = 没有标记点。");
        add(G_GLASS, "battery_floor", 'i', 25, "眼镜电量低于几 % 不拍", "单位 %。眼镜低于 20% 会自己暂停传输。");

        // ---------- 在家 ----------
        add(G_HOME, "at_home_stop", 'b', true, "在家时停拍", "开着：连上家里 Wi-Fi 或定位在家附近就不拍。没设家的位置和 Wi-Fi 时不起作用。");
        add(G_HOME, "home_ssids", 'j', arr(), "家里的 Wi-Fi 名称", "JSON 数组，例如 [\"我家Wi-Fi\"]。连上其中任意一个就算在家。缺省为空。");
        add(G_HOME, "home_lat", 'd', 0.0, "家的纬度", "用来判断在不在家。0 和 0 = 没设（不按位置判断）。手机「设置」简要页有「把现在位置设为家」按钮，也可以由电脑端写入。");
        add(G_HOME, "home_lon", 'd', 0.0, "家的经度", "用来判断在不在家。0 和 0 = 没设。");
        add(G_HOME, "home_radius", 'i', 300, "家的半径（米）", "离家多远以内算在家。");
        add(G_HOME, "home_loc_fresh_sec", 'i', 1200, "定位多新鲜才算数（秒）", "定位点超过这么久就不用来判断在家。");

        // ---------- 传输 ----------
        add(G_XFER, "transfer_sec", 'i', 7200, "最多隔几秒传一次照片", "单位秒。7200 就是每 2 小时。");
        add(G_XFER, "transfer_min", 'i', 120, "攒够几张就传", "照片攒到这个数就提前传。");
        add(G_XFER, "wifi_timeout_sec", 'i', 40, "等眼镜热点连上的最长秒数", "第一次连要人点确认时可以临时调大。");
        add(G_XFER, "glass_ap_ip", 's', "", "眼镜热点的地址（一般不用填）", "眼镜开热点后，手机自动取它的地址（DHCP 服务器或网关）；自动取不到、眼镜也没上报地址时才用这里手填的值。");
        add(G_XFER, "transfer_defer_sec", 'i', 1800, "亮屏时传输最多推迟几秒", "你在用手机时，传输最多让路这么久。");

        // ---------- 眼镜原有功能（CamService.java）----------
        add(G_OLD, "glass_video", 'b', false, "眼镜录像", "开了才允许下指令开始或停止录像。");
        add(G_OLD, "glass_audio", 'b', false, "眼镜录音", "开了才允许下指令开始或停止录音。");
        add(G_OLD, "glass_video_sec", 'i', 180, "录像一段多少秒", "要和 DZZ 里录制设置一致，只用来估结束时刻。");
        add(G_OLD, "glass_audio_sec", 'i', 1800, "录音一段多少秒", "要和 DZZ 里录制设置一致，只用来估结束时刻。");

        // ---------- 暂停与调试 ----------
        add(G_DEBUG, "pause_until_ms", 'i', 0, "暂停拍照到哪个时刻", "毫秒时间戳，0 表示不暂停。一般用首页的暂停按钮，不手填。");
        add(G_DEBUG, "force_moving", 'b', false, "调试：当作一直在走动", "测试用，平时关。");
        add(G_DEBUG, "transfer_now", 'b', false, "一次性：立即传一次", "服务读到后会自动改回关。");
        add(G_DEBUG, "shoot_now", 'b', false, "一次性：立即拍一张", "服务读到后会自动改回关。");
        add(G_DEBUG, "glass_cmd", 's', "", "一次性：眼镜指令", "video_start / video_stop / audio_start / audio_stop / sync_time，服务读到后清空。");

        // ---------- 看护 care（Care.readCfg）----------
        add(G_CARE, "mod_care", 'b', true, "看护", "盯录音机、Tailscale，掉了自己拉起；定时向电脑发心跳。");
        String c = "mod_care_cfg.";
        add(G_CARE, c + "heartbeat_sec", 'i', 300, "心跳间隔（秒）", "向电脑发一个小包的间隔，最少 60。没配心跳目标地址就不发。");
        add(G_CARE, c + "heartbeat_host", 's', "", "心跳目标地址", "电脑的 Tailscale 地址。留空 = 不发心跳（没有 Tailscale 或不需要电脑端盯手机时就留空）。");
        add(G_CARE, c + "heartbeat_port", 'i', 9, "心跳目标端口", "UDP 端口，没有监听也没关系。");
        add(G_CARE, c + "tailscale_reconnect", 'b', true, "Tailscale 掉了自动重连", "发广播让 Tailscale 重新连。");
        add(G_CARE, c + "gps_restart", 'b', true, "GPSLogger 掉了自动拉起", "拉不起来会交给电脑处理。");
        add(G_CARE, c + "notif_evidence", 'b', true, "用通知记录当旁证", "判断别的 App 在不在时，参考常驻通知。");
        add(G_CARE, c + "tailscale_reconnect_gap_sec", 'i', 300, "Tailscale 重连最短间隔（秒）", "最少 60。");
        add(G_CARE, c + "gps_restart_gap_sec", 'i', 300, "GPSLogger 拉起最短间隔（秒）", "最少 60。");
        add(G_CARE, c + "gps_restart_max", 'i', 3, "GPSLogger 最多连续拉起几次", "超过就改由电脑处理，最少 1。");
        add(G_CARE, c + "grace_sec", 'i', 90, "掉线宽限（秒）", "掉了超过这么久才算数。");
        add(G_CARE, c + "need_mac_after_sec", 'i', 120, "拉不起来多久后交给电脑（秒）", "");
        addPattern(G_CARE, c + "quiet_start", "", "静默开始", "格式 HH:MM，留空 = 不设静默时段。静默时段里录音机没在录不算「掉了」。", HHMM_OR_EMPTY);
        addPattern(G_CARE, c + "quiet_end", "", "静默结束", "格式 HH:MM，留空 = 不设静默时段。", HHMM_OR_EMPTY);
        add(G_CARE, c + "watch", 'j', arr("tailscale"), "要看护的 App", "JSON 数组，可选 gpslogger、recorder、tailscale。10-15 19:20 起 App 自己录音，小米录音机退出看护；全天录音由 rec 模块自己盯。");

        // ---------- 事件 events（Events.java）----------
        add(G_EVENTS, "mod_events", 'b', true, "事件", "记录亮屏黑屏、前台应用切换、步数。");
        c = "mod_events_cfg.";
        add(G_EVENTS, c + "screen", 'b', true, "记亮屏黑屏解锁", "");
        add(G_EVENTS, c + "fg", 'b', true, "记前台应用切换", "需要「使用情况访问」授权。");
        add(G_EVENTS, c + "steps", 'b', true, "记步数", "");
        add(G_EVENTS, c + "steps_interval_sec", 'i', 300, "步数最短间隔（秒）", "最少 60。");
        add(G_EVENTS, c + "gap_min", 'i', 60, "多久没醒算「记录断档」（分钟）", "最少 5。");
        add(G_EVENTS, c + "backfill_h", 'i', 12, "补查前台应用的小时数", "重启后往回补查多久，最少 1。");

        // ---------- 通话 calllog（CallLog.java）----------
        add(G_CALL, "mod_calllog", 'b', true, "通话", "记电话和网络通话的起止，不读号码。");
        add(G_CALL, "mod_calllog_cfg.voip_min_sec", 'i', 3, "网络通话最短秒数", "短于这个的不算一次通话。");

        // ---------- 定位 loc（Loc.java）----------
        add(G_LOC, "mod_loc", 'b', true, "定位", "定时记录位置点；移动时每 30 秒一个点，静止每 5 分钟。");
        c = "mod_loc_cfg.";
        add(G_LOC, c + "interval_sec", 'i', 300, "取点间隔（秒）", "最少 30。越密越费电。");
        add(G_LOC, c + "timeout_sec", 'i', 20, "单次取点超时（秒）", "范围 3 到 60。");
        add(G_LOC, c + "idle_after_min", 'i', 120, "多久没走动就放慢（分钟）", "0 表示不放慢。");
        add(G_LOC, c + "idle_interval_sec", 'i', 900, "放慢后的取点间隔（秒）", "");
        add(G_LOC, c + "passive_sec", 'i', 60, "被动收点最短间隔（秒）", "收别的 App 取到的点。");
        add(G_LOC, c + "move_m", 'i', 150, "位移多少米算在动", "");
        add(G_LOC, c + "quality", 's', "balanced", "定位精度档", "low 省电 / balanced 均衡 / high 高精度。");
        add(G_LOC, c + "move_interval_sec", 'i', 30, "走动时取点间隔（秒）", "手机在走动时多久记一个位置点，越密越费电。填 0 = 关闭移动加密（走动时也按静止间隔取点）。");
        add(G_LOC, c + "still_interval_sec", 'i', 300, "静止时取点间隔（秒）", "手机没动时多久记一个位置点。");
        add(G_LOC, c + "move_gps", 'b', true, "走动时用 GPS", "走动时允许用 GPS 取点（更准、更费电）；关了只用网络定位。");
        add(G_LOC, c + "move_steps", 'i', 15, "多少步算在走动", "60 秒内走够这么多步，就进入移动模式。");
        add(G_LOC, c + "still_after_sec", 'i', 180, "没动多久回到静止（秒）", "移动模式下连续这么多秒没动，就回到静止的低频取点。");

        // ---------- 全天录音（Rec.java / RecService.java，约定见 RECORDING.md §2）----------
        add(G_REC, "mod_rec", 'b', false, "全天录音", "用手机麦克风全天录音，存成 m4a 小文件（约每小时 14 MB）。电话、语音通话占用麦克风时自动暂停，结束后续录；夜里在家按规则不录。");
        c = "mod_rec_cfg.";
        addChoice(G_REC, c + "source", "voice_recognition", "音源", "用哪个麦克风通道录。缺省「语音识别」处理最少、人声清楚；换了会换新文件重开。",
                new String[]{"voice_recognition", "mic", "camcorder", "unprocessed"},
                new String[]{"语音识别（缺省）", "普通麦克风", "摄像头方向麦克风", "未处理原始声音"});
        add(G_REC, c + "bitrate_kbps", 'i', 32, "码率（kbps）", "越大越清楚、文件越大。32 约每小时 14 MB。范围 16 到 128，建议 32 到 48。");
        add(G_REC, c + "sample_rate", 'i', 16000, "采样率（Hz）", "只认 8000、16000、24000、32000、44100、48000，其他值按 16000 处理。说话 16000 就够。");
        add(G_REC, c + "segment_min", 'i', 30, "每段录多少分钟", "到整点或半点就换一个新文件。范围 1 到 240。");
        add(G_REC, c + "night_enabled", 'b', false, "夜间不录", "开着：夜间时段（下面两项都要填）按规则停录。缺省关 = 24 小时都录。");
        addPattern(G_REC, c + "night_from", "", "夜间从几点开始", "格式 HH:MM，例如 23:00。留空 = 没有夜间时段。", HHMM_OR_EMPTY);
        addPattern(G_REC, c + "night_to", "", "夜间到几点结束", "格式 HH:MM，例如 07:00。可以跨午夜。留空 = 没有夜间时段。", HHMM_OR_EMPTY);
        add(G_REC, c + "night_home_only", 'b', true, "夜间只在家才停", "开着：夜里在家才停，不在家照录；关了：夜间时段一律停。");
        add(G_REC, c + "keep_overlay", 'b', false, "调试：一直留着悬浮窗", "启动录音后是否一直留着 1 像素的悬浮窗。平时关。");

        // ---------- 通知 notif（Notif.java）----------
        add(G_NOTIF, "mod_notif", 'b', true, "通知", "记录别的 App 的通知。微信、企业微信只记谁发来的和第一行（可以关成只记条数，见「聊天通知记谁和第一行」）。");
        c = "mod_notif_cfg.";
        add(G_NOTIF, c + "chat_preview", 'b', true, "聊天通知记谁和第一行", "开着：微信、企业微信来消息时，记下是谁发来的（或哪个群）和消息的第一行，整理一天时才知道谁找过你。关了：只记来了几条。电脑上已经在读微信聊天记录的可以关掉。");
        add(G_NOTIF, c + "private_pkgs", 'j', arr(), "只记条数的应用包名", "JSON 数组。写在这里的应用只记来了几条通知，不记内容（微信、企业微信写进来就连谁发的也不记）。");
        add(G_NOTIF, c + "skip_pkgs", 'j', arr(), "不记录的应用包名", "JSON 数组。");
        add(G_NOTIF, c + "always_pkgs", 'j', arr(), "每次快照都记的关键应用包名", "JSON 数组。这些应用的常驻通知每次快照都记、重新发出也记（比如车机 App 的「已连接」可当作「在车上」的证据）。缺省为空。");
        add(G_NOTIF, c + "dedup_ms", 'i', 3000, "重复通知合并（毫秒）", "同一条通知这么久内只记一次。");
        add(G_NOTIF, c + "ongoing_ms", 'i', 60000, "常驻通知最短记录间隔（毫秒）", "");
        add(G_NOTIF, c + "rec_sample_ms", 'i', 30000, "录音机通知取样间隔（毫秒）", "");
        add(G_NOTIF, c + "big_max", 'i', 300, "长文本最多记几个字", "");

        // ---------- 清理 cleanup（Cleanup.Params）----------
        add(G_CLEAN, "mod_cleanup", 'b', true, "清理", "电脑确认收到后，手机上的记录文件才会删。");
        c = "mod_cleanup_cfg.";
        add(G_CLEAN, c + "dry_run", 'b', true, "试运行（不真删）", "开着只记「会删什么」，不真删。只有明确关掉才会真删文件。");
        add(G_CLEAN, c + "unconfirmed_days", 'i', 7, "没被电脑确认几天后删", "范围 1 到 365。");
        add(G_CLEAN, c + "remind_days", 'j', arr(2, 5, 6), "第几天提醒", "JSON 数组。删之前一天一定会提醒。");
        add(G_CLEAN, c + "min_free_gb", 'd', 20, "剩余空间低于多少 GB 就清理", "第二道，从最旧的删起。");
        add(G_CLEAN, c + "dirs", 'j', arr("raw", "timeline", "notif", "events", "shots", "glasscam.log.1", "rec"), "管辖的目录", "JSON 数组。只会动这些目录里的文件。");
        add(G_CLEAN, c + "scan_interval_min", 'i', 30, "扫描间隔（分钟）", "最少 30。");
        add(G_CLEAN, c + "quiet_start_hour", 'i', 0, "静默开始（几点）", "0 到 23，这段时间不发通知。开始和结束相同 = 不静默（缺省）。");
        add(G_CLEAN, c + "quiet_end_hour", 'i', 0, "静默结束（几点）", "0 到 23。");
        add(G_CLEAN, c + "pressure_min_age_days", 'i', 2, "空间不足时只删放了几天以上的", "");

        // ---------- 提醒 alerts（MODULES2.md G）----------
        add(G_ALERTS, "mod_alerts", 'b', true, "提醒", "只提醒要你处理的事：眼镜长时间没连上、空间不足、模块反复出错等。");
        c = "mod_alerts_cfg.";
        add(G_ALERTS, c + "disconnect_min", 'i', 30, "眼镜没连上多久提醒（分钟）", "只算拍照时段内。");
        add(G_ALERTS, c + "min_free_gb", 'd', 3, "剩余空间低于多少 GB 提醒", "");
        add(G_ALERTS, c + "crash_per_hour", 'i', 3, "模块一小时内出错几次提醒", "");
        add(G_ALERTS, c + "red_min", 'i', 30, "严重问题持续多久提醒（分钟）", "");
        add(G_ALERTS, c + "vpn_down_min", 'i', 30, "Tailscale 断多久提醒（分钟）", "");
        add(G_ALERTS, c + "repeat_hours", 'i', 24, "同一类提醒最短间隔（小时）", "");
        addPattern(G_ALERTS, c + "quiet_start", "", "静默开始", "格式 HH:MM，例如 23:00。静默时段里不发提醒通知（最严重的除外）；留空 = 不静默。", HHMM_OR_EMPTY);
        addPattern(G_ALERTS, c + "quiet_end", "", "静默结束", "格式 HH:MM，例如 08:00，可以跨午夜。留空 = 不静默。", HHMM_OR_EMPTY);

        add(G_ALERTS, "mod_morning", 'b', true, "早上提醒没办完的事", "还有答应过、没办完的事时，每天早上发一条通知，把最早记下的几件列出来。单子是电脑整理时记的。");
        addPattern(G_ALERTS, "mod_morning_cfg.at", "08:30", "早上几点提醒", "格式 HH:MM。这个时间之后的三个小时里，手机哪一轮醒来先碰上就发；一天只发一次。", "([01]?\\d|2[0-3]):[0-5]\\d");

        // ---------- 耗电记录 power（Power.java）----------
        add(G_POWER, "mod_power", 'b', true, "耗电记录", "每小时记一行：手机掉了多少电（分亮屏、灭屏、充电）和本应用估算用了多少（录音、定位、眼镜、其他）。首页「耗电」卡片能看；电脑端时间轴有 power/hour，原始行在 files/power/。");
        c = "mod_power_cfg.";
        add(G_POWER, c + "capacity_mah", 'd', 5000, "电池容量（mAh）", "把掉电百分比换成 mAh 用，按自己手机的电池容量填（规格页能查到）。");
        add(G_POWER, c + "ma_rec", 'd', 50, "估算：录音时的平均电流（mA）", "录音时麦克风加 CPU 不能休眠。典型值约 50 mA，只是估算，可按自己手机的实测校准。");
        add(G_POWER, c + "ma_gps", 'd', 65, "估算：GPS 开着的电流（mA）", "典型值约 65 mA。只算 GPS provider 订阅和单次取点期间。");
        add(G_POWER, c + "ma_scan", 'd', 12, "估算：蓝牙扫描时的电流（mA）", "每 5 分钟扫 6 秒左右，量很小。");
        add(G_POWER, c + "ma_conn", 'd', 1.5, "估算：眼镜连着的电流（mA）", "BLE 连接空闲。");
        add(G_POWER, c + "ma_xfer", 'd', 150, "估算：热点传输时的电流（mA）", "连眼镜热点下载照片期间，Wi-Fi 加网络栈。");
        add(G_POWER, c + "ma_cpu", 'd', 120, "估算：CPU 干活时每秒的电流（mA）", "本应用各线程累计的 CPU 秒乘它。");
        add(G_POWER, c + "ma_awake", 'd', 25, "估算：本应用拿着唤醒锁时多出的电流（mA）", "CPU 不进深睡的额外代价。");

        // ---------- 时间线标签（TimelineView.java / Tl.java：内嵌同一份网页 + 离线缓存，App 底部第一个标签）----------
        addChoice(G_WEB, "ui_skin", "swiss", "界面皮肤", "控制整个 App、时间线、回顾页与桌面小组件的配色主题；也可以在「我的」页里直接点选切换。",
                new String[]{"swiss", "aurora", "pop", "auto"},
                new String[]{"瑞士精工（主默认）", "液态极光", "波普画报", "自动跟随口味"});
        add(G_WEB, "tl_url", 's', "", "时间线数据来源（电脑地址）", "底部「时间线」标签在 App 里直接显示电脑上 tl-serve 的同一份网页（不开浏览器），只用这里的 主机:端口，形如 http://电脑地址:8765/index.html。留空 = 还没配（标签里会提示；电脑端若在手机上起了本机中转 127.0.0.1:18766 则走中转）。必须是私网或 Tailscale 地址（100.64–127.x、10.x、172.16–31.x、192.168.x、127.x、*.ts.net），公网地址会被拒绝。电脑连不上时显示手机上存的上一次那一页并说明是旧的。");
        add(G_WEB, "bridge_token", 's', "", "免 ADB 无线桥接配对口令", "由电脑端 `daily-pilot phone setup` 自动写入的 32 位随机口令。留空 = 关闭无线桥接端口；开启后仅接受局域网/Tailscale 内带口令的配对电脑连接，用于华为/老安卓拔线或重启后无缝保持无线控屏与数据同步。");
        add(G_WEB, "bridge_port", 'i', 18765, "免 ADB 无线桥接端口", "缺省 18765，仅在配置了 bridge_token 时监听局域网/Tailscale。");
    }

    private Defaults() { }
}
