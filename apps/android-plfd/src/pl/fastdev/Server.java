package pl.fastdev;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

final class Server {
    private static final int MAX_CMD = 256;
    private final Screenshot shot;
    private final Input input;
    private final int port, idleSec;
    private final byte[] token;
    private volatile long last = System.nanoTime();
    private volatile long lastShot = 0;
    private static final long MIRROR_IDLE_S = 8;

    Server(Screenshot shot, Input input, int port, String token, int idleSec) {
        this.shot = shot; this.input = input; this.port = port;
        this.token = token.getBytes(StandardCharsets.UTF_8); this.idleSec = idleSec;
    }

    void serve() throws IOException {
        ServerSocket ss = new ServerSocket(port, 4, InetAddress.getByName("127.0.0.1"));
        ss.setReuseAddress(true);
        Thread wd = new Thread(new Runnable() {
            @Override public void run() {
                while (true) {
                    try { Thread.sleep(2000); } catch (InterruptedException ignored) {}
                    if (lastShot != 0 && (System.nanoTime() - lastShot) / 1_000_000_000L >= MIRROR_IDLE_S) {
                        lastShot = 0;
                        shot.releaseMirrors();   // 8 秒没人要截图就关镜像，不再合成画面
                    }
                    if ((System.nanoTime() - last) / 1_000_000_000L >= idleSec) {
                        System.out.println("plfd idle exit");
                        System.exit(0);
                    }
                }
            }
        }, "plfd-idle");
        wd.setDaemon(true);
        wd.start();
        System.out.println("plfd ready " + shot.sourceSize().x + "x" + shot.sourceSize().y + " port=" + port);
        while (true) {
            final Socket s = ss.accept();
            Thread t = new Thread(new Runnable() { @Override public void run() { handle(s); } }, "plfd-conn");
            t.setDaemon(true);
            t.start();
        }
    }

    private static void write(DataOutputStream out, byte[] b) throws IOException {
        out.writeInt(b.length);
        out.write(b);
        out.flush();
    }

    private static byte[] err(String m) { return ("ERR:" + m).getBytes(StandardCharsets.UTF_8); }

    private byte[] readFrame(DataInputStream in) throws IOException {
        int len = in.readInt();
        if (len <= 0 || len > MAX_CMD) return null;
        byte[] b = new byte[len];
        in.readFully(b);
        return b;
    }

    private void handle(Socket s) {
        try {
            s.setTcpNoDelay(true);
            s.setSoTimeout(10000);
            DataInputStream in = new DataInputStream(s.getInputStream());
            DataOutputStream out = new DataOutputStream(s.getOutputStream());
            byte[] first = readFrame(in);
            if (first == null || !MessageDigest.isEqual(first, token)) return;   // silent close on bad token
            write(out, "ok".getBytes(StandardCharsets.UTF_8));
            s.setSoTimeout(0);
            while (!s.isClosed()) {
                byte[] buf;
                try { buf = readFrame(in); } catch (IOException eof) { break; }
                if (buf == null) break;
                last = System.nanoTime();
                String cmd = new String(buf, StandardCharsets.UTF_8).trim();
                write(out, dispatch(cmd));
                last = System.nanoTime();
            }
        } catch (Throwable ignored) {
        } finally {
            try { s.close(); } catch (IOException ignored) {}
        }
    }

    private static int num(String[] p, String key, int def) {
        for (String x : p) if (x.startsWith(key + "=")) return Integer.parseInt(x.substring(key.length() + 1));
        return def;
    }

    private static String str(String[] p, String key, String def) {
        for (String x : p) if (x.startsWith(key + "=")) return x.substring(key.length() + 1);
        return def;
    }

    private byte[] dispatch(String cmd) {
        String[] p = cmd.split("\\s+");
        try {
            switch (p[0]) {
                case "ping": return "pong".getBytes(StandardCharsets.UTF_8);
                case "info": return (shot.sourceSize().x + " " + shot.sourceSize().y).getBytes(StandardCharsets.UTF_8);
                case "screenshot": {
                    Screenshot.CaptureArgs a = new Screenshot.CaptureArgs();
                    a.quality = num(p, "q", 90);
                    a.longEdge = num(p, "size", 0);
                    a.max = num(p, "max", 0) == 1;
                    a.format = str(p, "fmt", "jpeg");
                    if (!a.format.equals("jpeg") && !a.format.equals("png")) return err("fmt");
                    byte[] b = shot.capture(a);
                    lastShot = System.nanoTime();
                    return b;
                }
                case "warm": {
                    Screenshot.CaptureArgs a = new Screenshot.CaptureArgs();
                    a.max = true;
                    shot.warm(a);
                    lastShot = System.nanoTime();
                    return "ok".getBytes(StandardCharsets.UTF_8);
                }
                case "tap": {
                    int x = num(p, "x", -1), y = num(p, "y", -1);
                    if (x < 0 || y < 0 || x >= shot.sourceSize().x || y >= shot.sourceSize().y) return err("off-screen");
                    long sq = shot.seqNative();    // 点之前的帧号：之后「有没有新画面」都以它为准
                    input.tap(x, y);
                    lastShot = System.nanoTime();
                    return ("ok " + sq).getBytes(StandardCharsets.UTF_8);
                }
                case "swipe": {
                    long sq = shot.seqNative();
                    input.swipe(num(p, "x1", 0), num(p, "y1", 0), num(p, "x2", 0), num(p, "y2", 0), num(p, "dur", 300));
                    lastShot = System.nanoTime();
                    return ("ok " + sq).getBytes(StandardCharsets.UTF_8);
                }
                case "key": {
                    if (p.length < 2) return err("key");
                    long sq = shot.seqNative();
                    input.key(Input.code(p[1]));
                    lastShot = System.nanoTime();
                    return ("ok " + sq).getBytes(StandardCharsets.UTF_8);
                }
                case "shot2": {      // 8 字节帧号 + JPEG
                    Screenshot.CaptureArgs a = new Screenshot.CaptureArgs();
                    a.quality = num(p, "q", 90);
                    a.max = num(p, "max", 1) == 1;
                    a.longEdge = num(p, "size", 0);
                    a.format = "jpeg";
                    Screenshot.Result r = shot.capture2(a);
                    lastShot = System.nanoTime();
                    if (r.seq < 0) return r.data;
                    byte[] out = new byte[8 + r.data.length];
                    for (int i = 0; i < 8; i++) out[i] = (byte) (r.seq >>> (56 - 8 * i));
                    System.arraycopy(r.data, 0, out, 8, r.data.length);
                    return out;
                }
                case "seq":
                    return String.valueOf(shot.seqNative()).getBytes(StandardCharsets.UTF_8);
                case "idle": {       // idle seq=N first=MS idle=MS timeout=MS
                    lastShot = System.nanoTime();
                    String r = shot.waitIdle(num(p, "seq", -1), num(p, "first", 700), num(p, "idle", 150), num(p, "timeout", 3000));
                    lastShot = System.nanoTime();
                    return r.getBytes(StandardCharsets.UTF_8);
                }
                case "quit": {
                    new Thread(new Runnable() { @Override public void run() {
                        try { Thread.sleep(50); } catch (InterruptedException ignored) {}
                        System.exit(0);
                    } }).start();
                    return "bye".getBytes(StandardCharsets.UTF_8);
                }
                default: return err("unknown");
            }
        } catch (Throwable t) {
            return err(p[0] + ":" + t.getClass().getSimpleName() + ":" + t.getMessage());
        }
    }
}
