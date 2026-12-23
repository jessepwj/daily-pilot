package app.dailypilot.companion;

import android.content.Context;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * 已配对远控电脑与偏好存储（files/pc_hosts.json，私有目录、allowBackup=false）。
 * 所有面向前端 UI 或桥接回读的列表输出均自动脱敏，不返回明文 PIN。
 */
final class PcHosts {
    static final int DEFAULT_PORT = 39481;
    static final int DEFAULT_HUB_PORT = 18766;
    private static final String FILE_NAME = "pc_hosts.json";
    private static final int MAX_RECENT_APPS = 10;
    private static final long HUB_FLUSH_INTERVAL_MS = 60_000L;
    private static final Object LOCK = new Object();
    private static String sCachedJson = null;
    /** 上次走通的那条路，一台电脑一份：两台轮着问的时候，谁也不冲掉谁的（冲掉一次就要多写一次文件）。 */
    private static final class LastHub { String url = "", link = ""; int rttMs; long flushMs; }
    private static final Map<String, LastHub> LAST_HUB = new HashMap<>();

    private static final String ENC_PREFIX = "enc:v1:";
    private static final String KEY_ALIAS = "dp_pc_secrets_v1";

    private PcHosts() { }

    /** Internal private storage (inaccessible via USB/MTP/other apps). */
    private static File file(Context ctx) {
        return new File(ctx.getFilesDir(), FILE_NAME);
    }

    private static File legacyExternalFile(Context ctx) {
        return new File(Store.root(ctx), FILE_NAME);
    }

