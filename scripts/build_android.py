#!/usr/bin/env python3
"""Cross-platform pure-Python builder for Daily Pilot Android companion APK and plfd.jar.

Works on Windows, macOS, and Linux (including GitHub Actions) without Gradle or bash/zsh.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def find_sdk(explicit: str | None = None) -> Path:
    candidates = [
        explicit,
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "Library" / "Android" / "sdk"),
        str(Path.home() / "Android" / "Sdk"),
        str(Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk") if os.environ.get("LOCALAPPDATA") else None,
    ]
    for c in candidates:
        if c:
            p = Path(c).expanduser()
            if (p / "build-tools").is_dir() and (p / "platforms").is_dir():
                return p
    raise SystemExit("找不到 Android SDK：请设置 ANDROID_HOME 或传入 --android-sdk")


def find_build_tools(sdk: Path, version: str | None = None) -> Path:
    bt_root = sdk / "build-tools"
    if version:
        p = bt_root / version
        if p.is_dir():
            return p
        raise SystemExit(f"找不到 build-tools/{version}")
    versions = sorted(
        [d for d in bt_root.iterdir() if d.is_dir()],
        key=lambda d: [int(x) if x.isdigit() else 0 for x in d.name.split(".")],
    )
    if not versions:
        raise SystemExit(f"{bt_root} 下没有可用的 build-tools")
    return versions[-1]


def find_tool(bt: Path, name: str) -> str:
    for ext in ("", ".exe", ".bat"):
        p = bt / f"{name}{ext}"
        if p.is_file():
            return str(p)
    raise SystemExit(f"{bt} 中找不到 {name}")


def find_jdk_tool(name: str, java_home: str | None = None) -> str:
    jh = java_home or os.environ.get("JAVA_HOME")
    if jh:
        for ext in ("", ".exe"):
            p = Path(jh).expanduser() / "bin" / f"{name}{ext}"
            if p.is_file():
                return str(p)
    found = shutil.which(name)
    if found:
        return found
    raise SystemExit(f"找不到 {name}：请安装 JDK 11+ 并设置 JAVA_HOME")


def run_cmd(cmd: list[str], env: dict[str, str] | None = None) -> None:
    proc = subprocess.run(cmd, env=env, text=True, capture_output=True)
    if proc.returncode != 0:
        sys.stderr.write(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n")
        if proc.stdout:
            sys.stderr.write(proc.stdout + "\n")
        if proc.stderr:
            sys.stderr.write(proc.stderr + "\n")
        raise SystemExit(proc.returncode)


def ensure_keystore(ks_path: Path, keytool: str) -> tuple[str, str, str]:
    ks_pass = os.environ.get("DP_KS_PASS") or os.environ.get("DAILY_PILOT_KS_PASS") or ""
    key_pass = os.environ.get("DP_KEY_PASS") or os.environ.get("DAILY_PILOT_KEY_PASS") or ks_pass
    alias = os.environ.get("DP_KEY_ALIAS") or os.environ.get("DAILY_PILOT_KEY_ALIAS") or "dailypilot"

    keys_env = ks_path.with_suffix(".env")
    if not ks_pass and keys_env.exists():
        for line in keys_env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                if k == "DP_KS_PASS":
                    ks_pass = v
                elif k == "DP_KEY_PASS":
                    key_pass = v
                elif k == "DP_KEY_ALIAS":
                    alias = v

    if not ks_path.exists():
        ks_path.parent.mkdir(parents=True, exist_ok=True)
        if not ks_pass:
            ks_pass = secrets.token_hex(24)
            key_pass = ks_pass
        env = dict(os.environ, DP_KS_PASS=ks_pass, DP_KEY_PASS=key_pass)
        run_cmd([
            keytool,
            "-genkeypair",
            "-keystore", str(ks_path),
            "-storepass:env", "DP_KS_PASS",
            "-keypass:env", "DP_KEY_PASS",
            "-alias", alias,
            "-keyalg", "RSA",
            "-keysize", "2048",
            "-validity", "36500",
            "-dname", "CN=DailyPilot",
        ], env=env)
        keys_env.write_text(
            f"DP_KS_PASS={ks_pass}\nDP_KEY_PASS={key_pass}\nDP_KEY_ALIAS={alias}\n",
            encoding="utf-8",
        )
        if os.name != "nt":
            os.chmod(ks_path, stat.S_IRUSR | stat.S_IWUSR)
            os.chmod(keys_env, stat.S_IRUSR | stat.S_IWUSR)

    if not ks_pass:
        raise SystemExit(f"签名库 {ks_path} 存在但缺少口令：请设置 DP_KS_PASS 或保留 {keys_env}")
    return ks_pass, key_pass or ks_pass, alias


def version_to_code(version: str) -> int:
    parts = [int(x) for x in re.findall(r"\d+", version)[:3]]
    while len(parts) < 3:
        parts.append(0)
    return parts[0] * 10000 + parts[1] * 100 + parts[2]


# The remote desktop library (OpenUU v0.12.3) is built by scripts/build_openuu_android.sh, once per OpenUU version: that takes minutes and an NDK.
# Every package after that takes it, ready made, out of the App in prebuilt/, which is also where it is kept.
OPENUU_VERSION = "0.12.3"
OPENUU_SO = "libopenuu_jni.so"
OPENUU_SO_SHA256 = "0d78ae05e43ec7c0915c5df0776035d5a77d96704e8e07541306ccacab3aff7c"
RUSTLS_VERIFIER_AAR_NAME = "rustls-platform-verifier-0.2.0.aar"
RUSTLS_VERIFIER_AAR_SHA256 = "aa021794230fbc2f0be355999e2cf67398dd563de066a2e17001ffbd0b69101b"
RUSTLS_VERIFIER_AAR_URL = (
    "https://raw.githubusercontent.com/rustls/rustls-platform-verifier/"
    "maven-archive/android-release-support/maven/org/rustls/rustls-platform-verifier/"
    f"0.2.0/{RUSTLS_VERIFIER_AAR_NAME}"
)


def _download_verified(url: str, dest: Path, expected_sha256: str) -> Path:
    import urllib.request

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest).lower() == expected_sha256.lower():
        return dest
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "daily-pilot-builder"})
    with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as f:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
    actual = sha256_file(tmp).lower()
    if actual != expected_sha256.lower():
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"校验失败 {dest.name}: actual={actual} expected={expected_sha256}")
    tmp.replace(dest)
    return dest


def ensure_openuu_deps(app_dir: Path, explicit_libs_dir: str | None = None, skip: bool = False) -> tuple[list[Path], Path | None]:
    """The native libraries for the App (arm64) and the jar that goes with them."""
    if skip:
        return [], None
    tp_root = app_dir / "third_party" / "openuu"
    if explicit_libs_dir:
        so_files = sorted(Path(explicit_libs_dir).expanduser().glob("*.so"))
        if OPENUU_SO not in [p.name for p in so_files]:
            raise SystemExit(f"{explicit_libs_dir} 里没有 {OPENUU_SO}")
    else:
        so = tp_root / "jniLibs" / "arm64-v8a" / OPENUU_SO
        if not so.is_file() or sha256_file(so) != OPENUU_SO_SHA256:
            with zipfile.ZipFile(REPO_ROOT / "prebuilt" / "daily-pilot-companion.apk") as zf:
                data = zf.read(f"lib/arm64-v8a/{OPENUU_SO}")
            if hashlib.sha256(data).hexdigest() != OPENUU_SO_SHA256:
                raise SystemExit(f"prebuilt 那个 App 里的 {OPENUU_SO} 和登记的校验值对不上：先跑 scripts/build_openuu_android.sh，再用 --openuu-libs-dir 指给它")
            so.parent.mkdir(parents=True, exist_ok=True)
            so.write_bytes(data)
        so_files = [so]

    jar_path = tp_root / "libs" / "rustls-platform-verifier-0.2.0.jar"
    if not jar_path.is_file():
        cache_dir = Path.home() / ".daily-pilot" / "cache" / "openuu" / f"v{OPENUU_VERSION}"
        aar = _download_verified(RUSTLS_VERIFIER_AAR_URL, cache_dir / RUSTLS_VERIFIER_AAR_NAME, RUSTLS_VERIFIER_AAR_SHA256)
        jar_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(aar) as zf:
            jar_path.write_bytes(zf.read("classes.jar"))
    return so_files, jar_path


def build_companion(
    sdk: Path,
    bt: Path,
    platform_name: str,
    java_home: str | None,
    keystore: Path,
    out_dir: Path,
    version: str,
    openuu_libs_dir: str | None = None,
    skip_openuu: bool = False,
) -> Path:
    app_dir = REPO_ROOT / "apps" / "android-companion"
    android_jar = sdk / "platforms" / platform_name / "android.jar"
    if not android_jar.is_file():
        raise SystemExit(f"找不到 {android_jar}")

    aapt2 = find_tool(bt, "aapt2")
    d8 = find_tool(bt, "d8")
    zipalign = find_tool(bt, "zipalign")
    apksigner = find_tool(bt, "apksigner")
    javac = find_jdk_tool("javac", java_home)
    keytool = find_jdk_tool("keytool", java_home)

    ks_pass, key_pass, alias = ensure_keystore(keystore, keytool)

    work = app_dir / "out"
    if work.exists():
        shutil.rmtree(work)
    classes_dir = work / "classes"
    classes_dir.mkdir(parents=True)

    # Sync manifest version to build version in a temp manifest copy
    manifest_src = (app_dir / "AndroidManifest.xml").read_text(encoding="utf-8")
    vcode = version_to_code(version)
    manifest_patched = re.sub(r'android:versionCode="\d+"', f'android:versionCode="{vcode}"', manifest_src)
    manifest_patched = re.sub(r'android:versionName="[^"]+"', f'android:versionName="{version}"', manifest_patched)
    manifest_tmp = work / "AndroidManifest.xml"
    manifest_tmp.write_text(manifest_patched, encoding="utf-8")

    env = dict(os.environ)
    if java_home:
        env["JAVA_HOME"] = str(Path(java_home).expanduser())
        env["PATH"] = str(Path(java_home).expanduser() / "bin") + os.pathsep + env.get("PATH", "")

    run_cmd([aapt2, "compile", "--dir", str(app_dir / "res"), "-o", str(work / "res.zip")], env=env)
    assets_dir = app_dir / "assets"  # the app's own pages (the 「我的」 tab is drawn in HTML)
    run_cmd([
        aapt2, "link",
        "-o", str(work / "base.apk"),
        "-I", str(android_jar),
        "--manifest", str(manifest_tmp),
        "--min-sdk-version", "26",
        "--target-sdk-version", "34",
        *(["-A", str(assets_dir)] if assets_dir.is_dir() else []),
        str(work / "res.zip"),
    ], env=env)

    so_files, rustls_jar = ensure_openuu_deps(app_dir, explicit_libs_dir=openuu_libs_dir, skip=skip_openuu)

    java_files = sorted(str(p) for p in (app_dir / "src").rglob("*.java"))
    javac_cp = str(android_jar) + (os.pathsep + str(rustls_jar) if rustls_jar else "")
    run_cmd([
        javac, "--release", "8", "-parameters", "-XDstringConcat=inline", "-Xlint:-options",
        "-encoding", "UTF-8",
        "-cp", javac_cp,
        "-d", str(classes_dir),
        *java_files,
    ], env=env)

    class_files = sorted(str(p) for p in classes_dir.rglob("*.class"))
    d8_inputs = list(class_files)
    if rustls_jar:
        d8_inputs.append(str(rustls_jar))
    run_cmd([
        d8, "--release", "--min-api", "26",
        "--lib", str(android_jar),
        "--output", str(work),
        *d8_inputs,
    ], env=env)

    with zipfile.ZipFile(work / "base.apk", "a", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(work / "classes.dex", arcname="classes.dex")
        for so_file in so_files:
            zf.write(so_file, arcname=f"lib/arm64-v8a/{so_file.name}")

    run_cmd([zipalign, "-f", "-p", "4", str(work / "base.apk"), str(work / "aligned.apk")], env=env)

    out_dir.mkdir(parents=True, exist_ok=True)
    final_apk = out_dir / "daily-pilot-companion.apk"
    sign_env = dict(env, DP_KS_PASS=ks_pass, DP_KEY_PASS=key_pass)
    run_cmd([
        apksigner, "sign",
        "--v1-signing-enabled", "true",
        "--v2-signing-enabled", "true",
        "--v3-signing-enabled", "true",
        "--ks", str(keystore),
        "--ks-pass", "env:DP_KS_PASS",
        "--key-pass", "env:DP_KEY_PASS",
        "--ks-key-alias", alias,
        "--out", str(final_apk),
        str(work / "aligned.apk"),
    ], env=sign_env)
    # Built-in signature & minSdk verification gate
    run_cmd([apksigner, "verify", "--min-sdk-version", "26", "--verbose", str(final_apk)], env=env)
    idsig = Path(str(final_apk) + ".idsig")
    idsig.unlink(missing_ok=True)
    return final_apk


def build_plfd(
    sdk: Path,
    bt: Path,
    platform_name: str,
    java_home: str | None,
    out_dir: Path,
) -> Path:
    plfd_dir = REPO_ROOT / "apps" / "android-plfd"
    android_jar = sdk / "platforms" / platform_name / "android.jar"
    if not android_jar.is_file():
        raise SystemExit(f"找不到 {android_jar}")

    d8 = find_tool(bt, "d8")
    javac = find_jdk_tool("javac", java_home)

    work = plfd_dir / "out"
    if work.exists():
        shutil.rmtree(work)
    classes_dir = work / "classes"
    classes_dir.mkdir(parents=True)

    env = dict(os.environ)
    if java_home:
        env["JAVA_HOME"] = str(Path(java_home).expanduser())
        env["PATH"] = str(Path(java_home).expanduser() / "bin") + os.pathsep + env.get("PATH", "")

    java_files = sorted(str(p) for p in (plfd_dir / "src").rglob("*.java"))
    run_cmd([
        javac, "--release", "8", "-parameters", "-XDstringConcat=inline", "-Xlint:-options",
        "-cp", str(android_jar),
        "-d", str(classes_dir),
        *java_files,
    ], env=env)

    class_files = sorted(str(p) for p in classes_dir.rglob("*.class"))
    run_cmd([
        d8, "--release", "--min-api", "28",
        "--lib", str(android_jar),
        "--output", str(work),
        *class_files,
    ], env=env)

    out_dir.mkdir(parents=True, exist_ok=True)
    final_jar = out_dir / "plfd.jar"
    with zipfile.ZipFile(final_jar, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(work / "classes.dex", arcname="classes.dex")
    return final_jar


def main() -> int:
    ap = argparse.ArgumentParser(description="Build Daily Pilot Android APK & plfd.jar")
    ap.add_argument("--android-sdk", default=None)
    ap.add_argument("--java-home", default=None)
    ap.add_argument("--build-tools", default=None)
    ap.add_argument("--platform", default="android-34")
    ap.add_argument("--keystore", default=str(Path.home() / ".daily-pilot" / "keys" / "release.jks"))
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "dist"))
    ap.add_argument("--openuu-libs-dir", default=None, help="Take the .so files of this dir instead (a library just built by scripts/build_openuu_android.sh)")
    ap.add_argument("--skip-openuu", action="store_true", help="Build companion without bundling OpenUU native libs")
    ap.add_argument("--target", choices=["all", "companion", "plfd"], default="all")
    args = ap.parse_args()

    # The phone app has its own version, the one in its manifest (it does not move with every release, so an update
    # that does not change the app does not reinstall it; scripts/build_release.py records the same number).
    # Changing anything under apps/android-companion means raising android:versionName there.
    m = re.search(r'android:versionName="([^"]+)"', (REPO_ROOT / "apps" / "android-companion" / "AndroidManifest.xml").read_text(encoding="utf-8"))
    version = m.group(1) if m else (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    sdk = find_sdk(args.android_sdk)
    bt = find_build_tools(sdk, args.build_tools)
    out_dir = Path(args.out_dir).expanduser().resolve()

    if args.target in ("all", "companion"):
        apk = build_companion(
            sdk=sdk,
            bt=bt,
            platform_name=args.platform,
            java_home=args.java_home,
            keystore=Path(args.keystore).expanduser(),
            out_dir=out_dir,
            version=version,
            openuu_libs_dir=args.openuu_libs_dir,
            skip_openuu=args.skip_openuu,
        )
        print(f"Built APK: {apk} ({apk.stat().st_size} bytes, sha256={sha256_file(apk)})")

    if args.target in ("all", "plfd"):
        jar = build_plfd(
            sdk=sdk,
            bt=bt,
            platform_name=args.platform,
            java_home=args.java_home,
            out_dir=out_dir,
        )
        print(f"Built JAR: {jar} ({jar.stat().st_size} bytes, sha256={sha256_file(jar)})")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
