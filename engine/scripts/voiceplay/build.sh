#!/usr/bin/env bash
# 编译 voiceplay（无界面播放服务，给 scripts/wx_voice.py 用）：aapt2 → javac → d8 → zipalign → apksigner。产物 $OUT/voiceplay.apk（OUT 缺省 out/）。
# 工具链和签名材料的设置同 android/glasscam/build.sh（ANDROID_HOME、JAVA_HOME、RIZHI_KEYSTORE、RIZHI_KEYS_ENV）；签名库用同一个（先在那边跑 ./build.sh --init-key）。
# 装机：adb install -r out/voiceplay.apk（有的手机会弹「USB 安装提示」要点继续安装；首次还要 adb shell appops set app.voiceplay MANAGE_EXTERNAL_STORAGE allow）。
set -euo pipefail
cd "$(dirname "$0")"

OUT=${OUT:-out}
case "$OUT" in ""|"/"|"$HOME"|"$HOME/") echo "OUT=$OUT 不安全，换一个目录" >&2; exit 1;; esac
KEYS_DIR=${RIZHI_KEYS_DIR:-$HOME/.config/rizhi/keys}
KS=${RIZHI_KEYSTORE:-$KEYS_DIR/rizhi-release.jks}
KEYS_ENV=${RIZHI_KEYS_ENV:-$KEYS_DIR/keys.env}

die() { echo "build.sh: $*" >&2; exit 1; }

if [ -n "${JAVA_HOME:-}" ]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
command -v javac >/dev/null 2>&1 || die "找不到 javac：装 JDK 11 以上，或设置 JAVA_HOME"

SDK=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
if [ -z "$SDK" ]; then
  for d in "$HOME/Library/Android/sdk" "$HOME/Android/Sdk" "${LOCALAPPDATA:-/nonexistent}/Android/Sdk"; do
    [ -d "$d/build-tools" ] && { SDK=$d; break; }
  done
fi
[ -n "$SDK" ] && [ -d "$SDK/build-tools" ] || die "找不到 Android SDK：设置 ANDROID_HOME（里面要有 build-tools/ 和 platforms/android-34/）"
BT_VER=${BT_VER:-$(ls "$SDK/build-tools" | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)}
BT=$SDK/build-tools/$BT_VER
JAR=$SDK/platforms/${PLATFORM:-android-34}/android.jar
[ -f "$JAR" ] || die "找不到 $JAR（SDK 里要装 platforms;android-34）"
bt() { local e; for e in "" .exe .bat; do [ -f "$BT/$1$e" ] && { echo "$BT/$1$e"; return; }; done; die "build-tools $BT_VER 里没有 $1"; }
AAPT2=$(bt aapt2); D8=$(bt d8); ZIPALIGN=$(bt zipalign); APKSIGNER=$(bt apksigner)

[ -f "$KS" ] || die "没有签名库 $KS。先在 android/glasscam 里跑 ./build.sh --init-key（或用 RIZHI_KEYSTORE 指向已有的签名库）"
if [ -f "$KEYS_ENV" ]; then set -a; . "$KEYS_ENV"; set +a; fi
[ -n "${RIZHI_KS_PASS:-}" ] || die "没有签名库口令：写进 $KEYS_ENV（RIZHI_KS_PASS=…），或在环境里设 RIZHI_KS_PASS"
export RIZHI_KS_PASS RIZHI_KEY_PASS="${RIZHI_KEY_PASS:-$RIZHI_KS_PASS}"
KEY_ALIAS=${RIZHI_KEY_ALIAS:-rizhi}

rm -rf "$OUT" && mkdir -p "$OUT/classes"
"$AAPT2" link -o "$OUT/base.apk" -I "$JAR" --manifest AndroidManifest.xml --min-sdk-version 31 --target-sdk-version 34
javac --release 8 -parameters -XDstringConcat=inline -Xlint:-options -cp "$JAR" -d "$OUT/classes" src/PlaySvc.java
CLASSES=()
while IFS= read -r f; do CLASSES+=("$f"); done < <(find "$OUT/classes" -name '*.class' | sort)
"$D8" --release --min-api 31 --lib "$JAR" --output "$OUT" "${CLASSES[@]}"
(cd "$OUT" && zip -q -j base.apk classes.dex)
"$ZIPALIGN" -f 4 "$OUT/base.apk" "$OUT/al.apk"
"$APKSIGNER" sign --ks "$KS" --ks-pass env:RIZHI_KS_PASS --key-pass env:RIZHI_KEY_PASS --ks-key-alias "$KEY_ALIAS" --out "$OUT/voiceplay.apk" "$OUT/al.apk"
rm -f "$OUT/voiceplay.apk.idsig"
ls -la "$OUT/voiceplay.apk"
