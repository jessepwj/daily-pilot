"""Sending a message with a picture again after its page was closed (PickedPics.java, plain Java, runs without a phone)."""
import subprocess

import pytest
from test_rec_clock import ROOT, jdk

SRC = ROOT / "apps/android-companion/src/app/dailypilot/companion"


def test_a_picked_picture_is_found_by_its_id(tmp_path):
    javac, java = jdk("javac"), jdk("java")
    if not javac or not java or subprocess.run([javac, "-version"], capture_output=True).returncode:
        pytest.skip("needs a JDK")
    out = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(SRC / "PickedPics.java"), str(ROOT / "tests/java/PickedPicsTest.java")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert out.returncode == 0, out.stderr
    out = subprocess.run([java, "-cp", str(tmp_path), "app.dailypilot.companion.PickedPicsTest"], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0 and out.stdout.count("ok ") == 5 and "FAIL" not in out.stdout, out.stdout + out.stderr


def test_the_picture_outlives_the_offer_to_send_it_again():
    """The page offers an unsent message for 24 hours; the phone may not throw its picture away before that."""
    import re
    hours = int(re.search(r"currentTimeMillis\(\) - (\d+)L \* 3600_000L", (SRC / "PcTabView.java").read_text(encoding="utf-8")).group(1))
    page = (ROOT / "apps/android-companion/assets/ui/pc.html").read_text(encoding="utf-8")
    offered = int(re.search(r"Date\.now\(\) - \(o\.ts_ms \|\| 0\) >= (\d+)", page).group(1)) / 3_600_000
    assert hours > offered
