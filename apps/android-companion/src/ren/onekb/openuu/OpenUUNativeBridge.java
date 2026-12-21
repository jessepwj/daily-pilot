package ren.onekb.openuu;

import android.content.Context;
import java.io.File;

/**
 * Native JNI contract matching {@code onekb/OpenUU v0.12.3} ({@code libopenuu_jni.so}).
 *
 * Package, class name, method names and parameter types MUST remain identical to
 * {@code Java_ren_onekb_openuu_OpenUUNativeBridge_*}.
 *
 * Loaded lazily via {@link #ensureLoaded()} so AI Mirror users never pay the ~32 MB native
 * library RAM cost until full-screen remote desktop or LAN OpenUU discovery is actually requested.
 */
public final class OpenUUNativeBridge {
    private static volatile boolean loaded = false;
    private static volatile boolean attempted = false;
    private static volatile String loadErr = "";

    private OpenUUNativeBridge() { }

    public static synchronized boolean ensureLoaded() {
        if (loaded) return true;
        if (attempted) return false;
        attempted = true;
        try {
            System.loadLibrary("openuu_jni");
            loaded = true;
            loadErr = "";
            return true;
        } catch (Throwable t) {
            loadErr = t.getClass().getSimpleName() + ": " + (t.getMessage() == null ? "" : t.getMessage());
            return false;
        }
    }

    public static boolean isLoaded() {
        return loaded;
    }

    public static boolean isAvailable(Context ctx) {
        if (loaded) return true;
        if (ctx == null) return false;
        try {
            String dir = ctx.getApplicationInfo().nativeLibraryDir;
            return dir != null && new File(dir, "libopenuu_jni.so").isFile();
        } catch (Throwable t) {
            return false;
        }
    }

    public static String loadError() {
        return loadErr;
    }

    public static native int nativeInitAndroidContext(Context context);

    public static native int nativeSetAppDirs(String configDir, String cacheDir);

    public static native long nativeCreateRuntime(String deviceName, NativeCallbackListener listener);

    public static native void nativeDestroyRuntime(long handle);

    public static native int nativeStartDiscovery(long handle);

    public static native String nativeListPeersJson(long handle);

    public static native int nativeConnectSmart(long handle, String target, int defaultPort, String pin);

    public static native int nativeConnectClient(long handle, String hostIp, int port, String pin);

    public static native void nativeDisconnect(long handle);

    public static native void nativeNotifyNetworkChange(long handle);

    public static native String nativeGetIdentityJson(long handle);

    public static native int nativeSetTailscaleMode(int mode);

    public static native int nativeSetWanConfigJson(long handle, String wanJson);

    public static native int nativeRemoveTrustedPeer(long handle, String deviceId);

    public static native int nativeProbeDevicesOnline(long handle, String queriesJson);

    public static native int nativeRequestAppList(long handle);

    public static native int nativeRequestAppListEx(long handle, boolean includeInstalled);

    public static native int nativeSendMobileViewport(
            long handle,
            boolean enabled,
            float canvasWidthPt,
            float canvasHeightPt,
            float devicePixelRatio,
            int preferredBaseWidth,
            String deviceKind,
            int targetWindowId,
            int fontZoomDelta,
            boolean hasDefaultZoomOverride,
            int defaultZoomSteps,
            int heightOverflowPolicy,
            boolean deferRestoreUntilDisconnect,
            boolean hasDisconnectGraceOverride,
            int disconnectGraceSecs,
            boolean forceRestoreAll
    );

    public static native int nativeSendAppAction(
            long handle,
            int action,
            String bundleId,
            int pid,
            int windowId
    );

    public static native int nativeSendHostScreenPowerReq(long handle, boolean screenOff);

    public static native int nativeSendHostScreenPowerState(
            long handle,
            boolean supported,
            boolean allowedByHost,
            boolean physicalLan,
            boolean screenOffActive,
            String statusHint
    );

    public static native int nativeStartRemoteSession(long handle, String bundleId, int windowId);

    public static native int nativeStopRemoteSession(long handle, int windowId);

    public static native int nativeSendMouseEvent(
            long handle,
            int windowId,
            float x,
            float y,
            int eventType,
            int button,
            int clickCount,
            int modifiers
    );

    public static native int nativeSendScrollEvent(
            long handle,
            int windowId,
            float x,
            float y,
            float deltaX,
            float deltaY,
            boolean isContinuous,
            int modifiers
    );

    public static native int nativeSendScrollEventPhased(
            long handle,
            int windowId,
            float x,
            float y,
            float deltaX,
            float deltaY,
            boolean isContinuous,
            int modifiers,
            int scrollPhase,
            int momentumPhase
    );

    public static native int nativeSendKeyEvent(
            long handle,
            int windowId,
            int keyCode,
            boolean isDown,
            boolean isRepeat,
            int modifiers
    );

    public static native int nativeSendTextCommit(long handle, int windowId, String utf8Text);

    public static native int nativeRequestKeyframe(long handle, int windowId);

    public static native int nativeSendAudioControl(long handle, boolean enabled, boolean muteHost);

    public static native int nativeSendStreamQuality(
            long handle,
            int qualityMode,
            int maxLongEdge,
            int maxFps,
            int maxBitrateKbps,
            boolean preferHevc,
            boolean hevcUnsupported
    );

    public static native int nativeSendResizeWindow(long handle, int windowId, float width, float height);

    public static native int nativeSendClipboardText(long handle, String contentHash, String utf8Text);

    public static native int nativeSendClipboardImage(long handle, String contentHash, String mimeType, byte[] imageData);

    public static native int nativeSendFileBlob(
            long handle,
            int windowId,
            float x,
            float y,
            String blobId,
            String filename,
            String localPath
    );

    public static native String nativeGenerateAccessCode(boolean strongAlphanumeric);

    public static native String nativeStartHost(long handle, int bindPort, String preferredPin);

    public static native void nativeStopHost(long handle);

    public static native int nativeSendAppListJson(long handle, String appsJson);

    public static native int nativeSendWindowTopologyJson(long handle, String windowsJson);

    public static native int nativeSendVideoFrame(
            long handle,
            int codec,
            int flags,
            int windowId,
            long timestampUs,
            int width,
            int height,
            byte[] data,
            int dataLen
    );

    public static native int nativeSendAudioFrame(
            long handle,
            int codec,
            int flags,
            int channels,
            int sampleRate,
            long timestampUs,
            byte[] data,
            int dataLen
    );

    public static native int nativeSendNotification(
            long handle,
            String appBundleId,
            String title,
            String subtitle,
            String body,
            long timestampMs
    );

    public static native String nativeAdbPairJson(String host, int pairingPort, String pairingCode);

    public static native String nativeAdbExecShellJson(String host, int connectPort, String shellCmd);
}
