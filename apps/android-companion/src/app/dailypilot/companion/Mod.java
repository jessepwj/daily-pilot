package app.dailypilot.companion;

import android.content.Context;

import org.json.JSONObject;

/**
 * 可开关的功能模块。config.json 里 mod_<name> 控制开关（缺省 defaultOn()），mod_<name>_cfg 放参数。
 * 约束：失败不能影响眼镜拍照——ModHost 对每次调用都包了 try/catch；tick 必须 2 秒内返回，重活自己开线程或用系统回调；
 * 不长时间持唤醒锁（需要的话自己拿，最长几十秒）；不改手机系统设置。
 */
interface Mod {
    String name();

    boolean defaultOn();

    /** 开关由关变开（或服务启动）时调用一次：注册监听、调度任务。 */
    void start(Context ctx, Cfg cfg);

    /** 开关由开变关（或服务被停）时调用：取消注册，释放资源。 */
    void stop();

    /** CamService 每轮醒来时调用（约 2–10 分钟一次，由 wantNext 影响）。 */
    void tick(Context ctx, Cfg cfg, long now);

    /** 希望下次最晚什么时候被叫醒（绝对毫秒）；0 = 无要求。CamService 会取所有模块与自身的最早者。 */
    long wantNext(long now);

    /** 健康信息，写进 health.json 的 mods.<name>。 */
    JSONObject health();
}
