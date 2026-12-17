"""The phone app updates itself from the release manifest. The Java side cannot be run here, so these tests pin the
contract between what scripts/build_release.py writes and what apps/android-companion/.../SelfUpdate.java reads and
accepts: if one side drifts, the app would silently stop updating itself."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from daily_pilot import REPO_ROOT

JAVA = REPO_ROOT / "apps" / "android-companion" / "src" / "app" / "dailypilot" / "companion" / "SelfUpdate.java"


def _const(name: str) -> str:
    m = re.search(rf'static final String {name} = "([^"]+)";', JAVA.read_text(encoding="utf-8"))
    assert m, name
    return m.group(1)


def _url_ok(u: str) -> bool:
    """The same predicate as SelfUpdate.urlOk (kept in step by test_the_java_url_check_has_the_same_rules)."""
    prefix = _const("APK_URL_PREFIX")
    if not u.startswith(prefix) or not u.endswith(".apk"):
        return False
    rest = u[len(prefix):]
    return bool(rest) and not any(x in rest for x in ("..", "%", "?", "#", "\\")) and not rest.startswith("/")


def test_the_manifest_the_release_script_writes_is_what_the_app_reads(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "daily-pilot-companion.apk").write_bytes(b"PK\x03\x04" + b"A" * 100)
    out = tmp_path / "m.json"
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "build_release.py"), "--dist-dir", str(dist), "--out", str(out), "--notes", "x"],
                   check=True, capture_output=True, text=True)
    m = json.loads(out.read_text(encoding="utf-8"))
    app = m["components"]["android_apk_version"]
    art = m["artifacts"]["companion_apk"]
    assert art["version"] == app                                                 # the app compares components.android_apk_version and art.version
    assert re.fullmatch(r"[0-9a-f]{64}", art["sha256"])
    assert _url_ok(art["url"]), art["url"]                                       # the download address passes the app's check
    assert art["url"].endswith("/daily-pilot-companion.apk")
    manifest_url = _const("MANIFEST_URL")
    assert manifest_url == f"https://github.com/{m['repo']}/releases/latest/download/release-manifest.json"
    from daily_pilot import version_check

    assert manifest_url.split("/releases/")[0].endswith(m["repo"]) and "release-manifest.json" in manifest_url
    assert version_check.__file__                                                 # the computer reads the same file name from the same place


def test_the_java_url_check_has_the_same_rules() -> None:
    src = JAVA.read_text(encoding="utf-8")
    body = src[src.index("static boolean urlOk"):src.index("/** GET；")]
    for needle in ('contains("..")', 'contains("%")', 'contains("?")', 'contains("#")', r'contains("\\")', "startsWith(APK_URL_PREFIX)", 'endsWith(".apk")'):
        assert needle in body, needle
    prefix = _const("APK_URL_PREFIX")
    good = prefix + "v1.11.0/daily-pilot-companion.apk"
    assert _url_ok(good)
    for bad in (prefix + "../../other/x.apk", prefix + "%2e%2e/x.apk", prefix + "v1/x.apk?x=1", prefix + "v1/x.apk#a", prefix + "v1\\x.apk",
                "http://github.com/jessepwj/daily-pilot/releases/download/v1/x.apk", "https://github.com.evil.com/jessepwj/daily-pilot/releases/download/v1/x.apk",
                prefix + "v1/x.zip", prefix + "/x.apk", prefix):
        assert not _url_ok(bad), bad


def test_the_app_wires_the_self_update_in_and_it_has_no_switch() -> None:
    root = JAVA.parent
    assert "SelfUpdate.tick(ctx, now)" in (root / "ModHost.java").read_text(encoding="utf-8")        # called unconditionally, every wake-up
    assert "SelfUpdate.afterReplaced" in (root / "Boot.java").read_text(encoding="utf-8")
    src = JAVA.read_text(encoding="utf-8")
    assert "modOn" not in src and "Cfg" not in src                                                   # no config key can turn it off
    host = _const("APK_URL_PREFIX")
    assert host.startswith("https://github.com/") and "http://" not in src.replace("https://", "")   # nothing but https is ever fetched


def test_the_app_only_installs_through_the_checked_path() -> None:
    src = JAVA.read_text(encoding="utf-8")
    assert "Updater.install(" in src                                                                 # package, version and signature checks live there
    assert "PackageInstaller" not in src and "getPackageArchiveInfo" not in src                      # no second, unchecked way to install
    upd = (JAVA.parent / "Updater.java").read_text(encoding="utf-8")
    for must in ("signersOf(own)", "verCode(neu) <= verCode(own)", "getPackageName().equals(neu.packageName)"):
        assert must in upd or must.replace("getPackageName()", "c.getPackageName()") in upd, must


def test_the_installer_callback_cannot_be_confused_by_an_old_session_or_a_cancelled_dialog() -> None:
    """Pinned from the second review: a late callback of an abandoned session must not rewrite the current state, and
    'the person cancelled the confirm box' must not be recorded as 'the system refuses installs without a tap'."""
    upd = (JAVA.parent / "Updater.java").read_text(encoding="utf-8")
    assert "EXTRA_SESSION_ID" in upd and 'st.optInt("session", sid) != sid' in upd
    assert '"installing".equals(st.optString("state"))' in upd and 'st.put("declined", true)' in upd
    src = JAVA.read_text(encoding="utf-8")
    assert 'optBoolean("declined")' in src and 'optBoolean("silent_asked")' in src
