package app.dailypilot.companion;

import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.Context;

/**
 * 看护模块的 JobScheduler 兜底（见 MODULES.md C）：每 15 分钟一次、重启后保留、无网络约束。
 * 做两件事：status.json 的 next_wake 过期超过 6 分钟（闹钟被吞、服务被杀）就拉起 CamService（action "care"）并记 Timeline care/job_kick；
 * 顺带发一次心跳。onStartJob 立刻把活丢给短命线程，不在主线程干，不持唤醒锁（Job 运行期间系统已保证 CPU 醒着）。
 */
public class CareJob extends JobService {
    @Override public boolean onStartJob(final JobParameters p) {
        final Context c = getApplicationContext();
        try {
            if (!Cfg.load(c).modOn("care", true)) {
                // 看护开关已关：这个持久化的 Job 不该再跑
                ((JobScheduler) getSystemService(Context.JOB_SCHEDULER_SERVICE)).cancel(p.getJobId());
                return false;
            }
        } catch (Throwable ignored) { }
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try { Care.jobWork(c); }
                catch (Throwable e) { Store.log(c, "care: CareJob 异常 " + e); }
                finally { try { jobFinished(p, false); } catch (Throwable ignored) { } }
            }
        }, "care-job");
        t.setDaemon(true);
        t.start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters p) { return false; }
}
