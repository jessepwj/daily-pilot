#!/usr/bin/env bash
# Builds libopenuu_jni.so, the remote desktop library of the phone App, out of MIT-licensed onekb/OpenUU: 13 MB where the
# official one is 34, the same code for everything the App calls. Needed once per OpenUU version, never for a normal package:
# scripts/build_android.py takes the library out of the App in prebuilt/.
#
#   scripts/build_openuu_android.sh [out dir]
#   scripts/build_android.py --openuu-libs-dir <out dir> ...      then put its SHA-256 into build_android.py (OPENUU_SO_SHA256)
#
# Why it is smaller, and nothing of it is a matter of speed (opt-level 3 stays for all that runs while the picture moves):
#   the official build exports every inner symbol, so the linker may drop nothing; here only the JNI calls are visible
#   what only a phone that serves its own screen needs is left out: the calls in HOST_ONLY, WebRTC for browsers (the patch)
#   (the patch also lets it say that the lookup service did not answer, which it calls "wrong password" otherwise)
#   one LTO over all crates; what only runs while connecting is built for size (COLD); libc++ is linked in
# Unwinding stays: the source catches panics in 15 places and tokio relies on it.
#
# Needs Rust with the target aarch64-linux-android and NDK r28c (ANDROID_NDK_HOME, or ~/.daily-pilot/build/android-ndk-r28c).
set -euo pipefail

VERSION=v0.12.3
HERE="$(cd "$(dirname "$0")" && pwd)"
B="$HOME/.daily-pilot/build"; SRC="$B/openuu-android-src"; OUT="${1:-$B/openuu-android}"; TARGET="$B/openuu-android-target"
NDK="${ANDROID_NDK_HOME:-$B/android-ndk-r28c}"
T="$(ls -d "$NDK"/toolchains/llvm/prebuilt/*/bin 2>/dev/null | head -1)"
[ -x "$T/aarch64-linux-android26-clang" ] || { echo "no NDK in $NDK (r28c, SHA-1 of the zip in https://dl.google.com/android/repository/repository2-3.xml)" >&2; exit 2; }
# shellcheck disable=SC1091
[ -f "$HOME/.cargo/env" ] && source "$HOME/.cargo/env"

HOST_ONLY="StartHost StopHost SendVideoFrame SendAudioFrame SendHostScreenPowerState GenerateAccessCode SendAppListJson SendWindowTopologyJson AdbPairJson AdbExecShellJson"
COLD="combine jni@0.21.1 jni@0.22.4 netlink-packet-route netlink-packet-core netlink-proto netlink-sys igd-next xmltree xml-rs h2 hyper hyper-util
  hyper-rustls reqwest@0.12.28 reqwest@0.13.5 http http-body http-body-util tower@0.5.3 tower-http mdns-sd simple-dns n0-dns-resolver iroh-dns netwatch
  portmapper netdev rustls-webpki num-bigint-dig rsa der@0.7.10 der@0.8.3 spki@0.7.3 spki@0.8.1 pkcs8@0.10.2 pkcs8@0.11.0 x509-cert@0.2.5 x509-cert@0.3.1
  yasna@0.5.2 yasna@0.6.0 rcgen@0.13.2 rcgen@0.14.11 url idna icu_normalizer icu_properties icu_provider icu_collections zerovec serde_json libadb
  rustls-platform-verifier time toml_edit winnow base64@0.22.1 data-encoding httparse"

[ -d "$SRC/.git" ] || { mkdir -p "$B"; git clone --depth 1 --branch "$VERSION" https://github.com/onekb/OpenUU.git "$SRC"; }
git -C "$SRC" checkout -q --force "$VERSION"
git -C "$SRC" apply "$HERE/openuu-android.patch"

X=(); for p in $COLD; do X+=(--config "profile.release.package.\"$p\".opt-level=\"s\""); done
export CC_aarch64_linux_android="$T/aarch64-linux-android26-clang" CXX_aarch64_linux_android="$T/aarch64-linux-android26-clang++" AR_aarch64_linux_android="$T/llvm-ar"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="$T/aarch64-linux-android26-clang" CARGO_TARGET_AARCH64_LINUX_ANDROID_AR="$T/llvm-ar"
export CARGO_PROFILE_RELEASE_LTO=fat CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1 CARGO_PROFILE_RELEASE_OPT_LEVEL=3 CARGO_TARGET_DIR="$TARGET"
# No path of the machine it was built on (the last match wins)
R="$(ls -d "$HOME"/.cargo/registry/src/*/ 2>/dev/null | head -1)"; R="${R%/}"
export RUSTFLAGS="--remap-path-prefix=$HOME=~ --remap-path-prefix=$TARGET=out --remap-path-prefix=$SRC=openuu${R:+ --remap-path-prefix=$R=crates}"
export CFLAGS_aarch64_linux_android="-ffile-prefix-map=$HOME=~" CXXFLAGS_aarch64_linux_android="-ffile-prefix-map=$HOME=~"
cargo build --locked --manifest-path "$SRC/Cargo.toml" -p openuu-core --lib --release --target aarch64-linux-android "${X[@]}"

mkdir -p "$OUT"; CPP="$SRC/apps/android/app/src/main/cpp/openuu_jni.cpp"
{ echo "{ global: JNI_OnLoad;"
  grep -oE "Java_ren_onekb_openuu_OpenUUNativeBridge_native[A-Za-z]+" "$CPP" | sort -u | grep -vE "_native($(echo $HOST_ONLY | tr ' ' '|'))$" | sed 's/$/;/'
  echo "local: *; };"; } > "$TARGET/export.map"
"$T/aarch64-linux-android26-clang++" -std=c++17 -O2 -fPIC -shared -fvisibility=hidden -ffunction-sections -fdata-sections -static-libstdc++ "-ffile-prefix-map=$HOME=~" \
  -I "$SRC/crates/openuu-core/include" "$CPP" "$TARGET/aarch64-linux-android/release/libopenuu_core.a" -o "$TARGET/libopenuu_jni.full.so" -llog -landroid -lm -ldl \
  -Wl,--version-script="$TARGET/export.map" -Wl,--exclude-libs,ALL -Wl,--gc-sections -Wl,--icf=all -Wl,--pack-dyn-relocs=android \
  -Wl,-z,max-page-size=16384 -Wl,--build-id=sha1 -Wl,-soname,libopenuu_jni.so
"$T/llvm-strip" --strip-unneeded -o "$OUT/libopenuu_jni.so" "$TARGET/libopenuu_jni.full.so"
if grep -aqF "$HOME" "$OUT/libopenuu_jni.so"; then echo "a path of this computer is still in the library" >&2; exit 3; fi
echo "$OUT/libopenuu_jni.so  $(wc -c < "$OUT/libopenuu_jni.so") bytes, $("$T/llvm-nm" -D --defined-only "$OUT/libopenuu_jni.so" | grep -c Java_) calls, sha256 $( (shasum -a 256 "$OUT/libopenuu_jni.so" 2>/dev/null || sha256sum "$OUT/libopenuu_jni.so") | cut -d' ' -f1)"
