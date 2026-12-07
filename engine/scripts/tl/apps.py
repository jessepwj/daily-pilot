"""apps：包名 → (类别, 中文名)。类别只用来给手机泳道配色和算时长，细节本人不看（刷抖音小红书只是玩）。"""
import re

CATEGORIES = {
    "聊天": {"com.tencent.mm": "微信", "com.tencent.mobileqq": "QQ", "com.tencent.wework": "企业微信",
             "com.ss.android.lark": "飞书", "com.alibaba.android.rimet": "钉钉", "com.android.mms": "短信",
             "com.android.contacts": "电话", "com.android.incallui": "通话", "com.android.phone": "通话"},
    "刷视频和娱乐": {"com.ss.android.ugc.aweme": "抖音", "com.ss.android.ugc.aweme.lite": "抖音极速版",
                    "com.xingin.xhs": "小红书", "com.smile.gifmaker": "快手", "com.kuaishou.nebula": "快手极速版",
                    "tv.danmaku.bili": "B站", "com.tencent.qqlive": "腾讯视频", "com.qiyi.video": "爱奇艺",
                    "com.youku.phone": "优酷", "com.tencent.qqmusic": "QQ音乐", "com.netease.cloudmusic": "网易云音乐",
                    "com.kugou.android": "酷狗", "com.sina.weibo": "微博", "com.zhihu.android": "知乎"},
    "购物和支付": {"com.taobao.taobao": "淘宝", "com.taobao.idlefish": "闲鱼", "com.jingdong.app.mall": "京东",
                  "com.xunmeng.pinduoduo": "拼多多", "com.eg.android.AlipayGphone": "支付宝",
                  "com.sankuai.meituan": "美团", "me.ele": "饿了么", "com.sankuai.meituan.takeoutnew": "美团外卖"},
    "出行": {"com.autonavi.minimap": "高德地图", "com.baidu.BaiduMap": "百度地图", "com.sdu.didi.psnger": "滴滴",
             "com.android.deskclock": "时钟", "com.teslamotors.tesla": "特斯拉"},
    "AI 和工作": {"com.larus.nova": "豆包", "com.openai.chatgpt": "ChatGPT", "com.anthropic.claude": "Claude",
                 "com.deepseek.chat": "DeepSeek", "com.moonshot.kimichat": "Kimi", "com.android.chrome": "Chrome",
                 "com.microsoft.emmx": "Edge", "com.UCMobile": "UC", "com.quark.browser": "夸克"},
    "健康": {"com.mi.health": "小米运动健康"},
    "智能家居": {"com.xiaomi.smarthome": "米家"},
}
APP_CAT = {p: (c, n) for c, apps in CATEGORIES.items() for p, n in apps.items()}
# 桌面、系统界面、后台工具：不算「用手机做事」
SYSTEM_PKGS = re.compile(r"^(android|com\.miui\.home|com\.android\.systemui|com\.android\.settings|com\.miui\..*|"
                         r"com\.lbe\.security\.miui|com\.xiaomi\.(?!smarthome).*|com\.milink\..*|com\.android\.vpndialogs|"
                         r"com\.android\.soundrecorder|com\.mendhak\.gpslogger|com\.tailscale\.ipn|"
                         r"com\.android\.permissioncontroller|com\.mfashiongallery\..*|com\.google\.android\..*)$")


def app_name(pkg):
    return APP_CAT[pkg][1] if pkg in APP_CAT else pkg.rsplit(".", 1)[-1]


def app_cat(pkg):
    return APP_CAT[pkg][0] if pkg in APP_CAT else "其他"
