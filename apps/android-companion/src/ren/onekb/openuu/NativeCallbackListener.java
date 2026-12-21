package ren.onekb.openuu;

/**
 * Callback interface invoked from native {@code libopenuu_jni.so} daemon threads.
 * Method names and signatures must stay strictly aligned with OpenUU {@code openuu_jni.cpp}.
 */
public interface NativeCallbackListener {
    void onControl(String json);

    void onVideo(
            int codec,
            int flags,
            int windowId,
            long timestampUs,
            int width,
            int height,
            byte[] data
    );

    void onAudio(
            int codec,
            int flags,
            int channels,
            int sampleRate,
            long timestampUs,
            byte[] data
    );

    void onStatus(String msg);

    void onProbeResult(String json);
}
