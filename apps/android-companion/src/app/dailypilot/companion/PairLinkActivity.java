package app.dailypilot.companion;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

/**
 * Where a {@code dailypilot://c#…} link from a browser comes in. It shows nothing: the「电脑」page asks first, since any web
 * page can open such a link. On its own so that the page already open is used and not a second one put on top of it.
 */
public class PairLinkActivity extends Activity {
    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        String link = getIntent() == null ? null : getIntent().getDataString();
        if (link != null && link.length() < 2000 && b == null) {
            startActivity(new Intent(this, MainActivity.class).putExtra("tab", "pc").putExtra("pair_link", link)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP));
        }
        finish();
    }
}
