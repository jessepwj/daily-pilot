package app.dailypilot.companion;

import java.io.File;
import java.nio.file.Files;

/** A page opened anew finds the picture of a message that did not go by its id, and nothing outside that folder. */
public final class PickedPicsTest {
    static void check(String what, boolean ok) { System.out.println((ok ? "ok " : "FAIL ") + what); }

    public static void main(String[] a) throws Exception {
        File top = Files.createTempDirectory("pics").toFile(), dir = new File(top, "hub_uploads");
        dir.mkdirs();
        File pic = new File(dir, "0123456789ab.jpg"), other = new File(top, "0123456789ab.jpg"), secret = new File(top, "secret.jpg");
        for (File f : new File[]{pic, other, secret}) Files.write(f.toPath(), new byte[]{1});
        check("found by id", pic.equals(PickedPics.find(dir, "0123456789ab")));
        check("not there", PickedPics.find(dir, "ffffffffffff") == null);
        check("nothing asked", PickedPics.find(dir, null) == null && PickedPics.find(dir, "") == null);
        check("a path is no id", PickedPics.find(dir, "../secret") == null && PickedPics.find(dir, "../0123456789ab") == null);
        check("no folder", PickedPics.find(new File(top, "none"), "0123456789ab") == null && PickedPics.find(null, "0123456789ab") == null);
    }
}
