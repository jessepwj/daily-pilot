#!/bin/sh
# 压缩截图：长边 800 像素、JPEG 质量 60，约 380 token（原尺寸 PNG 约 1500 token）。
# 用法：shot.sh <输出路径.jpg> [mobilecli screenshot 的其他参数]
#   细看某一块：shot.sh out.jpg --clip 0,1200,1080,600 --max-size 1000   （先裁再缩，只在需要的地方保留细节）
#   更省：      shot.sh out.jpg --max-size 640
# 设备按环境变量 PHONE_ID（不设就是 main）从 devices.json 取 USB 序列号；MOBILECLI_DEVICE 优先，可直接指定。
# 要装 mobilecli（可选依赖，不随仓库发，说明见 phone_conf.py 的 MOBILECLI_HINT）；没装时用 ph.py shot（走 adb）。
out="${1:?用法: shot.sh <输出路径.jpg> [其他参数]}"; shift
MC="$(command -v mobilecli || python3 -c "import sys; sys.path.insert(0, sys.argv[1]); import phone_conf; print(phone_conf.mobilecli())" "$(dirname "$0")" 2>/dev/null)"
[ -n "$MC" ] || { echo "shot.sh：mobilecli 没装（可选依赖，说明见 scripts/phone_conf.py 的 MOBILECLI_HINT）；截图请用 ph.py shot（走 adb）。" >&2; exit 127; }
DEV="${MOBILECLI_DEVICE:-$(python3 -c "import sys; sys.path.insert(0, sys.argv[1]); import devices; print(devices.cur()['usb'])" "$(dirname "$0")")}"
python3 "$(dirname "$0")/phone_mirror.py" guard "$DEV" || exit $?     # 强制投屏：没开起来就不截图（退出码 5）
exec "$MC" screenshot --device "$DEV" --max-size 800 --format jpeg --quality 60 --output "$out" "$@"
