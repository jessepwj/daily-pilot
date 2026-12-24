"""Which window of the computer the phone shows while it is controlled as a whole (PcWindowPick.java), with plain Java."""

import subprocess

import pytest
from test_rec_clock import ROOT, jdk

SRC = ROOT / "apps/android-companion/src/app/dailypilot/companion"


def test_what_is_shown_is_chosen_once(tmp_path):
    javac, java = jdk("javac"), jdk("java")
    if not javac or not java or subprocess.run([javac, "-version"], capture_output=True).returncode:
        pytest.skip("needs a JDK")
    done = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(SRC / "PcWindowPick.java"), str(ROOT / "tests/java/PickTest.java")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr
    ran = subprocess.run([java, "-cp", str(tmp_path), "app.dailypilot.companion.PickTest"], capture_output=True, text=True, encoding="utf-8")
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.count("ok ") == 20, ran.stdout


def test_a_computer_that_cannot_be_found_is_not_a_wrong_password(tmp_path):
    """The network was away for 17 seconds: "wrong password", and nobody tried again."""
    javac, java = jdk("javac"), jdk("java")
    if not javac or not java or subprocess.run([javac, "-version"], capture_output=True).returncode:
        pytest.skip("needs a JDK")
    done = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(SRC / "PcRefused.java"), str(ROOT / "tests/java/RefusedTest.java")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr
    ran = subprocess.run([java, "-cp", str(tmp_path), "app.dailypilot.companion.RefusedTest"], capture_output=True, text=True, encoding="utf-8")
    assert ran.returncode == 0 and ran.stdout.count("ok ") == 11, ran.stdout + ran.stderr


def test_a_chosen_window_is_no_longer_asked_for():
    """The flag "the desktop has been asked for" was set again by the choice itself: 170 choices a second, for ever."""
    code = (SRC / "PcRemoteEngine.java").read_text(encoding="utf-8")
    choose = code.split("    void selectWindow(int windowId) {", 1)[1].split("\n    }\n", 1)[0]
    assert "pendingFullDesktop = false;" in choose and "pendingFullDesktop = (" not in choose


def test_a_window_is_asked_for_with_the_name_of_its_app():
    """After the line had broken off it was asked for by its number alone; the computer sends no picture for that."""
    assert 'openRemoteApp("' not in (SRC / "PcRemoteEngine.java").read_text(encoding="utf-8")