    private static SecretKey getOrCreateSecretKey() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (ks.containsAlias(KEY_ALIAS)) {
            KeyStore.Entry entry = ks.getEntry(KEY_ALIAS, null);
            if (entry instanceof KeyStore.SecretKeyEntry) {
                return ((KeyStore.SecretKeyEntry) entry).getSecretKey();
            }
        }
        KeyGenerator kg = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        kg.init(new KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build());
        return kg.generateKey();
    }

    private static String encryptSecret(String plain) {
        if (plain == null || plain.isEmpty() || plain.startsWith(ENC_PREFIX)) return plain == null ? "" : plain;
        try {
            SecretKey key = getOrCreateSecretKey();
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.ENCRYPT_MODE, key);
            byte[] iv = c.getIV();
            byte[] ct = c.doFinal(plain.getBytes("UTF-8"));
            byte[] blob = new byte[1 + iv.length + ct.length];
            blob[0] = (byte) iv.length;
            System.arraycopy(iv, 0, blob, 1, iv.length);
            System.arraycopy(ct, 0, blob, 1 + iv.length, ct.length);
            return ENC_PREFIX + Base64.encodeToString(blob, Base64.NO_WRAP);
        } catch (Throwable ignored) {
            return plain;
        }
    }

    private static String decryptSecret(String stored) {
        if (stored == null || stored.isEmpty() || !stored.startsWith(ENC_PREFIX)) return stored == null ? "" : stored;
        try {
            byte[] blob = Base64.decode(stored.substring(ENC_PREFIX.length()), Base64.NO_WRAP);
            if (blob.length < 2) return "";
            int ivLen = blob[0] & 0xff;
            if (ivLen < 8 || 1 + ivLen >= blob.length) return "";
            byte[] iv = Arrays.copyOfRange(blob, 1, 1 + ivLen);
            byte[] ct = Arrays.copyOfRange(blob, 1 + ivLen, blob.length);
            SecretKey key = getOrCreateSecretKey();
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, iv));
            return new String(c.doFinal(ct), "UTF-8");
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static JSONObject copyWithSecrets(JSONObject src, boolean encrypt) {
        try {
            JSONObject out = new JSONObject(src.toString());
            JSONArray hosts = out.optJSONArray("hosts");
            if (hosts != null) {
                for (int i = 0; i < hosts.length(); i++) {
                    JSONObject h = hosts.optJSONObject(i);
                    if (h == null) continue;
                    for (String k : new String[]{"hub_token", "pin"}) {
                        String v = h.optString(k, "");
                        if (!v.isEmpty()) {
                            h.put(k, encrypt ? encryptSecret(v) : decryptSecret(v));
                        }
                    }
                }
            }
            return out;
        } catch (Throwable ignored) {
            return src;
        }
    }

    private static void wipeAndDelete(File f) {
        if (f == null || !f.isFile()) return;
        try {
            long len = Math.min(f.length(), 256 * 1024L);
            if (len > 0) {
                byte[] zeros = new byte[(int) len];
                try (FileOutputStream fos = new FileOutputStream(f)) {
                    fos.write(zeros);
                    fos.getFD().sync();
                }
            }
        } catch (Throwable ignored) { }
        try { f.delete(); } catch (Throwable ignored) { }
    }

    static JSONObject defaultPrefs() {
        JSONObject p = new JSONObject();
        try {
            p.put("touch_mode", "snug");       // snug | trackpad | direct
            p.put("layout_mode", "snug");      // snug | preserve
            p.put("quality", "auto");          // auto | high | locked | balanced | smooth
            p.put("audio_enabled", true);
            p.put("mute_host_audio", false);
            p.put("clipboard_sync", true);
            p.put("tailscale_mode", 1);        // 0=off, 1=auto(LAN->TS->P2P), 2=tailscale-only
            p.put("density_preset", "auto");   // auto | sharp | wide
        } catch (Throwable ignored) { }
        return p;
    }

    static JSONObject load(Context ctx) {
        synchronized (LOCK) {
            return loadLocked(ctx);
        }
    }

    private static JSONObject loadLocked(Context ctx) {
        JSONObject root = new JSONObject();
        if (sCachedJson != null && !sCachedJson.isEmpty()) {
            try {
                root = new JSONObject(sCachedJson);
            } catch (Throwable ignored) {
                root = new JSONObject();
                sCachedJson = null;
            }
        } else {
            File f = file(ctx);
            File legacy = legacyExternalFile(ctx);
            boolean migrated = false;
            File readTarget = f.isFile() ? f : (legacy.isFile() ? legacy : null);
            if (readTarget != null) {
                migrated = (readTarget == legacy);
                try (FileInputStream fis = new FileInputStream(readTarget)) {
                    ByteArrayOutputStream bos = new ByteArrayOutputStream();
                    byte[] buf = new byte[4096];
                    int n;
                    while ((n = fis.read(buf)) >= 0) bos.write(buf, 0, n);
                    String txt = new String(bos.toByteArray(), "UTF-8");
                    if (!txt.trim().isEmpty()) {
                        JSONObject raw = new JSONObject(txt);
                        root = copyWithSecrets(raw, false);
                        sCachedJson = root.toString();
                        rebuildRouteCacheLocked(root);
                    }
                } catch (Throwable ignored) {
                    root = new JSONObject();
                }
            }
            if (migrated && root.has("hosts")) {
                try {
                    saveLocked(ctx, root);
                    wipeAndDelete(legacy);
                    Store.log(ctx, "PcHosts migrated to internal encrypted storage");
                } catch (Throwable ignored) { }
            }
        }
        try {
            if (!root.has("hosts") || !(root.opt("hosts") instanceof JSONArray)) {
                root.put("hosts", new JSONArray());
            }
            JSONObject def = defaultPrefs();
            JSONObject cur = root.optJSONObject("prefs");
            if (cur == null) {
                root.put("prefs", def);
            } else {
                for (java.util.Iterator<String> it = def.keys(); it.hasNext(); ) {
                    String k = it.next();
                    if (!cur.has(k)) cur.put(k, def.get(k));
                }
            }
        } catch (Throwable ignored) { }
        return root;
    }

    static final class HostRouteInfo {
        final String id;
        final String hubToken;
        final String hubCertSha256;
        final int hubPort;
        final String[] lanIps;
        final String tailscaleIp;
        final boolean isDefault;

        HostRouteInfo(String id, String hubToken, String hubCertSha256, int hubPort,
                      String[] lanIps, String tailscaleIp, boolean isDefault) {
            this.id = id;
            this.hubToken = hubToken;
            this.hubCertSha256 = hubCertSha256;
            this.hubPort = hubPort;
            this.lanIps = lanIps;
            this.tailscaleIp = tailscaleIp;
            this.isDefault = isDefault;
        }
    }

    private static volatile HostRouteInfo[] sRouteCache = null;

    private static void rebuildRouteCacheLocked(JSONObject root) {
        JSONArray hosts = root == null ? null : root.optJSONArray("hosts");
        if (hosts == null || hosts.length() == 0) {
            sRouteCache = new HostRouteInfo[0];
            return;
        }
        HostRouteInfo[] arr = new HostRouteInfo[hosts.length()];
        int count = 0;
        for (int i = 0; i < hosts.length(); i++) {
            JSONObject h = hosts.optJSONObject(i);
            if (h == null) continue;
            JSONArray lanArr = h.optJSONArray("lan_ips");
            String[] lans;
            if (lanArr != null && lanArr.length() > 0) {
                lans = new String[lanArr.length()];
                for (int j = 0; j < lanArr.length(); j++) {
                    lans[j] = lanArr.optString(j, "").trim();
                }
            } else {
                lans = new String[0];
            }
            arr[count++] = new HostRouteInfo(
                    h.optString("id", ""),
                    h.optString("hub_token", "").trim(),
                    h.optString("hub_cert_sha256", "").trim(),
                    h.optInt("hub_port", DEFAULT_HUB_PORT),
                    lans,
                    h.optString("tailscale_ip", "").trim(),
                    h.optBoolean("default_host", false)
            );
        }
        sRouteCache = count == arr.length ? arr : Arrays.copyOf(arr, count);
    }

    static HostRouteInfo getRouteById(Context ctx, String hostId) {
        HostRouteInfo[] cache = sRouteCache;
        if (cache == null) {
            synchronized (LOCK) {
                cache = sRouteCache;
                if (cache == null) {
                    JSONObject root = loadLocked(ctx);
                    rebuildRouteCacheLocked(root);
                    cache = sRouteCache;
                }
            }
        }
        if (cache == null || cache.length == 0) return null;
        if (hostId == null || hostId.trim().isEmpty()) {
            for (HostRouteInfo info : cache) {
                if (info.isDefault) return info;
            }
            return cache[0];
        }
        for (HostRouteInfo info : cache) {
            if (hostId.equals(info.id)) return info;
        }
        return null;
    }

    /** 电脑每次回话都带着自己现在的地址。路由器给它换了地址，这里跟着换：不用重新配对，在家也不会一直绕 Tailscale。 */
    static void nowAt(Context ctx, HostRouteInfo was, String told, String used) {
        String[] lan = PairLink.lanNow(told, was.lanIps, used);
        String ts = was.tailscaleIp;
        for (String raw : told.split(",")) if (PairLink.isNear(raw.trim()) && PairLink.isTailscale(raw.trim())) ts = raw.trim();
        if (Arrays.equals(lan, was.lanIps) && ts.equals(was.tailscaleIp)) return;
        synchronized (LOCK) {
            try {
                JSONObject root = loadLocked(ctx);
                JSONArray hosts = root.optJSONArray("hosts");
                for (int i = 0; hosts != null && i < hosts.length(); i++) {
                    JSONObject h = hosts.optJSONObject(i);
                    if (h == null || !was.id.equals(h.optString("id", ""))) continue;
                    h.put("lan_ips", new JSONArray(Arrays.asList(lan)));
                    h.put("tailscale_ip", ts);
                    saveLocked(ctx, root);
                    Store.log(ctx, "PcHosts 电脑地址有变，已更新 id=" + was.id);
                    return;
                }
            } catch (Throwable ignored) { }
        }
    }

    /** 整屏实时控制的口令：扫码那天电脑上可能还没装它，后来也可能换过。从电脑的回话里取出来存好，不往网页里传。 */
    static void takePin(Context ctx, String hostId, JSONObject res) {
        String pin = res.optString("pin", "").trim();
        res.remove("pin");
        if (pin.isEmpty()) return;
        synchronized (LOCK) {
            try {
                JSONObject root = loadLocked(ctx);
                JSONArray hosts = root.optJSONArray("hosts");
                for (int i = 0; hosts != null && i < hosts.length(); i++) {
                    JSONObject h = hosts.optJSONObject(i);
                    if (h == null || !hostId.equals(h.optString("id", ""))) continue;
                    int port = res.optInt("port", h.optInt("port", DEFAULT_PORT));
                    if (pin.equals(h.optString("pin", "")) && port == h.optInt("port", DEFAULT_PORT)) return;
                    h.put("pin", pin);
                    h.put("port", port);
                    saveLocked(ctx, root);
                    Store.log(ctx, "PcHosts 更新了整屏控制的口令 id=" + hostId);
                    return;
                }
            } catch (Throwable ignored) { }
        }
    }

    static void clearLastHubRouteCache() {
        synchronized (LOCK) { LAST_HUB.clear(); }
    }

    private static void saveLocked(Context ctx, JSONObject root) throws Exception {
        File f = file(ctx);
        File parent = f.getParentFile();
        if (parent != null && !parent.exists()) parent.mkdirs();
        File tmp = new File(f.getParentFile(), FILE_NAME + ".tmp");
        String plainJson = root.toString();
        sCachedJson = plainJson;
        rebuildRouteCacheLocked(root);
        String diskJson = copyWithSecrets(root, true).toString(2);
        byte[] data = diskJson.getBytes("UTF-8");
        try (FileOutputStream fos = new FileOutputStream(tmp)) {
            fos.write(data);
            fos.getFD().sync();
        }
        if (!tmp.renameTo(f)) {
            try (FileOutputStream fos = new FileOutputStream(f)) {
                fos.write(data);
                fos.getFD().sync();
            }
            tmp.delete();
        }
    }

    static JSONObject prefs(Context ctx) {
        JSONObject p = load(ctx).optJSONObject("prefs");
        return p == null ? defaultPrefs() : p;
    }

    static JSONObject updatePrefs(Context ctx, JSONObject patch) {
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONObject p = root.optJSONObject("prefs");
            if (p == null) p = defaultPrefs();
            try {
                if (patch != null) {
                    String[] strKeys = {"touch_mode", "layout_mode", "quality", "density_preset"};
                    for (String k : strKeys) {
                        if (patch.has(k)) {
                            String v = patch.optString(k, "").trim().toLowerCase(Locale.US);
                            if (!v.isEmpty()) p.put(k, v);
                        }
                    }
                    String[] boolKeys = {"audio_enabled", "mute_host_audio", "clipboard_sync"};
                    for (String k : boolKeys) {
                        if (patch.has(k)) p.put(k, patch.optBoolean(k));
                    }
                    if (patch.has("tailscale_mode")) {
                        int tm = patch.optInt("tailscale_mode", 1);
                        if (tm < 0 || tm > 2) tm = 1;
                        p.put("tailscale_mode", tm);
                    }
                }
                root.put("prefs", p);
                saveLocked(ctx, root);
            } catch (Throwable t) {
                Store.log(ctx, "PcHosts updatePrefs failed: " + t.getMessage());
            }
            return p;
        }
    }

    static JSONObject upsertFromPair(Context ctx, JSONObject input) throws Exception {
        if (input == null) throw new IllegalArgumentException("empty pair payload");
        String name = input.optString("name", "").trim();
        String deviceId = input.optString("device_id", "").trim();
        String deviceCode = input.optString("device_code", "").replaceAll("[^0-9]", "");
        String tailscaleIp = input.optString("tailscale_ip", "").trim();
        String pin = input.optString("pin", "").trim();
        String os = input.optString("os", "macos").trim().toLowerCase(Locale.US);
        int port = input.optInt("port", DEFAULT_PORT);
        if (port < 1 || port > 65535) port = DEFAULT_PORT;
        int hubPort = input.optInt("hub_port", 0);
        if (hubPort < 1 || hubPort > 65535) hubPort = 0;
        String hubToken = input.optString("hub_token", "").trim();
        String hubCertSha = input.optString("hub_cert_sha256", "").trim().toUpperCase(Locale.US).replace(":", "");

        JSONArray lanIps = new JSONArray();
        JSONArray rawIps = input.optJSONArray("lan_ips");
        if (rawIps != null) {
            for (int i = 0; i < rawIps.length(); i++) {
                String ip = rawIps.optString(i, "").trim();
                if (!ip.isEmpty() && !containsStr(lanIps, ip)) lanIps.put(ip);
            }
        }
        String singleLan = input.optString("lan_ip", "").trim();
        if (!singleLan.isEmpty() && !containsStr(lanIps, singleLan)) lanIps.put(singleLan);

        String target = input.optString("target", "").trim();
        if (lanIps.length() == 0 && tailscaleIp.isEmpty() && deviceCode.length() != 9 && target.isEmpty()) {
            throw new IllegalArgumentException("至少需要一个连接地址（lan_ips / tailscale_ip / 9 位 device_code / target）");
        }
        if (name.isEmpty()) {
            if (!tailscaleIp.isEmpty()) name = tailscaleIp;
            else if (lanIps.length() > 0) name = lanIps.optString(0);
            else if (deviceCode.length() == 9) name = "电脑 " + deviceCode;
            else name = target;
        }

        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) hosts = new JSONArray();

            String explicitId = input.optString("id", "").trim();
            int matchIdx = -1;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null) continue;
                if (!explicitId.isEmpty() && explicitId.equals(h.optString("id", ""))) {
                    matchIdx = i;
                    break;
                }
                if (!deviceId.isEmpty() && deviceId.equals(h.optString("device_id", ""))) {
                    matchIdx = i;
                    break;
                }
                if (deviceCode.length() == 9 && deviceCode.equals(h.optString("device_code", ""))) {
                    matchIdx = i;
                    break;
                }
                if (!tailscaleIp.isEmpty() && tailscaleIp.equals(h.optString("tailscale_ip", ""))) {
                    matchIdx = i;
                    break;
                }
                // 没装远程桌面、也没有 Tailscale 的电脑只有这些可认；认不出来，重新配对一次就会多出一台
                boolean sameHub = !hubToken.isEmpty() && hubToken.equals(h.optString("hub_token", ""))
                        || !hubCertSha.isEmpty() && hubCertSha.equals(h.optString("hub_cert_sha256", ""));
                if (sameHub || name.equals(h.optString("name", "")) && os.equals(h.optString("os", "")) && shareOne(lanIps, h.optJSONArray("lan_ips"))) {
                    matchIdx = i;
                    break;
                }
            }

            JSONObject entry = matchIdx >= 0 ? hosts.optJSONObject(matchIdx) : new JSONObject();
            String id = entry.optString("id", "").trim();
            if (id.isEmpty()) id = !explicitId.isEmpty() ? explicitId : UUID.randomUUID().toString().replace("-", "").substring(0, 12);

            entry.put("id", id);
            entry.put("name", name);
            entry.put("os", os.isEmpty() ? "macos" : os);
            entry.put("port", port);
            if (lanIps.length() > 0) entry.put("lan_ips", lanIps);
            else if (!entry.has("lan_ips")) entry.put("lan_ips", new JSONArray());
            if (!tailscaleIp.isEmpty()) entry.put("tailscale_ip", tailscaleIp);
            if (deviceCode.length() == 9) entry.put("device_code", deviceCode);
            if (!deviceId.isEmpty()) entry.put("device_id", deviceId);
            if (!target.isEmpty()) entry.put("target", target);
            if (!pin.isEmpty()) entry.put("pin", pin);
            if (hubPort > 0) entry.put("hub_port", hubPort);
            else if (!entry.has("hub_port")) entry.put("hub_port", DEFAULT_HUB_PORT);
            if (!hubToken.isEmpty()) entry.put("hub_token", hubToken);
            if (!hubCertSha.isEmpty()) entry.put("hub_cert_sha256", hubCertSha);
            if (!entry.has("recent_apps")) entry.put("recent_apps", new JSONArray());
            entry.put("updated_ms", System.currentTimeMillis());

            boolean wantDefault = input.optBoolean("default_host", hosts.length() == 0 || matchIdx >= 0 && entry.optBoolean("default_host", false));
            if (wantDefault || hosts.length() == 0) {
                for (int i = 0; i < hosts.length(); i++) {
                    JSONObject h = hosts.optJSONObject(i);
                    if (h != null) h.put("default_host", false);
                }
                entry.put("default_host", true);
            } else if (!entry.has("default_host")) {
                entry.put("default_host", false);
            }

            if (matchIdx < 0) {
                hosts.put(entry);
            }
            root.put("hosts", hosts);
            saveLocked(ctx, root);
            Store.log(ctx, "PcHosts upsert id=" + id + " name=" + name + " lan=" + lanIps.length()
                    + " ts=" + (!tailscaleIp.isEmpty()) + " code=" + (deviceCode.length() == 9)
                    + " pin_set=" + (!entry.optString("pin", "").isEmpty()));
            return new JSONObject()
                    .put("ok", true)
                    .put("host_id", id)
                    .put("name", name)
                    .put("count", hosts.length())
                    .put("default_host", entry.optBoolean("default_host", false));
        }
    }

    static JSONObject getById(Context ctx, String hostId) {
        JSONArray hosts = load(ctx).optJSONArray("hosts");
        if (hosts == null || hosts.length() == 0) return null;
        if (hostId == null || hostId.trim().isEmpty()) return getDefault(ctx);
        for (int i = 0; i < hosts.length(); i++) {
            JSONObject h = hosts.optJSONObject(i);
            if (h != null && hostId.equals(h.optString("id", ""))) return h;
        }
        return null;
    }

    /** 不止一台电脑时，这台叫什么；只有一台时不用说是哪台，给空。 */
    static String nameIfMany(Context ctx, String hostId) {
        JSONArray hosts = load(ctx).optJSONArray("hosts");
        if (hosts == null || hosts.length() < 2 || hostId == null || hostId.isEmpty()) return "";
        JSONObject h = getById(ctx, hostId);
        return h == null ? "" : shortName(hosts, h);
    }

    /** 窄处用的名字：「潘文杰的Mac Studio」只说「Mac Studio」。说短了和另一台分不清的，就都用全名。 */
    static String shortName(JSONArray hosts, JSONObject h) {
        String full = h.optString("name", "").trim(), brief = brief(full);
        for (int i = 0; i < hosts.length(); i++) {
            JSONObject o = hosts.optJSONObject(i);
            if (o != null && !o.optString("id", "").equals(h.optString("id", "")) && brief.equals(brief(o.optString("name", "").trim()))) return full;
        }
        return brief;
    }

    private static String brief(String name) {
        String s = name.replaceFirst("^.{1,14}?(的|['’]s )\\s*", "");
        return s.isEmpty() ? name : s;
    }

    static JSONObject getDefault(Context ctx) {
        JSONArray hosts = load(ctx).optJSONArray("hosts");
        if (hosts == null || hosts.length() == 0) return null;
        for (int i = 0; i < hosts.length(); i++) {
            JSONObject h = hosts.optJSONObject(i);
            if (h != null && h.optBoolean("default_host", false)) return h;
        }
        return hosts.optJSONObject(0);
    }

    static boolean setDefault(Context ctx, String hostId) {
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return false;
            boolean found = false;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null) continue;
                boolean hit = hostId.equals(h.optString("id", ""));
                try { h.put("default_host", hit); } catch (Throwable ignored) { }
                if (hit) found = true;
            }
            if (found) {
                try {
                    root.put("hosts", hosts);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
            }
            return found;
        }
    }

    static boolean remove(Context ctx, String hostId) {
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return false;
            JSONArray kept = new JSONArray();
            boolean removed = false;
            boolean lostDefault = false;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null) continue;
                if (hostId.equals(h.optString("id", ""))) {
                    removed = true;
                    if (h.optBoolean("default_host", false)) lostDefault = true;
                } else {
                    kept.put(h);
                }
            }
            if (removed) {
                if (lostDefault && kept.length() > 0) {
                    try { kept.getJSONObject(0).put("default_host", true); } catch (Throwable ignored) { }
                }
                try {
                    root.put("hosts", kept);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
            }
            return removed;
        }
    }

    static void recordRecentApp(Context ctx, String hostId, String bundleId, String appName, String iconPngB64) {
        if (bundleId == null || bundleId.trim().isEmpty() || PcRemoteEngine.FULL_DESKTOP_BUNDLE_ID.equals(bundleId)) return;
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null || !hostId.equals(h.optString("id", ""))) continue;
                try {
                    JSONArray prev = h.optJSONArray("recent_apps");
                    JSONArray next = new JSONArray();
                    JSONObject cur = new JSONObject()
                            .put("bundle_id", bundleId)
                            .put("name", appName == null || appName.isEmpty() ? bundleId : appName)
                            .put("used_ms", System.currentTimeMillis());
                    // 仅缓存较小图标（防止 pc_hosts.json 膨胀）
                    if (iconPngB64 != null && !iconPngB64.isEmpty() && iconPngB64.length() <= 24_000) {
                        cur.put("icon_png_b64", iconPngB64);
                    }
                    next.put(cur);
                    if (prev != null) {
                        for (int j = 0; j < prev.length(); j++) {
                            JSONObject old = prev.optJSONObject(j);
                            if (old == null) continue;
                            if (bundleId.equals(old.optString("bundle_id", ""))) {
                                if (!cur.has("icon_png_b64") && old.has("icon_png_b64")) {
                                    cur.put("icon_png_b64", old.optString("icon_png_b64", ""));
                                }
                            } else if (next.length() < MAX_RECENT_APPS) {
                                next.put(old);
                            }
                        }
                    }
                    h.put("recent_apps", next);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
                return;
            }
        }
    }

    static void recordLastConnected(Context ctx, String hostId, String linkLabel, int rttMs) {
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null || !hostId.equals(h.optString("id", ""))) continue;
                try {
                    h.put("last_connected_ms", System.currentTimeMillis());
                    h.put("last_link", linkLabel == null ? "" : linkLabel);
                    h.put("last_rtt_ms", rttMs);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
                return;
            }
        }
    }

    static String fastLastHubUrl(String hostId) {
        synchronized (LOCK) {
            LastHub l = LAST_HUB.get(hostId == null ? "" : hostId);
            return l == null ? "" : l.url;
        }
    }

    static String fastLastHubLink(String hostId) {
        synchronized (LOCK) {
            LastHub l = LAST_HUB.get(hostId == null ? "" : hostId);
            return l == null ? "" : l.link;
        }
    }

    static void recordLastHub(Context ctx, String hostId, String baseUrl, String linkLabel, int rttMs) {
        String hid = hostId == null ? "" : hostId;
        String url = baseUrl == null ? "" : baseUrl;
        String link = linkLabel == null ? "" : linkLabel;
        long now = System.currentTimeMillis();
        synchronized (LOCK) {
            LastHub l = LAST_HUB.get(hid);
            if (l == null) LAST_HUB.put(hid, l = new LastHub());
            int rtt = rttMs > 0 ? rttMs : l.rttMs;
            boolean routeChanged = !url.equals(l.url) || !link.equals(l.link);
            l.url = url;
            l.link = link;
            l.rttMs = rtt;
            if (!routeChanged && l.flushMs > 0L && (now - l.flushMs) < HUB_FLUSH_INTERVAL_MS) {
                return;
            }
            l.flushMs = now;
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null || !hid.equals(h.optString("id", ""))) continue;
                try {
                    h.put("last_hub_url", url);
                    h.put("last_hub_link", link);
                    h.put("last_hub_rtt_ms", rtt);
                    h.put("last_hub_ms", now);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
                return;
            }
        }
    }

    static void updateHubCertSha256(Context ctx, String hostId, String sha256) {
        if (hostId == null || hostId.isEmpty() || sha256 == null) return;
        String norm = sha256.trim().toUpperCase(Locale.US).replace(":", "");
        if (norm.length() != 64) return;
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null || !hostId.equals(h.optString("id", ""))) continue;
                if (norm.equalsIgnoreCase(h.optString("hub_cert_sha256", ""))) return;
                try {
                    h.put("hub_cert_sha256", norm);
                    saveLocked(ctx, root);
                } catch (Throwable ignored) { }
                return;
            }
        }
    }

    static boolean updateHubToken(Context ctx, String hostId, String newToken) {
        if (hostId == null || hostId.isEmpty() || newToken == null || newToken.trim().isEmpty()) return false;
        synchronized (LOCK) {
            JSONObject root = loadLocked(ctx);
            JSONArray hosts = root.optJSONArray("hosts");
            if (hosts == null) return false;
            for (int i = 0; i < hosts.length(); i++) {
                JSONObject h = hosts.optJSONObject(i);
                if (h == null || !hostId.equals(h.optString("id", ""))) continue;
                try {
                    h.put("hub_token", newToken.trim());
                    h.put("updated_ms", System.currentTimeMillis());
                    saveLocked(ctx, root);
                    return true;
                } catch (Throwable ignored) {
                    return false;
                }
            }
            return false;
        }
    }

    /** 返回给前端和 `/pc/list` 的脱敏列表（不含明文 PIN）。 */
    static JSONArray listForUi(Context ctx) {
        JSONArray hosts = load(ctx).optJSONArray("hosts");
        JSONArray out = new JSONArray();
        if (hosts == null) return out;
        for (int i = 0; i < hosts.length(); i++) {
            JSONObject h = hosts.optJSONObject(i);
            if (h == null) continue;
            JSONObject safe = new JSONObject();
            try {
                safe.put("id", h.optString("id", ""));
                safe.put("name", h.optString("name", "电脑"));
                safe.put("short", shortName(hosts, h));
                safe.put("os", h.optString("os", "macos"));
                safe.put("port", h.optInt("port", DEFAULT_PORT));
                safe.put("hub_port", h.optInt("hub_port", DEFAULT_HUB_PORT));
                safe.put("has_hub", !h.optString("hub_token", "").isEmpty());
                safe.put("has_tls", !h.optString("hub_cert_sha256", "").isEmpty());
                safe.put("last_hub_link", h.optString("last_hub_link", ""));
                safe.put("last_hub_rtt_ms", h.optInt("last_hub_rtt_ms", 0));
                safe.put("lan_ips", h.optJSONArray("lan_ips") == null ? new JSONArray() : h.optJSONArray("lan_ips"));
                safe.put("tailscale_ip", h.optString("tailscale_ip", ""));
                safe.put("device_code", h.optString("device_code", ""));
                safe.put("device_id", h.optString("device_id", ""));
                safe.put("target", h.optString("target", ""));
                safe.put("has_pin", !h.optString("pin", "").isEmpty());
                safe.put("default_host", h.optBoolean("default_host", false));
                safe.put("recent_apps", h.optJSONArray("recent_apps") == null ? new JSONArray() : h.optJSONArray("recent_apps"));
                safe.put("last_connected_ms", h.optLong("last_connected_ms", 0L));
                safe.put("last_link", h.optString("last_link", ""));
                safe.put("last_rtt_ms", h.optInt("last_rtt_ms", 0));
                safe.put("updated_ms", h.optLong("updated_ms", 0L));
                out.put(safe);
            } catch (Throwable ignored) { }
        }
        return out;
    }

    private static boolean shareOne(JSONArray a, JSONArray b) {
        for (int i = 0; b != null && i < b.length(); i++) if (containsStr(a, b.optString(i, ""))) return true;
        return false;
    }

    private static boolean containsStr(JSONArray arr, String value) {
        for (int i = 0; i < arr.length(); i++) {
            if (value.equals(arr.optString(i, ""))) return true;
        }
        return false;
    }
}
