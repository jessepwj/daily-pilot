package app.dailypilot.companion;

import java.io.ByteArrayOutputStream;
import java.util.Calendar;

/** 青橙无线（QC/Oudmon）眼镜蓝牙帧：BC + 动作 + 长度(2,LE) + CRC16-MODBUS(2,LE) + 负载。 */
final class Proto {
    static final int ACT_SYNC_TIME = 0x40, ACT_CONTROL = 0x41, ACT_BATTERY = 0x42, ACT_DEVINFO = 0x43,
            ACT_HEARTBEAT = 0x45, ACT_VOLUME = 0x51, ACT_SPEAK = 0x52, ACT_REPORT = 0x73;

    static int crc16(byte[] b) {
        int c = 0xFFFF;
        for (byte x : b) {
            c ^= (x & 0xFF);
            for (int i = 0; i < 8; i++) c = (c & 1) != 0 ? (c >>> 1) ^ 0xA001 : c >>> 1;
        }
        return c & 0xFFFF;
    }

    static byte[] frame(int act, byte[] payload) {
        byte[] f = new byte[6 + (payload == null ? 0 : payload.length)];
        f[0] = (byte) 0xBC;
        f[1] = (byte) act;
        if (payload == null || payload.length == 0) {
            f[4] = (byte) 0xFF;
            f[5] = (byte) 0xFF;
            return f;
        }
        f[2] = (byte) (payload.length & 0xFF);
        f[3] = (byte) ((payload.length >> 8) & 0xFF);
        int c = crc16(payload);
        f[4] = (byte) (c & 0xFF);
        f[5] = (byte) ((c >> 8) & 0xFF);
        System.arraycopy(payload, 0, f, 6, payload.length);
        return f;
    }

    private static byte bcd(int n) { return (byte) (((n / 10) << 4) | (n % 10)); }

    /** 年%2000、月、日、时、分、秒（BCD）+ 语言（zh_CN=0），同 SDK 的 SyncTime。 */
    static byte[] timePayload(Calendar c) {
        return new byte[]{bcd(c.get(Calendar.YEAR) % 2000), bcd(c.get(Calendar.MONTH) + 1), bcd(c.get(Calendar.DAY_OF_MONTH)),
                bcd(c.get(Calendar.HOUR_OF_DAY)), bcd(c.get(Calendar.MINUTE)), bcd(c.get(Calendar.SECOND)), 0};
    }

    static String hex(byte[] b) {
        if (b == null) return "null";
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("%02x", x & 0xFF));
        return s.toString();
    }

    interface Sink { void onFrame(int act, byte[] payload); }

    /** 回包可能被拆成多个蓝牙包，累积后按帧切开。 */
    static final class Parser {
        private byte[] buf = new byte[0];

        synchronized void feed(byte[] d, Sink sink) {
            ByteArrayOutputStream o = new ByteArrayOutputStream();
            o.write(buf, 0, buf.length);
            o.write(d, 0, d.length);
            buf = o.toByteArray();
            while (true) {
                int i = 0;
                while (i < buf.length && (buf[i] & 0xFF) != 0xBC) i++;
                if (i > 0) buf = java.util.Arrays.copyOfRange(buf, i, buf.length);
                if (buf.length < 6) return;
                int n = (buf[2] & 0xFF) | ((buf[3] & 0xFF) << 8);
                if (buf.length < 6 + n) return;
                int act = buf[1] & 0xFF;
                byte[] p = java.util.Arrays.copyOfRange(buf, 6, 6 + n);
                buf = java.util.Arrays.copyOfRange(buf, 6 + n, buf.length);
                sink.onFrame(act, p);
            }
        }

        synchronized void reset() { buf = new byte[0]; }
    }
}
