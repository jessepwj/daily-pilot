package pl.fastdev;

// Short-lived screenshot + input helper, started on demand over adb and exiting after an idle period.
// Wire format (length-prefixed frames) and the VirtualDisplay screenshot path are adapted from Handsets (MIT).
// Unlike the upstream daemon: first frame must be the auth token, only a fixed verb list is served,
// it binds loopback only, and it quits by itself when idle.

import java.lang.reflect.Method;

public final class Main {
    public static void main(String[] args) {
        int port = 0, idle = 180;
        String token = "";
        for (String a : args) {
            if (a.startsWith("--port=")) port = Integer.parseInt(a.substring(7));
            else if (a.startsWith("--token=")) token = a.substring(8);
            else if (a.startsWith("--idle=")) idle = Integer.parseInt(a.substring(7));
        }
        if (port <= 0 || token.length() < 16) {
            System.err.println("usage: --port=N --token=<16+ chars> [--idle=SEC]");
            System.exit(64);
        }
        try {
            try {
                Class<?> vm = Class.forName("dalvik.system.VMRuntime");
                Object rt = vm.getDeclaredMethod("getRuntime").invoke(null);
                Method m = vm.getDeclaredMethod("setHiddenApiExemptions", String[].class);
                m.invoke(rt, (Object) new String[]{"L"});
            } catch (Throwable t) {
                System.err.println("warn: hidden-api exemption failed: " + t);
            }
            if (android.os.Looper.getMainLooper() == null) android.os.Looper.prepareMainLooper();
            Input input = new Input();
            Screenshot shot = new Screenshot();
            new Server(shot, input, port, token, idle).serve();
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(2);
        }
    }
}
