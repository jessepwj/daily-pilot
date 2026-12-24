"""The remote desktop library in the App: our own build of it, made once per OpenUU version (scripts/build_openuu_android.sh)."""

from __future__ import annotations

import hashlib
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import build_android  # noqa: E402

BRIDGE = ROOT / "apps/android-companion/src/ren/onekb/openuu/OpenUUNativeBridge.java"


def library() -> bytes:
    with zipfile.ZipFile(ROOT / "prebuilt" / "daily-pilot-companion.apk") as zf:
        assert [n for n in zf.namelist() if n.endswith(".so")] == [f"lib/arm64-v8a/{build_android.OPENUU_SO}"]
        return zf.read(f"lib/arm64-v8a/{build_android.OPENUU_SO}")


def test_a_package_can_be_built_with_the_library_of_the_one_in_the_repository(tmp_path: Path, monkeypatch) -> None:
    """Nothing is downloaded and nothing compiled for it."""
    assert hashlib.sha256(library()).hexdigest() == build_android.OPENUU_SO_SHA256
    monkeypatch.setattr(build_android, "_download_verified", lambda url, dest, sha: (_ for _ in ()).throw(AssertionError(url)))
    jar = tmp_path / "third_party/openuu/libs/rustls-platform-verifier-0.2.0.jar"
    jar.parent.mkdir(parents=True)
    jar.write_bytes(b"")
    so = tmp_path / "third_party/openuu/jniLibs/arm64-v8a" / build_android.OPENUU_SO
    so.parent.mkdir(parents=True)
    so.write_bytes(b"the one of an older version")
    assert build_android.ensure_openuu_deps(tmp_path) == ([so], jar) and so.read_bytes() == library()


def test_it_has_every_call_the_app_knows() -> None:
    """One that is missing is only noticed when a finger asks for it. Build the library again, then, with the call in it."""
    names = re.findall(r"public static native \w+ (native\w+)\(", BRIDGE.read_text(encoding="utf-8"))
    data = library()
    assert len(names) == 35
    assert [n for n in names if b"\0Java_ren_onekb_openuu_OpenUUNativeBridge_" + n.encode() + b"\0" not in data] == []


def test_it_names_no_folder_of_the_computer_it_was_built_on() -> None:
    assert re.findall(rb"/(?:Users|home)/[\w.-]+", library()) == []
