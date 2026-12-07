"""update：日知的自动更新（`rizhi.py update`；定时任务 update 每天调一次 `rizhi.py update --scheduled`）。

更新源就是私有仓库本身（装的时候已经 gh auth login，克隆下来的仓库 origin 指向它），不需要服务器。发布格式（作者那边保证）：
  仓库根目录 VERSION 写版本号；CHANGELOG.md 每版一节 `## 0.2.0（日期）`，写给主人看；
  发布仓库的 main 只前进到 CI 全绿的提交，并在同一个提交上打 `vX.Y.Z` 标签（附 GitHub Release，附当前 App 安装包
  rizhi-recorder-<App 的 versionName>.apk）。这里只认 `vX.Y.Z` 形式的标签（vX.Y、v1.2.3-rc1、不带 v 的一律不认）。

一次更新做的事（顺序就是代码顺序）：
  git fetch --tags（拉不到不算错：记进状态，隔天再试；连续 3 天拉不到，体检亮黄灯）
  → 找比当前新的最高标签 → 工作区干净（不算未跟踪文件）、本地没有未发布的提交，才动；否则不动，通知主人「你或你的 AI 改过这些文件，自动更新先停」
  → 别的日知任务在跑就等一会儿，等不到就这次跳过（动手之前把所有任务的锁拿住，更新期间别的任务起不来，不会读到换了一半的代码）
  → 先用老代码跑一遍体检记下已有的红 → 记下当前提交 → 快进到新标签
  → 更新后的检查全部用新代码在子进程里跑：日程有变化的任务重装（schedule install --changed）、读配置和任务清单、体检（不许出现更新前没有的红）、冒烟
  → 任何一步不过：git reset --hard 回原提交（只在工作区还是干净的时候），日程也对齐回去，通知主人
  → 成功：把 CHANGELOG.md 里这次新增的几节通过主人设的通知方式发出去；常驻的本地网页重启换成新代码
  → 手机线开着、Release 里的 App 比手机上装的新：gh release download 取 apk，调 scripts/app.py update --apk 装（退出码 0=装好，10=已推到手机、等主人在手机上点一下，其他=失败；子命令不存在或失败就在通知里说一句）

本进程在更新前 import 的都是老代码，更新后不会再去 import 磁盘上换过的模块（通知、手机配置在更新前预加载好）；更新后的一切检查都起子进程。
状态记在 <state_dir>/update-state.json（体检读它；体检本身不联网）。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field

import portable
from . import jobs as J
from . import plan as P

VERSION_FILE = "VERSION"
CHANGELOG_FILE = "CHANGELOG.md"
SELF_JOB = "update"
STATE_FILE = "update-state.json"
TAG_RE = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
APK_RE = re.compile(r"rizhi-recorder-(\d+(?:\.\d+){0,3})\.apk")
H2_RE = re.compile(r"^##\s+v?(\d+)\.(\d+)\.(\d+)\b")
FETCH_TIMEOUT = 180            # git fetch 最多等几秒
GIT_TIMEOUT = 60
POST_TIMEOUT = 900             # 更新后的体检、冒烟每一步最多等几秒
BUSY_WAIT = 300                # 别的任务在跑时最多等几秒再放弃
BUSY_POLL = 15
FAIL_DAYS_WARN = 3             # 连续几天（不同的日子）拉不到更新源，体检亮黄灯
NOTE_MAX = 1800                # 通知里更新说明最多多少字
BLOCK_REMIND_DAYS = 7          # 同一个版本一直被挡住，隔多久再提醒一次
APP_WAIT_RC = 10               # scripts/app.py update 的约定：0=装好了或本来就是新的，10=已推到手机、等主人在手机上点一下安装，其他=失败
APP_REPUSH_DAYS = 3            # 推到手机后主人一直没点：隔几天再推一次（同一个版本最多推 APP_PUSH_MAX 次）
APP_PUSH_MAX = 3
GIT_ENV_DROP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")
PY = J.cli_python()

# 这些结果要人处理：手动跑时退出码 1；定时任务里仍然退出 0（已经通知过，别让「各条线运行」把它记成任务失败）
NEEDS_PERSON = ("blocked", "failed", "bad-target", "skipped")


# ============================================================================ 版本号与 CHANGELOG
def parse_tag(name: str):
    """"v1.2.3" → (1, 2, 3)；不是严格的 vX.Y.Z 返回 None。"""
    m = TAG_RE.fullmatch(name or "")
    return tuple(int(x) for x in m.groups()) if m else None


def parse_ver(text: str):
    """"0.1.0" / "v0.1.0" / "1.2" → 元组；读不出来返回 None。"""
    m = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})", (text or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def fmt_ver(t) -> str:
    return ".".join(str(x) for x in t)


def read_version(repo: str) -> str:
    """仓库根目录 VERSION 里的版本号（第一行）；没有这个文件返回 ""。"""
    try:
        with open(os.path.join(repo, VERSION_FILE), encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return ""


def short_commit(repo: str) -> str:
    """当前提交的短 id；不是 git 克隆或没有 git 返回 ""。"""
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True, timeout=10,
                           **portable.no_window_kwargs())
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def version_text(repo: str) -> str:
    """给 `rizhi.py --version` 和 status 看的一行：日知 0.1.0（提交 abc1234）。"""
    v, c = read_version(repo) or "（VERSION 文件不在）", short_commit(repo)
    return f"日知 {v}" + (f"（提交 {c}）" if c else "")


def changelog_sections(text: str) -> list:
    """CHANGELOG.md 拆成 [(版本元组, 这一节的原文)]，按文件里的顺序（新的在上）。`## 0.2.0（日期）` 或 `## v0.2.0` 开头的才算一节。"""
    out, cur, lines = [], None, []
    for line in (text or "").splitlines():
        m = H2_RE.match(line)
        if m:
            if cur is not None:
                out.append((cur, "\n".join(lines).strip()))
            cur, lines = tuple(int(x) for x in m.groups()), [line]
        elif cur is not None:
            lines.append(line)
    if cur is not None:
        out.append((cur, "\n".join(lines).strip()))
    return out


def new_notes(text: str, old, new) -> str:
    """版本在 (old, new] 之间的那几节原文（新的在上，节之间空一行）；没有写就是空串。"""
    return "\n\n".join(body for v, body in changelog_sections(text) if old < v <= new)


def clip_notes(text: str, limit: int = NOTE_MAX) -> str:
    """通知里放不下太长的说明：在行尾截断并说明去哪看全文。"""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit("\n", 1)[0].rstrip()
    return cut + f"\n……（后面还有，全文见仓库里的 {CHANGELOG_FILE}）"


# ============================================================================ 子进程与 git
def _dec(b) -> str:
    return b.decode("utf-8", errors="replace") if isinstance(b, (bytes, bytearray)) else (b or "")


def run_proc(argv, *, cwd=None, env=None, timeout=60):
    """起一个子进程，返回 (退出码, 标准输出, 标准错误)，不抛异常：找不到命令 127，超时 124，起不来 126。"""
    try:
        r = subprocess.run(list(argv), cwd=cwd, env=env, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           **portable.no_window_kwargs())
    except FileNotFoundError:
        return 127, "", f"找不到命令 {argv[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"超时（{timeout} 秒没跑完）"
    except OSError as e:
        return 126, "", f"起不来 {argv[0]}：{e}"
    return r.returncode, _dec(r.stdout), _dec(r.stderr)


class Git:
    """仓库里的 git。环境：不许弹出输入框（拿不到凭据就失败，不卡住）、英文输出（好认错误）。"""

    def __init__(self, repo: str, exe: str = "git"):
        self.repo, self.exe = repo, exe
        self.env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_DROP}
        self.env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", LC_ALL="C", LANGUAGE="C")
        self.env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")

    def __call__(self, *args, timeout: int = GIT_TIMEOUT):
        return run_proc([self.exe, *args], cwd=self.repo, env=self.env, timeout=timeout)

    def out(self, *args, timeout: int = GIT_TIMEOUT):
        """成功返回去掉首尾空白的标准输出，失败返回 None。"""
        rc, out, _err = self(*args, timeout=timeout)
        return out.strip() if rc == 0 else None

    def ok(self, *args) -> bool:
        return self(*args)[0] == 0


def remote_latest_tag(repo: str, timeout: int = 10):
    """只问一下远程有哪些发布标签（git ls-remote，不下载、不改本地），返回最高的 (版本元组, 标签名)；问不到返回 None。体检在 update.auto 关着时用它提示有新版。"""
    rc, out, _ = Git(repo)("ls-remote", "--tags", "--refs", "origin", "refs/tags/v*", timeout=timeout)
    best = None
    for line in out.splitlines() if rc == 0 else []:
        name = line.split("refs/tags/")[-1].strip()
        v = parse_tag(name)
        if v and (best is None or v > best[0]):
            best = (v, name)
    return best


def last_lines(text: str, n: int = 3, width: int = 300) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return " / ".join(lines[-n:])[-width:]


def fetch_hint(err: str) -> str:
    low = (err or "").lower()
    if any(k in low for k in ("authentication failed", "could not read username", "terminal prompts disabled", "permission denied",
                              "repository not found", "invalid credentials", "bad credentials", "requested url returned error: 40")):
        return "登录凭据不对或过期：运行 gh auth status 看登录状态；没登录或过期就 gh auth login，再运行 gh auth setup-git"
    if any(k in low for k in ("could not resolve host", "unable to access", "network is unreachable", "timed out", "connection", "early eof", "ssl", "超时")):
        return "没网或连不上 GitHub"
    return ""


# ============================================================================ 状态
def state_path(cfg) -> str:
    return os.path.join(cfg.path("paths.state_dir"), STATE_FILE)


def load_state(cfg) -> dict:
    try:
        with open(state_path(cfg), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(cfg, st: dict) -> None:
    try:
        portable.atomic_write(state_path(cfg), json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True))
    except OSError:
        pass                   # 状态记不下来不影响更新本身


# ============================================================================ 任务锁
class JobLocks:
    """把所有日知任务的锁（runner 为「同一任务只跑一份」拿的那把）一次拿住：拿得到 = 没有别的任务在跑，拿住期间别的任务也起不来（runner 会记「上一次还在跑」跳过）。
    常驻服务（tl-serve）和 update 自己除外。"""

    def __init__(self, lock_dir: str, names):
        self.dir, self.names, self.held = lock_dir, sorted(names), []

    def try_acquire(self) -> list:
        """全拿到返回 []；有人占着就放掉已拿的，返回占着的任务名。"""
        busy = []
        for n in self.names:
            f = portable.lock_file(os.path.join(self.dir, f"{n}.lock"))
            if f is None:
                busy.append(n)
            else:
                self.held.append(f)
        if busy:
            self.release()
        return busy

    def release(self) -> None:
        for f in self.held:
            try:
                f.close()
            except OSError:
                pass
        self.held = []


def lock_names(cfg, platform: str, lock_dir: str) -> list:
    """要拿的锁：当前启用的非常驻任务，加上锁目录里已有的锁文件（老任务、改过名的）。"""
    states = J.job_states(cfg, platform)
    services = {s.job.name for s in states if s.job.service}
    names = {s.job.name for s in states if s.enabled and not s.job.service}
    try:
        names |= {f[:-5] for f in os.listdir(lock_dir) if f.endswith(".lock")}
    except OSError:
        pass
    return sorted(names - services - {SELF_JOB})


# ============================================================================ 结果
@dataclass
class Outcome:
    result: str                                   # up-to-date / available / updated / blocked / failed / failed-no-rollback / fetch-failed / busy / skipped / skipped-failed / pinned / bad-target
    message: str = ""
    exit_code: int = 0
    data: dict = field(default_factory=dict)


class Updater:
    """一次更新（或检查）。所有会碰外面的地方都能换成假的（测试用）：
      runner(argv, cwd=, env=, timeout=) → (rc, out, err)   体检、冒烟、日程对齐、gh、app.py、adb 这些子进程（git 不走它，测试里用真 git 配本地假仓库）
      notify(text, key) → 是否发出                           通知；缺省走 scripts/notifier.py（按配置 notify.kind）
      phone_version() → (versionName, versionCode) 或 None    手机上装的 App 版本
      clock() → datetime；sleep(秒)"""

    def __init__(self, cfg, repo=None, *, scheduled=False, check=False, to="", skip_app=False, as_json=False, out=None,
                 notify=None, runner=None, phone_version=None, clock=None, sleep=None, busy_wait=BUSY_WAIT, busy_poll=BUSY_POLL,
                 gh=None, python=None, platform=None):
        self.cfg = cfg
        self.repo = os.path.abspath(repo or J.repo_root())
        self.scheduled, self.check, self.to, self.skip_app, self.as_json = scheduled, check, (to or "").strip(), skip_app, as_json
        self.out = out if out is not None else (sys.stderr if as_json else sys.stdout)
        self.runner = runner or run_proc
        self._notify = notify
        self._phone_version = phone_version
        self.clock = clock or dt.datetime.now
        self.sleep = sleep or time.sleep
        self.busy_wait, self.busy_poll = busy_wait, busy_poll
        self.gh_path = gh
        self.py = python or portable.console_python(sys.executable)
        self.platform = platform or portable.platform_name()
        self.git = Git(self.repo)
        self.state = {}
        self.log_dir = P.log_dir(cfg)
        self._env = None

    # ------------------------------------------------------------ 小工具
    def say(self, msg: str) -> None:
        if self.out is not None:
            try:
                print(msg, file=self.out, flush=True)
            except (OSError, ValueError):
                pass

    def stamp(self) -> str:
        return self.clock().strftime("%Y-%m-%d %H:%M:%S")

    def today(self) -> str:
        return self.clock().strftime("%Y-%m-%d")

    def child_env(self) -> dict:
        if self._env is None:
            env = dict(os.environ)
            env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            env["PATH"] = P.build_path(self.cfg, base=env.get("PATH", ""))
            self._env = env
        return dict(self._env)

    def rizhi(self, *args, timeout: int = POST_TIMEOUT):
        """用仓库里（此刻磁盘上）的 rizhi.py 跑一条命令。更新后这就是新代码——本进程里已经 import 的是老代码，所以更新后的检查一律走这里。"""
        return self.runner([self.py, os.path.join(self.repo, "rizhi.py"), *args], cwd=self.repo, env=self.child_env(), timeout=timeout)

    def notify(self, text: str, key: str) -> bool:
        try:
            if self._notify is not None:
                return bool(self._notify(text, key))
            import notifier
            return bool(notifier.send(text, key).get("ok"))
        except Exception as e:      # noqa: BLE001  通知发不出去不能影响更新结果
            self.say(f"通知没发出去：{type(e).__name__}: {e}")
            return False

    def preload(self) -> None:
        """更新之后还要用到的本仓库模块，趁还是老代码先 import 好（之后磁盘上换成新代码，再 import 会和已加载的老模块混在一起）。"""
        for name in ("notifier", "phone_conf"):
            try:
                __import__(name)
            except Exception:      # noqa: BLE001  装不了的线（比如没配手机）import 不了，用到的时候各自降级
                pass

    def head(self) -> str:
        return self.git.out("rev-parse", "HEAD") or ""

    def commit_of(self, tag: str) -> str:
        return self.git.out("rev-parse", "--verify", "-q", f"refs/tags/{tag}^{{commit}}") or ""

    def release_tags(self, merged: bool = False) -> list:
        """[(版本元组, 标签名)]，从小到大，只含严格 vX.Y.Z 的；merged=True 只要已经包含在当前提交里的。"""
        rc, out, _ = self.git("tag", "--list", "v*", *(["--merged", "HEAD"] if merged else []))
        res = []
        for name in out.split() if rc == 0 else []:
            v = parse_tag(name)
            if v:
                res.append((v, name))
        return sorted(res)

    def current(self):
        """(版本元组, 标签名)：当前提交里包含的最高发布标签；一个都没有就看 VERSION 文件（标签名空）。"""
        merged = self.release_tags(merged=True)
        if merged:
            return merged[-1]
        return (parse_ver(read_version(self.repo)) or (0, 0, 0)), ""

    def changed_files(self) -> list:
        """已跟踪文件的改动（不算未跟踪文件）。"""
        rc, out, _ = self.git("status", "--porcelain", "-z", "--untracked-files=no")
        if rc != 0:
            return []
        files, parts, i = [], out.split("\0"), 0
        while i < len(parts):
            rec = parts[i]
            i += 1
            if len(rec) < 4:
                continue
            files.append(rec[3:])
            if rec[0] in "RC":          # 改名 / 复制：下一段是原路径，不是状态行
                i += 1
        return files

    def git_in_progress(self) -> str:
        gd = self.git.out("rev-parse", "--git-dir")
        if not gd:
            return ""
        base = gd if os.path.isabs(gd) else os.path.join(self.repo, gd)
        names = {"MERGE_HEAD": "合并", "CHERRY_PICK_HEAD": "摘取提交（cherry-pick）", "REVERT_HEAD": "撤销提交（revert）",
                 "rebase-merge": "变基（rebase）", "rebase-apply": "变基（rebase）或打补丁（am）", "BISECT_LOG": "二分查找（bisect）"}
        for k, v in names.items():
            if os.path.exists(os.path.join(base, k)):
                return v
        return ""

    # ------------------------------------------------------------ 入口
    def run(self) -> Outcome:
        self.state = load_state(self.cfg)
        self.preload()
        try:
            return self._run()
        except BaseException as e:      # 记一笔再往外抛，体检里能看到「上次出错」
            self.state["last_result"] = "error"
            self.state["last_message"] = f"{type(e).__name__}: {e}"
            self.state["last_check"] = self.stamp()
            save_state(self.cfg, self.state)
            raise

    def _finish(self, oc: Outcome) -> Outcome:
        st = self.state
        st["last_result"], st["last_message"] = oc.result, (oc.message.splitlines() or [""])[0]
        if oc.result in NEEDS_PERSON:
            oc.exit_code = 0 if self.scheduled else 1
        if not self.check:
            hist = st.setdefault("history", [])
            hist.append({"at": self.stamp(), "result": oc.result, "from": oc.data.get("current", ""), "to": oc.data.get("target", "")})
            del hist[:-10]
        save_state(self.cfg, st)
        if oc.message:
            self.say(oc.message)
        return oc

    # ------------------------------------------------------------ 主流程
    def _run(self) -> Outcome:
        st, g = self.state, self.git
        st["last_check"] = self.stamp()
        if not shutil.which(g.exe, path=self.child_env().get("PATH", "")):
            return self._finish(Outcome("skipped", "这台机器上没找到 git，没法自动更新。装好 git 再试（macOS：brew install git；Windows：winget install Git.Git）。"))
        top = g.out("rev-parse", "--show-toplevel")
        if not top or os.path.realpath(top) != os.path.realpath(self.repo):
            return self._finish(Outcome("skipped", "这份日知不是 git 克隆（比如是压缩包解开的），不能自动更新。请改用 git clone 取一份（装法见 docs/安装.md），数据和配置不在仓库里，不受影响。"))
        if not g.ok("remote", "get-url", "origin"):
            return self._finish(Outcome("skipped", "这份日知没有 origin 远程，不知道去哪拉新版。git remote add origin <日知私有仓库的地址> 之后再试。"))

        ok, why = self._fetch()
        if not ok:
            if self.to and self.commit_of(self.to if self.to.startswith("v") else "v" + self.to):
                self.say(f"没连上更新源（{why}），但这个版本本地已经有了，继续。")
            else:
                return self._finish(self._fetch_failed(why))
        else:
            st.pop("fetch_fail", None)
            st["last_fetch_ok"] = self.stamp()

        cur_v, cur_tag = self.current()
        cur_s = fmt_ver(cur_v)
        tags = self.release_tags()
        newest = tags[-1] if tags else None
        st["current"], st["latest"] = cur_s, (fmt_ver(newest[0]) if newest else "")
        base = {"current": cur_s, "latest": st["latest"]}

        if self.to:
            tgt = self._explicit_target(tags)
            if isinstance(tgt, Outcome):
                return self._finish(tgt)
        else:
            pin = st.get("pinned") or {}
            if self.scheduled and pin and newest and newest[0] > (parse_tag(pin.get("tag", "")) or (0, 0, 0)):
                return self._finish(Outcome("pinned", f"已手动退回到 {pin.get('tag')}，自动更新暂停（最新是 {newest[1]}）。想恢复自动更新：{PY} rizhi.py update。", data=base))
            tgt = (newest[0], newest[1], self.commit_of(newest[1])) if newest and newest[0] > cur_v else None
        if tgt is None:
            st.pop("blocked", None)             # 没有要更新的了（比如主人或他的 AI 自己合并过了）：之前记的「被挡住 / 失败」不再有意义
            st.pop("failed", None)
            oc = Outcome("up-to-date", f"已是最新：{cur_s}。" + ("" if newest else "更新源还没有发布过版本。"), data=base)
            return self._finish(self._with_app(oc, cur_tag))
        t_v, t_name, t_sha = tgt
        t_s = fmt_ver(t_v)
        base["target"] = t_s
        if t_sha == self.head():
            if self.to and not self.check:
                self._set_pin(t_v, t_name, newest)
            return self._finish(self._with_app(Outcome("up-to-date", f"已经是 {t_s}。", data=base), t_name))

        notes = self._notes(t_name, cur_v, t_v)
        base["notes"] = notes
        if self.check:
            lines = [f"当前版本 {cur_s}，" + (f"要换到 {t_s}。" if self.to else f"最新版本 {t_s}。")]
            if not self.to:
                lines.append(f"有新版 {t_s}。更新：{PY} rizhi.py update" + ("" if self.cfg.get("update.auto", True) else "（自动更新关着，不会自己更新）"))
            lines.append(("—— 更新说明 ——\n" + notes) if notes else "（这一版没有写更新说明。）")
            return self._finish(self._with_app(Outcome("available", "\n".join(lines), data=base), t_name))

        # ---- 能不能动
        mode, block = self._blockers(t_sha)
        if block:
            return self._finish(self._blocked(block, cur_s, t_s, base))
        if self.scheduled and not self.to:
            fl = st.get("failed") or {}
            if fl.get("target") == t_s:
                return self._finish(Outcome("skipped-failed", f"上次更新到 {t_s} 没成功（{fl.get('reason', '')}），已退回，这一版先不自动重试；"
                                                              f"作者发新版会再试，也可以手动 {PY} rizhi.py update 再试一次。", data=base))
        return self._apply(mode, cur_v, cur_s, t_v, t_s, t_name, t_sha, notes, base)

    def _set_pin(self, t_v, t_name, newest) -> None:
        """手动指定版本：不是最新的就记下「停在这版」，自动更新暂停；就是最新的就解除。"""
        if newest and t_v < newest[0]:
            self.state["pinned"] = {"tag": t_name, "at": self.stamp()}
        else:
            self.state.pop("pinned", None)

    # ------------------------------------------------------------ 拉取
    def _fetch(self):
        rc, out, err = self.git("fetch", "--tags", "--quiet", "origin", timeout=FETCH_TIMEOUT)
        if rc == 0:
            return True, ""
        reason = last_lines(err or out, 2, 240) or f"git fetch 退出码 {rc}"
        hint = fetch_hint(err or out)
        return False, reason + (f"。{hint}" if hint else "")

    def _fetch_failed(self, why: str) -> Outcome:
        """拉不到（没网、没登录、凭据过期）不算错误：记下来，隔天再试。连续几天拉不到才让体检亮黄灯。"""
        ff = self.state.setdefault("fetch_fail", {"days": []})
        today = self.today()
        if today not in ff["days"]:
            ff["days"].append(today)
        del ff["days"][:-30]
        ff["reason"], ff["last"] = why, self.stamp()
        n = len(ff["days"])
        msg = f"这次没连上更新源（{why}），已记下，明天再试。" + (f"已经连续 {n} 天拉不到了，体检会亮黄灯。" if n >= FAIL_DAYS_WARN else "")
        return Outcome("fetch-failed", msg, data={"reason": why, "days": n})

    # ------------------------------------------------------------ 目标
    def _explicit_target(self, tags):
        name = self.to if self.to.startswith("v") else "v" + self.to
        v = parse_tag(name)
        if not v:
            return Outcome("bad-target", f"{self.to} 不是 vX.Y.Z 的形式（例：v0.1.0）。")
        sha = self.commit_of(name)
        if not sha:
            have = "、".join(n for _, n in tags[-8:]) or "（一个都没有）"
            return Outcome("bad-target", f"没有 {name} 这个版本。仓库里有的版本：{have}。")
        return (v, name, sha)

    def _notes(self, tag: str, old, new) -> str:
        rc, out, _ = self.git("show", f"refs/tags/{tag}:{CHANGELOG_FILE}")
        return new_notes(out, old, new) if rc == 0 else ""

    # ------------------------------------------------------------ 能不能动
    def _blockers(self, target_sha: str):
        """返回 (怎么换代码 forward|back, 挡住的原因 或 None)。原因 = {kind, files, detail}：
        in-progress 仓库停在合并/变基半路；dirty 已跟踪文件被改过；diverged 本地有没发布的提交；untracked 新版要加的文件被同名的未跟踪文件占了。"""
        g = self.git
        half = self.git_in_progress()
        if half:
            return "forward", {"kind": "in-progress", "files": [], "detail": half}
        files = self.changed_files()
        if files:
            return "forward", {"kind": "dirty", "files": files, "detail": ""}
        head = self.head()
        if g.ok("merge-base", "--is-ancestor", head, target_sha):
            mode = "forward"
        elif g.ok("merge-base", "--is-ancestor", target_sha, head):
            mode = "back"
            rc, out, _ = g("rev-list", "--count", "HEAD", "--not", "--tags=v*")        # 退回时，没被任何发布标签包含的提交会丢
            if rc == 0 and out.strip() not in ("", "0"):
                mode = "diverged"
        else:
            mode = "diverged"
        if mode == "diverged":
            mb = g.out("merge-base", "HEAD", target_sha)
            changed = (g.out("diff", "--name-only", mb, "HEAD") or "").splitlines() if mb else []
            n = g.out("rev-list", "--count", f"{mb}..HEAD") if mb else None
            return "forward", {"kind": "diverged", "files": changed, "detail": f"{n or '若干'} 个本地提交"}
        if mode == "forward":
            rc, out, _ = g("diff", "--name-only", "--diff-filter=A", "HEAD", target_sha)
            clash = [p for p in out.splitlines() if rc == 0 and os.path.lexists(os.path.join(self.repo, p))]
            if clash:
                return mode, {"kind": "untracked", "files": clash, "detail": ""}
        return mode, None

    def _blocked(self, b: dict, cur_s: str, t_s: str, base: dict) -> Outcome:
        kind, files = b["kind"], b["files"]
        shown = "\n".join(f"- {f}" for f in files[:10]) + (f"\n……共 {len(files)} 个" if len(files) > 10 else "")
        why = {
            "dirty": "这份日知的代码被改过（你或你的 AI 改过下面这些文件）：\n" + shown,
            "diverged": f"这份日知里有本地提交的改动（{b['detail']}，你或你的 AI 提交的），和新版分叉了，改过的文件：\n" + (shown or "（读不出文件列表）"),
            "in-progress": f"这份日知的仓库停在「{b['detail']}」的半路上（你或你的 AI 做到一半）。",
            "untracked": "新版要新增的文件，在你这里已经有同名的、没被 git 管的文件占着：\n" + shown + "\n挪走或改名之后才能更新。",
        }[kind]
        text = (f"日知有新版 {t_s}（你现在是 {cur_s}），但自动更新先停了。\n原因：{why}\n"
                f"要更新，请让你的 AI 处理：保住你要的改动（提交到本地分支或 git stash），把仓库弄干净，再运行 {PY} rizhi.py update。没有任何文件被动过。")
        old = self.state.get("blocked") or {}
        same = old.get("target") == t_s
        sent_at = old.get("notified", "") if same else ""
        if not sent_at or self._days_since(sent_at) >= BLOCK_REMIND_DAYS:        # 同一个版本一直被挡着，一周才再提醒一次
            if self.notify(text, f"rizhi-update-blocked-{t_s}-{self.today()}"):
                sent_at = self.stamp()
        self.state["blocked"] = {"target": t_s, "kind": kind, "files": files[:30], "detail": b["detail"], "notified": sent_at}
        return Outcome("blocked", text, data=dict(base, kind=kind, files=files))

    def _days_since(self, stamp) -> float:
        try:
            return (self.clock() - dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400
        except (TypeError, ValueError):
            return 1e9

    # ------------------------------------------------------------ 动手
    def _lock_dir(self) -> str:
        return os.path.join(self.log_dir, ".locks")

    def _acquire(self):
        """拿住所有任务的锁。返回 (锁对象 或 None, 占着的任务名)。别的任务在跑就每隔几秒再试，等够 busy_wait 秒放弃。"""
        locks = JobLocks(self._lock_dir(), lock_names(self.cfg, self.platform, self._lock_dir()))
        waited = 0
        while True:
            try:
                busy = locks.try_acquire()
            except OSError as e:
                return None, [f"锁目录用不了（{e}）"]
            if not busy:
                return locks, []
            if waited >= self.busy_wait:
                return None, busy
            if waited == 0:
                self.say(f"别的日知任务正在跑（{'、'.join(busy[:5])}），等它们跑完再更新……")
            self.sleep(self.busy_poll)
            waited += self.busy_poll

    def _apply(self, mode, cur_v, cur_s, t_v, t_s, t_name, t_sha, notes, base) -> Outcome:
        st = self.state
        self_lock = None
        try:
            if os.environ.get("RIZHI_JOB") != SELF_JOB:         # 手动更新自己拿 update 的锁（定时任务里 runner 已经拿着了），免得和定时的那次撞上
                self_lock = portable.lock_file(os.path.join(self._lock_dir(), f"{SELF_JOB}.lock"), write_pid=True)
                if self_lock is None:
                    return self._finish(Outcome("busy", "另一个更新正在进行（update 的锁被占着），这次不更新。", data=base))
        except OSError as e:
            return self._finish(Outcome("busy", f"拿不到任务锁（{e}），这次不更新。数据目录能写吗？", data=base))
        locks = None
        try:
            locks, busy = self._acquire()
            if locks is None:
                st["busy_skips"] = int(st.get("busy_skips", 0)) + 1
                again = "明天再试。" if self.scheduled else f"等它们跑完再运行 {PY} rizhi.py update。"
                return self._finish(Outcome("busy", f"别的日知任务一直在跑（{'、'.join(busy[:5])}），这次不更新，{again}", data=base))
            st["busy_skips"] = 0
            orig = self.head()
            self.say(f"{'退回' if t_v < cur_v else '更新'} {cur_s} → {t_s} ……")
            reds_before = self._doctor_reds()
            ok, detail = self._move(mode, t_sha)
            if not ok:
                self._restore_after_failed_move(orig)
                return self._finish(self._failed(cur_s, t_s, f"换代码这一步没成功：{detail}", rolled_back=None, base=base))
            problems = self._post_steps(reds_before)
            if problems:
                return self._finish(self._rollback(orig, cur_s, t_s, problems, base))
            self._restart_services()
            return self._finish(self._success(cur_v, cur_s, t_v, t_s, t_name, notes, base))
        finally:
            if locks is not None:
                locks.release()
            if self_lock is not None:
                self_lock.close()

    def _move(self, mode: str, sha: str):
        g = self.git
        rc, out, err = g("merge", "--ff-only", sha) if mode == "forward" else g("reset", "--keep", sha)
        if rc != 0:
            return False, last_lines(err or out, 3, 300) or f"git 退出码 {rc}"
        if self.head() != sha:
            return False, "换完之后当前提交不是目标提交"
        return True, ""

    def _restore_after_failed_move(self, orig: str) -> None:
        """换代码失败（比如 Windows 上有文件被占着）可能留下换了一半的工作区：原来是干净的，就还原。"""
        if self.head() != orig or self.changed_files():
            self.git("reset", "--hard", orig)

    # ------------------------------------------------------------ 更新前后的检查（用磁盘上此刻的代码，子进程里跑）
    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"\d+", "#", text)

    def _doctor_reds(self):
        """体检里已有的红（按组+文字，数字抹掉；「各条线运行」是历史记录不是代码的事，不比）。体检跑不出来返回 None（之后不比红，只看能不能跑）。"""
        rc, out, _ = self.rizhi("doctor", "--json", "--skip", "adb")
        try:
            items = json.loads(out)["items"]
        except (ValueError, KeyError, TypeError):
            return None
        return {self._norm(f"{i['group']}|{i['text']}") for i in items if i.get("level") == "bad" and i.get("group") != "各条线运行"}

    def _post_steps(self, reds_before) -> list:
        """更新后的检查。返回问题列表，空 = 都过了；某一步没过就不往下做。"""
        # 1 日程：新版本的定时任务清单和装着的对齐（只重装变了的）
        rc, out, err = self.rizhi("schedule", "install", "--changed", "--json", timeout=300)
        try:
            res = json.loads(out)
            bad = [r for r in res.get("results", []) if not r.get("ok")]
        except (ValueError, TypeError, AttributeError):
            res, bad = None, []
        if rc != 0 or res is None:
            why = "；".join(f"{r['name']}：{r['message']}" for r in bad[:3]) or last_lines(err or out, 3)
            return [f"重装有变化的定时任务没成功：{why}"]
        if res.get("results"):
            self.say("日程有变化，已对齐：" + "、".join(f"{r['name']}（{r['action']}）" for r in res["results"]))
        # 2 新代码读得了配置和任务清单
        rc, out, err = self.rizhi("jobs", "--json", timeout=120)
        if rc != 0:
            return [f"新版本读不了配置或任务清单（rizhi.py jobs）：{last_lines(err or out, 3)}"]
        # 3 体检：不许出现更新前没有的红
        rc, out, err = self.rizhi("doctor", "--json", "--skip", "adb")
        try:
            items = json.loads(out)["items"]
        except (ValueError, KeyError, TypeError):
            return [f"新版本的体检跑不起来（rizhi.py doctor）：{last_lines(err or out, 3)}"]
        if reds_before is not None:
            new = [f"[{i['group']}] {i['text']}" for i in items
                   if i.get("level") == "bad" and i.get("group") != "各条线运行" and self._norm(f"{i['group']}|{i['text']}") not in reds_before]
            if new:
                return ["体检出现了更新前没有的红：" + "；".join(new[:3])]
        # 4 冒烟：空 HOME 的新机器上各入口都能跑
        smoke = os.path.join(self.repo, "scripts", "sched", "smoke.py")
        if os.path.isfile(smoke):
            rc, out, err = self.runner([self.py, smoke, "all"], cwd=self.repo, env=self.child_env(), timeout=POST_TIMEOUT)
            if rc != 0:
                return ["冒烟没过（scripts/sched/smoke.py）：" + last_lines(out + "\n" + err, 4)]
        return []

    def _restart_services(self) -> None:
        """本地网页是常驻服务，进程里还是老代码：重启它换成新的。重启不成功不算更新失败（下次登录自然换）。"""
        rc, out, err = self.rizhi("schedule", "restart", timeout=120)
        if rc != 0:
            self.say("常驻的本地网页没能自动重启（下次登录或重启电脑后会换成新代码）：" + last_lines(err or out, 2))

    def _rollback(self, orig: str, cur_s: str, t_s: str, problems: list, base: dict) -> Outcome:
        why = "；".join(problems)
        left = self.changed_files()
        if left:            # 工作区在更新期间又被改了：reset --hard 会把那些改动一起丢掉，不动手
            return self._failed(cur_s, t_s, why, rolled_back=False, base=base,
                                extra=f"工作区现在有改动（{'、'.join(left[:5])}），自动退回会把它们丢掉，所以没退。请让你的 AI 处理：确认这些改动可以丢，再在 {self.repo} 里运行 git reset --hard {orig[:10]}。")
        rc, out, err = self.git("reset", "--hard", orig)
        if rc != 0 or self.head() != orig:
            return self._failed(cur_s, t_s, why, rolled_back=False, base=base,
                                extra=f"自动退回也没成功（{last_lines(err or out, 2)}）。请让你的 AI 处理：在 {self.repo} 里运行 git reset --hard {orig[:10]}。")
        rc, out, err = self.rizhi("schedule", "install", "--changed", "--json", timeout=300)       # 老代码把日程对齐回去
        if rc != 0:
            self.say("退回之后日程没能对齐回去：" + last_lines(err or out, 2) + f"（运行 {PY} rizhi.py schedule install 补上）")
        return self._failed(cur_s, t_s, why, rolled_back=True, base=base)

    def _failed(self, cur_s, t_s, why, *, rolled_back, base, extra="") -> Outcome:
        """rolled_back：True 已退回；None 根本没换成（什么都没变）；False 想退回但没退成。"""
        st = self.state
        st["failed"] = {"target": t_s, "at": self.stamp(), "reason": why, "rolled_back": rolled_back is not False}
        if rolled_back is False:
            text = f"日知更新到 {t_s} 没成功，而且没能自动退回。\n原因：{why}\n{extra}"
        else:
            did = f"已经自动退回 {cur_s}" if rolled_back else f"没有换成功，仍是 {cur_s}"
            text = (f"日知更新到 {t_s} 没成功，{did}，照常工作。\n原因：{why}\n"
                    f"这一版先不再自动重试；作者发新版会再试。想看细节，让你的 AI 看 {PY} rizhi.py update --check 和日志（{os.path.join(self.log_dir, 'update.log')}）。")
        self.notify(text, f"rizhi-update-failed-{t_s}-{self.today()}")
        return Outcome("failed" if rolled_back is not False else "failed-no-rollback", text, exit_code=1, data=dict(base, reason=why))

    def _success(self, cur_v, cur_s, t_v, t_s, t_name, notes, base) -> Outcome:
        st = self.state
        st.pop("failed", None)
        st.pop("blocked", None)
        st["current"] = t_s
        st["updated"] = {"from": cur_s, "to": t_s, "at": self.stamp()}
        if self.to:
            self._set_pin(t_v, t_name, (self.release_tags() or [None])[-1])
        else:
            st.pop("pinned", None)
        lines = [f"日知已{'退回' if t_v < cur_v else '更新'}：{cur_s} → {t_s}"]
        if t_v > cur_v:
            lines += ["", "更新说明", clip_notes(notes) if notes else "（这一版没有写更新说明。）"]
            app_line, _ = self._app_step(t_name, install=True)
            if app_line:
                lines += ["", app_line]
            lines += ["", f"觉得不对想退回：{PY} rizhi.py update --to v{cur_s}（退回后自动更新会暂停，恢复用 {PY} rizhi.py update）。"]
        else:
            lines += ["", f"自动更新已暂停，不会自己又更新上去。想恢复：{PY} rizhi.py update。"]
        text = "\n".join(lines)
        self.notify(text, f"rizhi-update-ok-{t_s}-{self.today()}")
        return Outcome("updated", text, data=dict(base, target=t_s, notes=notes))

    # ------------------------------------------------------------ App
    def _app_wanted(self) -> bool:
        return (not self.skip_app) and bool(self.cfg.get("lines.app", False)) and J.phone_registered(self.cfg)

    def _find_gh(self) -> str:
        return self.gh_path or shutil.which("gh", path=self.child_env().get("PATH", "")) or ""

    def phone_version(self):
        """手机上装的 App 版本 (versionName, versionCode)；手机没连上、读不出来返回 None。只读，不改手机。"""
        if self._phone_version is not None:
            return self._phone_version()
        try:
            import phone_conf as PC
            d = PC.device(required=False)
            target = PC.adb_target(d) if d.get("configured") else ""
            if not target:
                return None
            rc, out, _ = self.runner([self.cfg.tool("adb"), "-s", target, "shell", f"dumpsys package {PC.app_package()} | grep -E 'versionName|versionCode'"],
                                     timeout=40)
        except Exception:      # noqa: BLE001
            return None
        m = re.search(r"versionName=(\S+)", out) if rc == 0 else None
        if not m:
            return None
        c = re.search(r"versionCode=(\d+)", out)
        return m.group(1), int(c.group(1)) if c else 0

    def _with_app(self, oc: Outcome, tag: str) -> Outcome:
        """没有代码要更新（或只是检查）时顺带看一眼 App：有新版就装（检查时只说一声），结果接在消息后面；新情况单独通知一条。"""
        line, tell = self._app_step(tag, install=not self.check)
        if line:
            oc.message = (oc.message + "\n" + line).strip()
            if tell and not self.check:
                self.notify("日知手机 App：" + line, f"rizhi-update-app-{self.state.get('app', {}).get('release', '')}-{self.today()}")
        return oc

    @staticmethod
    def _once(app: dict, ver: str) -> bool:
        """同一个 App 版本的同一类提示只发一次。"""
        first = app.get("notified") != ver
        app["notified"] = ver
        return first

    def _app_step(self, tag: str, install: bool):
        """返回 (一句话 或 "", 是不是新情况值得单独通知)。所有失败都只写进状态，不影响代码更新的结果。"""
        if not tag or not self._app_wanted():
            return "", False
        app = self.state.setdefault("app", {})
        gh = self._find_gh()
        if not gh:
            app["note"] = "没找到 gh，没法取 App 安装包"
            return "", False
        rc, out, err = self.runner([gh, "release", "view", tag, "--json", "assets"], cwd=self.repo, env=self.child_env(), timeout=90)
        try:
            names = [a["name"] for a in json.loads(out)["assets"]]
        except (ValueError, KeyError, TypeError):
            app["note"] = f"读不到 Release {tag}：{last_lines(err or out, 2)}"
            return "", False
        apks = sorted((parse_ver(m.group(1)), n) for n in names for m in [APK_RE.fullmatch(n)] if m)
        if not apks:
            app["note"] = f"Release {tag} 里没有 App 安装包"
            return "", False
        apk_v, apk_name = apks[-1]
        new_s = fmt_ver(apk_v)
        app["release"] = new_s
        phone = self.phone_version()
        if phone is None:
            app["note"] = "手机没连上，这次没核对 App 版本"
            return "", False
        old_s = phone[0]
        app["phone"] = old_s
        app.pop("note", None)
        if (parse_ver(old_s) or ()) >= apk_v:
            app.pop("pending", None)                       # 主人点了安装（或本来就是新的）
            return "", False
        pend = app.get("pending") or {}
        waiting = pend.get("version") == new_s
        if waiting and (pend.get("n", 1) >= APP_PUSH_MAX or self._days_since(pend.get("at")) < APP_REPUSH_DAYS):
            app["note"] = f"App 新版 {new_s} 已推到手机，等主人在手机上点一下安装"
            return (f"手机上的 App 有新版 {new_s}，已经推到手机，手机上点一下安装。", False) if not install else ("", False)
        if not install:
            return f"手机上的 App 有新版 {new_s}（手机上是 {old_s}），更新时会自动装。", False
        if not self._app_update_supported():
            return f"App 有新版 {new_s}（手机上是 {old_s}），这次还不能自动装，下次更新时再装。", self._once(app, new_s)
        return self._install_apk(gh, tag, apk_name, new_s, old_s, app)

    def _app_update_supported(self) -> bool:
        """scripts/app.py 有没有 update 子命令（App 那块做完才有）：问它的 --help，退出码 0 才算有。"""
        script = os.path.join(self.repo, "scripts", "app.py")
        return os.path.isfile(script) and self.runner([self.py, script, "update", "--help"], cwd=self.repo, env=self.child_env(), timeout=60)[0] == 0

    def _install_apk(self, gh: str, tag: str, apk_name: str, new_s: str, old_s: str, app: dict):
        cache = os.path.join(self.cfg.path("paths.state_dir"), "update-cache", tag)
        shutil.rmtree(cache, ignore_errors=True)
        try:
            os.makedirs(cache, exist_ok=True)
            rc, out, err = self.runner([gh, "release", "download", tag, "--pattern", "rizhi-recorder-*.apk", "--dir", cache, "--clobber"],
                                       cwd=self.repo, env=self.child_env(), timeout=600)
            apk = os.path.join(cache, apk_name)
            if rc != 0 or not os.path.isfile(apk) or os.path.getsize(apk) == 0:
                app["note"] = f"App 安装包没下下来：{last_lines(err or out, 2)}"
                return f"App 有新版 {new_s}（手机上是 {old_s}），但安装包没下载成功，下次更新时再装。", self._once(app, new_s)
            env = self.child_env()
            dev = str(self.cfg.get("devices.default", "") or "")
            if dev:
                env.setdefault("PHONE_ID", dev)
            rc, out, err = self.runner([self.py, os.path.join(self.repo, "scripts", "app.py"), "update", "--apk", apk], cwd=self.repo, env=env, timeout=600)
            if rc == APP_WAIT_RC:                          # 已推到手机，系统要主人确认：电脑这边没法读回版本，等下次更新时再核对
                prev = app.get("pending") or {}
                app["pending"] = {"version": new_s, "at": self.stamp(), "n": prev.get("n", 0) + 1 if prev.get("version") == new_s else 1}
                app["note"] = f"App 新版 {new_s} 已推到手机，等主人在手机上点一下安装"
                return f"App 新版 {new_s} 已经推到手机上（原来是 {old_s}），手机上点一下安装。", True
            now = self.phone_version() if rc == 0 else None
            if rc == 0 and now and parse_ver(now[0]) == parse_ver(new_s):
                app.update(phone=now[0], installed=self.stamp())
                app.pop("note", None)
                app.pop("pending", None)
                return f"手机上的 App 已更新到 {new_s}（原来是 {old_s}）。", True
            why = last_lines(err or out, 2) if rc != 0 else f"装完读回来手机上的版本是 {now[0] if now else '读不出来'}"
            app["note"] = f"App 没装成：{why}"
            return f"App 有新版 {new_s}（手机上是 {old_s}），这次没装成（{why}），下次更新时再装。", self._once(app, new_s)
        finally:
            shutil.rmtree(cache, ignore_errors=True)


def run_cli(cfg, *, check=False, to="", scheduled=False, as_json=False, skip_app=False, **kw) -> int:
    """`rizhi.py update` 的入口。返回退出码。"""
    oc = Updater(cfg, check=check, to=to, scheduled=scheduled, as_json=as_json, skip_app=skip_app, **kw).run()
    if as_json:
        print(json.dumps({"result": oc.result, "message": oc.message, "exit_code": oc.exit_code, **oc.data}, ensure_ascii=False, indent=2))
    return oc.exit_code
