"""The all-day recorder keeps its files on the wall clock (RecClock.java, plain Java, so it runs here without a phone)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CLOCK = ROOT / "apps/android-companion/src/app/dailypilot/companion/RecClock.java"


def jdk(name):
    home = os.environ.get("JAVA_HOME")
    for p in ([Path(home) / "bin" / name, Path(home) / "bin" / f"{name}.exe"] if home else []):
        if p.is_file():
            return str(p)
    return shutil.which(name)


def test_lost_sound_is_made_up_for(tmp_path):
    javac, java = jdk("javac"), jdk("java")
    if not javac or not java or subprocess.run([javac, "-version"], capture_output=True).returncode:
        pytest.skip("needs a JDK")
    out = subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(CLOCK), str(ROOT / "tests/java/RecClockTest.java")],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert out.returncode == 0, out.stderr
    out = subprocess.run([java, "-cp", str(tmp_path), "app.dailypilot.companion.RecClockTest"], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0 and "FAIL" not in out.stdout, out.stdout + out.stderr
