package pl.fastdev;

// Tap / swipe / key injection through the hidden InputManager.injectInputEvent
// (shell UID holds INJECT_EVENTS). No UiAutomation connection, so it does not
// compete with other tools for the single UiAutomation slot.
// Gesture shape (toolType finger, pressure 1, 16 ms tap hold) follows Handsets (MIT) Input.java.

import android.hardware.input.InputManager;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import android.view.MotionEvent;

import java.lang.reflect.Method;

final class Input {
    private final Object im;
    private final Method inject;

    Input() throws Exception {
        Object g = null;
        Method m = null;
        try {   // Android 14+: InputManagerGlobal; InputManager.getInstance() is gone from newer builds
            Class<?> c = Class.forName("android.hardware.input.InputManagerGlobal");
            Method gi = c.getDeclaredMethod("getInstance");
            gi.setAccessible(true);
            g = gi.invoke(null);
            m = c.getDeclaredMethod("injectInputEvent", InputEvent.class, int.class);
        } catch (Throwable t) {
            Method gi = InputManager.class.getDeclaredMethod("getInstance");
            gi.setAccessible(true);
            g = gi.invoke(null);
            m = InputManager.class.getDeclaredMethod("injectInputEvent", InputEvent.class, int.class);
        }
        m.setAccessible(true);
        im = g;
        inject = m;
    }

    private void send(InputEvent ev) throws Exception {
        Object ok = inject.invoke(im, ev, 1 /* INJECT_INPUT_EVENT_MODE_WAIT_FOR_RESULT */);
        if (ok instanceof Boolean && !((Boolean) ok)) throw new IllegalStateException("inject-rejected");
    }

    void tap(int x, int y) throws Exception {
        long t = SystemClock.uptimeMillis();
        motion(t, t, MotionEvent.ACTION_DOWN, x, y);
        try { Thread.sleep(16); } catch (InterruptedException ignored) {}
        motion(t, SystemClock.uptimeMillis(), MotionEvent.ACTION_UP, x, y);
    }

    void swipe(int x1, int y1, int x2, int y2, int durMs) throws Exception {
        if (durMs <= 0) durMs = 300;
        int steps = Math.max(2, durMs / 16);
        long t0 = SystemClock.uptimeMillis();
        motion(t0, t0, MotionEvent.ACTION_DOWN, x1, y1);
        for (int i = 1; i <= steps; i++) {
            long when = t0 + (long) i * durMs / steps;
            float f = (float) i / (float) steps;
            long delta = when - SystemClock.uptimeMillis();
            if (delta > 0) { try { Thread.sleep(delta); } catch (InterruptedException ignored) {} }
            motion(t0, when, MotionEvent.ACTION_MOVE, Math.round(x1 + (x2 - x1) * f), Math.round(y1 + (y2 - y1) * f));
        }
        motion(t0, t0 + durMs, MotionEvent.ACTION_UP, x2, y2);
    }

    void key(int code) throws Exception {
        long t = SystemClock.uptimeMillis();
        key(t, t, KeyEvent.ACTION_DOWN, code);
        key(t, t + 1, KeyEvent.ACTION_UP, code);
    }

    static int code(String raw) {
        String n = raw.trim().toUpperCase(java.util.Locale.ROOT);
        switch (n) {
            case "BACK": return KeyEvent.KEYCODE_BACK;
            case "HOME": return KeyEvent.KEYCODE_HOME;
            case "RECENTS": case "APP_SWITCH": return KeyEvent.KEYCODE_APP_SWITCH;
            case "ENTER": return KeyEvent.KEYCODE_ENTER;
            case "MENU": return KeyEvent.KEYCODE_MENU;
            case "DEL": case "BACKSPACE": return KeyEvent.KEYCODE_DEL;
            default: throw new IllegalArgumentException("unknown key " + raw);
        }
    }

    private void motion(long downTime, long eventTime, int action, int x, int y) throws Exception {
        MotionEvent.PointerProperties pp = new MotionEvent.PointerProperties();
        pp.id = 0;
        pp.toolType = MotionEvent.TOOL_TYPE_FINGER;
        MotionEvent.PointerCoords pc = new MotionEvent.PointerCoords();
        pc.x = x; pc.y = y; pc.pressure = 1.0f; pc.size = 1.0f;
        MotionEvent ev = MotionEvent.obtain(downTime, eventTime, action, 1,
                new MotionEvent.PointerProperties[]{pp}, new MotionEvent.PointerCoords[]{pc},
                0, 0, 1.0f, 1.0f, 0, 0, InputDevice.SOURCE_TOUCHSCREEN, 0);
        try { send(ev); } finally { ev.recycle(); }
    }

    private void key(long downTime, long eventTime, int action, int code) throws Exception {
        send(new KeyEvent(downTime, eventTime, action, code, 0, 0, KeyCharacterMap.VIRTUAL_KEYBOARD, 0,
                KeyEvent.FLAG_FROM_SYSTEM, InputDevice.SOURCE_KEYBOARD));
    }
}
