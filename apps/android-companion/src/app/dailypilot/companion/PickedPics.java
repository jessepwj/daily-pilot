package app.dailypilot.companion;

import java.io.File;

/** Pictures chosen for a message, waiting in a folder as "<id>.jpg" until they are on the computer. */
final class PickedPics {
    private PickedPics() { }

    /** The file of this id, or null. Only an id this app makes itself counts: it comes back from the web page. */
    static File find(File dir, String id) {
        if (dir == null || id == null || !id.matches("[0-9a-f]{12}")) return null;
        File f = new File(dir, id + ".jpg");
        return f.isFile() ? f : null;
    }
}
