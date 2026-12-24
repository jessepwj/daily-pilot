"""Atomic full-stack updater: code + Python deps + AI skills + config schema + APK/plfd + rollback."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from daily_pilot import REPO_ROOT, __version__
from daily_pilot.config import (
    bin_dir,
    home_dir,
    load_config,
    load_state,
    migrate_config,
    update_state,
)
from daily_pilot.skill_sync import install_skills
from daily_pilot.version_check import (
    compute_deps_hash,
    fetch_remote_manifest,
    is_newer,
    refresh_cache,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_or_copy(url_or_path: str, dest: Path, expected_sha256: str = "") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    if url_or_path.startswith(("http://", "https://")):
        from daily_pilot.net import open_url

        with open_url(url_or_path, timeout=60) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out)
    else:
        src = Path(url_or_path).expanduser()
        shutil.copy2(src, tmp)

    if expected_sha256:
        actual = _sha256_file(tmp)
        if actual.lower() != expected_sha256.lower():
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"SHA256 mismatch for {dest.name}: got {actual}, expected {expected_sha256}")
    tmp.replace(dest)
    return dest


def _is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


def _run_git(args: list[str], cwd: Path = REPO_ROOT, timeout: float = 300) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            # a download is given up when nothing at all comes for a minute, not because it is slow
            ["git", "-c", "core.quotepath=false", "-c", "http.lowSpeedLimit=1", "-c", "http.lowSpeedTime=60", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",          # paths come back as UTF-8 (quotepath off), whatever the system's code page
            errors="replace",
            timeout=timeout,
            env={**os.environ, "LC_ALL": "C", "LANGUAGE": "C"},     # messages in English: _UNREACHABLE reads them
        )
    except (subprocess.TimeoutExpired, OSError) as exc:     # a slow network or no git: a failed step, not a crash
        return subprocess.CompletedProcess(["git", *args], 124, "", f"git {' '.join(args[:2])} 没完成：{exc}")


# GitHub could not be reached at all (not: it answered with an error, or its certificate looked wrong)
_UNREACHABLE = ("could not resolve host", "failed to connect", "could not connect", "timed out", "没完成", "connection reset",
                "connection refused", "connection closed", "recv failure", "ssl_error_syscall", "early eof", "operation too slow")


FETCH_SECONDS = 480        # origin and two mirrors, each this long, still end before the update lock counts as stale


def _as_published(head: str) -> bool:
    """A release install that is exactly what the project published: the commit `git clone --depth 1` began with, or the
    release it was last moved to. Nothing was committed here, so the next release can simply take its place."""
    from daily_pilot.autoupdate import is_release_install

    if not head or not is_release_install():
        return False
    if _run_git(["rev-parse", "-q", "--verify", f"refs/tags/v{__version__}^{{commit}}"]).stdout.strip() == head:
        return True
    try:
        return head in (REPO_ROOT / _run_git(["rev-parse", "--git-path", "shallow"]).stdout.strip()).read_text().split()
    except OSError:
        return False


def _fetch(target_tag: str = "", light: bool = False) -> tuple[subprocess.CompletedProcess[str], str]:
    """origin first. Only when GitHub cannot be reached at all, the one release tag is fetched through a mirror (as
    downloads are). `light`: only the files of that one release, not the history of every release behind it (1 MB
    instead of 16 to 50). One tag alone goes into a ref of its own: no local tag is overwritten.
    Returns (result, ref to move to or "")."""
    local = f"refs/daily-pilot/incoming/{target_tag}"
    one = ["fetch", "--no-tags", *(["--depth", "1"] if light else [])]

    def only_the_release(source: str) -> subprocess.CompletedProcess[str]:
        res = _run_git([*one, source, f"+refs/tags/{target_tag}:{local}"], timeout=FETCH_SECONDS)
        cur = f"v{__version__}"
        # the release running now as well, if its tag is not here (only created, never overwritten) and files differ:
        # telling apart what an old tarball update left needs it
        if res.returncode == 0 and _run_git(["rev-parse", "-q", "--verify", f"refs/tags/{cur}"]).returncode != 0 \
                and _run_git(["status", "--porcelain"]).stdout.strip():
            _run_git([*one, source, f"refs/tags/{cur}:refs/tags/{cur}"], timeout=FETCH_SECONDS)
        return res

    if light:
        res = only_the_release("origin")
        if res.returncode == 0:
            return res, local
    else:
        res = _run_git(["fetch", "--tags", "origin"], timeout=FETCH_SECONDS)
    if res.returncode == 0 or not target_tag or not any(k in (res.stderr or "").lower() for k in _UNREACHABLE):
        return res, ""
    url = _run_git(["remote", "get-url", "origin"]).stdout.strip()
    if url.startswith("git@github.com:"):
        url = "https://github.com/" + url.split(":", 1)[1]
    if not url.startswith("https://github.com/"):
        return res, ""
    from daily_pilot.net import github_mirrors

    for m in github_mirrors():
        alt = only_the_release(m + url)
        if alt.returncode == 0:
            return alt, local
    return res, ""


def _left_by_tarball_update(lines: list[str]) -> list[str] | None:
    """Earlier versions updated git clones from the release tarball, which leaves the clone's files at the release
    they were updated to while git still sits on the older commit. When every changed or new file is exactly what the
    tag of the version running now has, those changes are that update and nothing of the person's own: return the
    paths, so they can be put back and git can move forward. None = something else is in the way (left alone)."""
    tag = f"v{__version__}"
    if _run_git(["rev-parse", "-q", "--verify", f"refs/tags/{tag}"]).returncode != 0:
        return None
    paths = []
    for ln in lines:
        code, path = ln[:2], ln[3:].strip().strip('"')
        if not path or "->" in path or code not in (" M", "??", " D"):
            return None
        if code == " D":                   # gone here (not staged) and not in that release either: the update removed it
            listed = _run_git(["ls-tree", "--name-only", tag, "--", path])
            if listed.returncode != 0 or listed.stdout.strip():      # in that release, or cannot tell: not ours
                return None
        else:
            want = _run_git(["rev-parse", "-q", "--verify", f"{tag}:{path}"])
            have = _run_git(["hash-object", "--", path])
            if want.returncode != 0 or have.returncode != 0 or want.stdout.strip() != have.stdout.strip():
                return None
        paths.append(path)
    return paths


def _update_code_git(target_tag: str = "") -> dict[str, Any]:
    head_before = _run_git(["rev-parse", "HEAD"]).stdout.strip()
    light = bool(target_tag) and _as_published(head_before)
    fetch, incoming = _fetch(target_tag, light)
    if fetch.returncode != 0:
        return {"ok": False, "method": "git", "error": fetch.stderr.strip(), "head_before": head_before}
    ref = incoming or target_tag or "origin/main"
    # nothing is touched unless it is a plain step forward, or nothing was ever committed here, to something that is here
    if _run_git(["rev-parse", "-q", "--verify", f"{ref}^{{commit}}"]).returncode != 0:
        return {"ok": False, "method": "git", "error": f"取不到 {ref}（网络或仓库地址的问题），这次没更新", "head_before": head_before}
    if _run_git(["merge-base", "--is-ancestor", ref, "HEAD"]).returncode == 0:
        return {"ok": True, "method": "git", "head_before": head_before, "head_after": head_before, "changed": False}
    if not light and _run_git(["merge-base", "--is-ancestor", "HEAD", ref]).returncode != 0:
        return {"ok": False, "method": "git", "blocked": True, "head_before": head_before,
                "error": f"这份代码不在 {ref} 的来路上（自己提交过东西或换过分支），没法直接往前走，已停下。"}
    status = _run_git(["status", "--porcelain", "--untracked-files=all"])
    if status.returncode != 0:
        return {"ok": False, "method": "git", "error": status.stderr.strip()}
    lines = [ln for ln in status.stdout.splitlines() if ln.strip()]
    if lines:
        ours = _left_by_tarball_update(lines)
        if ours is None:
            return {
                "ok": False,
                "method": "git",
                "blocked": True,
                "error": "工作区存在未提交改动，已阻止覆盖。请先提交/暂存或使用干净安装目录。",
            }
        tracked = [p for ln, p in zip(lines, ours) if ln[:2] in (" M", " D")]
        if tracked:
            back = _run_git(["checkout", "HEAD", "--", *tracked])
            if back.returncode != 0:          # could not put them back: leave everything else as it is
                return {"ok": False, "method": "git", "head_before": head_before,
                        "error": "没能把上次更新留下的文件放回去，这次没更新：" + (back.stderr or back.stdout).strip()[-300:]}
        for ln, p in zip(lines, ours):
            if ln[:2] == "??":
                try:
                    (REPO_ROOT / p).unlink()
                except OSError:
                    pass

    merge = _run_git(["reset", "--hard", ref] if light else ["merge", "--ff-only", ref])      # the tree is clean here either way
    if merge.returncode != 0:
        if head_before:
            _run_git(["reset", "--hard", head_before])   # the tree was clean (or held only what an old update left): do not leave it half moved
        return {
            "ok": False,
            "method": "git",
            "error": merge.stderr.strip() or merge.stdout.strip(),
            "head_before": head_before,
        }
    head_after = _run_git(["rev-parse", "HEAD"]).stdout.strip()
    if incoming:                       # keep the release's tag like a normal fetch would (created only, never moved)
        _run_git(["update-ref", f"refs/tags/{target_tag}", head_after, ""])
        _run_git(["update-ref", "-d", incoming])
    return {
        "ok": True,
        "method": "git",
        "head_before": head_before,
        "head_after": head_after,
        "changed": head_before != head_after,
    }


def _update_code_tarball(tarball_url: str, expected_sha256: str = "") -> dict[str, Any]:
    """Fallback update for non-git installs (e.g., ZIP/tarball users)."""
    with tempfile.TemporaryDirectory(prefix="dp-upd-") as td:
        td_path = Path(td)
        archive = _download_or_copy(tarball_url, td_path / "release.tar.gz", expected_sha256)
        extract_dir = td_path / "extract"
        extract_dir.mkdir()
        with tarfile.open(archive, "r:gz") as tf:
            tf.extractall(extract_dir, filter="data")
        roots = [p for p in extract_dir.iterdir() if p.is_dir()]
        src_root = roots[0] if len(roots) == 1 else extract_dir

        backup_dir = home_dir() / "update-backup"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        backup_dir.mkdir(parents=True)

        # VERSION last: a running Hub takes a new number for the sign that everything else is in place (hub/server.py).
        managed = ("daily_pilot", "skills", "scripts", "docs", "AGENTS.md", "CLAUDE.md", "README.md", "THIRD_PARTY_NOTICES.md",
                   "requirements.txt", "requirements-wechat.txt", "requirements-local-asr.txt", "requirements-voiceprint.txt", "VERSION")

        def put(src: Path, dst: Path) -> None:
            if dst.is_dir():
                shutil.rmtree(dst)
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
                os.utime(dst)  # now, not when it was packed

        for item in managed:
            dst = REPO_ROOT / item
            if dst.exists():
                if dst.is_dir():
                    shutil.copytree(dst, backup_dir / item)
                else:
                    shutil.copy2(dst, backup_dir / item)
        try:
            for item in managed:
                if (src_root / item).exists():
                    put(src_root / item, REPO_ROOT / item)
        except Exception as exc:
            # Roll back immediately
            for item in managed:
                if (backup_dir / item).exists():
                    put(backup_dir / item, REPO_ROOT / item)
            return {"ok": False, "method": "tarball", "error": str(exc), "rolled_back": True}
    return {"ok": True, "method": "tarball", "changed": True}


def _sync_python_deps(include_wechat: bool = False) -> dict[str, Any]:
    """Install/update Python dependencies when requirements hash changes."""
    st = load_state()
    new_hash = compute_deps_hash()
    old_hash = st.get("deps_hash", "")
    reqs = [REPO_ROOT / "requirements.txt"]
    if include_wechat and (REPO_ROOT / "requirements-wechat.txt").exists():
        reqs.append(REPO_ROOT / "requirements-wechat.txt")

    has_packages = False
    for r in reqs:
        if r.exists():
            for line in r.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    has_packages = True
                    break

    if not has_packages or new_hash == old_hash:
        update_state(deps_hash=new_hash)
        return {"ok": True, "skipped": True, "deps_hash": new_hash}

    cmd = [sys.executable, "-m", "pip", "install", "--quiet"]
    for r in reqs:
        cmd.extend(["-r", str(r)])
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=300)
    if proc.returncode != 0 and "No module named pip" in proc.stderr and (uv := shutil.which("uv")):  # uv makes environments without it
        proc = subprocess.run([uv, "pip", "install", "--quiet", "--python", sys.executable, *cmd[5:]], capture_output=True, text=True, errors="replace", timeout=300)
    if proc.returncode != 0:
        return {"ok": False, "error": proc.stderr.strip() or proc.stdout.strip()}
    update_state(deps_hash=new_hash)
    return {"ok": True, "skipped": False, "deps_hash": new_hash}


def _download_android_artifacts(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts = manifest.get("artifacts", {})
    downloaded: dict[str, Any] = {}
    bdir = bin_dir()

    for key, fname in (("companion_apk", "daily-pilot-companion.apk"), ("plfd_jar", "plfd.jar")):
        info = artifacts.get(key)
        if not isinstance(info, dict) or not info.get("url"):
            continue
        dest = bdir / fname
        _download_or_copy(info["url"], dest, info.get("sha256", ""))
        downloaded[key] = {
            "path": str(dest),
            "version": info.get("version", manifest.get("version", "")),
            "sha256": _sha256_file(dest),
        }
    return downloaded


def _smoke_new_code() -> dict[str, Any]:
    """The code that was just put in place can at least be imported by a fresh interpreter."""
    try:
        out = subprocess.run(
            [sys.executable, "-c", "import daily_pilot.cli as c, daily_pilot.updater, daily_pilot.autoupdate; c.build_parser(); print('smoke-ok')"],
            cwd=str(Path.home()), capture_output=True, text=True, timeout=120,
            env={**os.environ, "PYTHONPATH": str(REPO_ROOT), "DAILY_PILOT_NO_BG_UPDATE_CHECK": "1"},
        )
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if out.returncode == 0 and "smoke-ok" in out.stdout:
        return {"ok": True}
    lines = [ln.strip() for ln in (out.stderr or out.stdout).splitlines() if ln.strip()]
    return {"ok": False, "error": " | ".join(lines[-3:])[:300] or f"退出码 {out.returncode}"}      # the last lines of the traceback: where and what


def version_on_disk() -> str:
    try:
        return (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _post_code_in_fresh_interpreter() -> dict[str, Any]:
    """Config migration and the skills, run by the NEW code (this process still has the old one loaded: a schema or
    installer change in the release would otherwise be applied by yesterday's logic)."""
    code = ("import json\n"
            "from daily_pilot.config import migrate_config\n"
            "from daily_pilot.skill_sync import install_skills\n"
            "print('@@' + json.dumps({'config': migrate_config(), 'skills': install_skills()}, ensure_ascii=False, default=str))\n")
    try:
        out = subprocess.run([sys.executable, "-c", code], cwd=str(Path.home()), capture_output=True, text=True, timeout=300,
                             env={**os.environ, "PYTHONPATH": str(REPO_ROOT)})
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    for ln in out.stdout.splitlines():
        if ln.startswith("@@"):
            try:
                return {"ok": True, **json.loads(ln[2:])}
            except ValueError:
                break
    lines = [x.strip() for x in (out.stderr or out.stdout).splitlines() if x.strip()]
    return {"ok": False, "error": " | ".join(lines[-3:])[:300] or f"退出码 {out.returncode}"}


def run_full_update(
    manifest_url: str | None = None,
    dry_run: bool = False,
    skip_code: bool = False,
    push_phone: bool = True,
) -> dict[str, Any]:
    """Execute one-click full-stack update across code, deps, skills, config, and phone artifacts."""
    cfg = load_config()
    manifest = fetch_remote_manifest(manifest_url=manifest_url, timeout=15.0)
    remote_ver = str(manifest.get("version", __version__))

    report: dict[str, Any] = {
        "ok": True,
        "current_version": __version__,
        "target_version": remote_ver,
        "dry_run": dry_run,
        "steps": {},
    }

    if dry_run:
        report["steps"]["plan"] = {
            "code_needs_update": is_newer(remote_ver, __version__),
            "artifacts": list((manifest.get("artifacts") or {}).keys()),
            "will_sync_skills": True,
            "will_migrate_config": True,
        }
        return report

    head_before = ""
    code_changed = False
    if not skip_code and is_newer(remote_ver, __version__):
        tarball = (manifest.get("artifacts") or {}).get("source_tarball")
        # A git clone updates with git, whatever else the release offers: the source tarball would overwrite only the
        # product folders (not engine/, apps/, docs/ ...), leave the clone out of step with itself, and run over any
        # local changes that git would have stopped at
        if _is_git_repo(REPO_ROOT):
            res = _update_code_git(manifest.get("tag", ""))
            head_before = res.get("head_before", "")
            code_changed = bool(res.get("changed"))
            report["steps"]["code"] = res
            if not res.get("ok"):
                report["ok"] = False
                return report

        else:
            # Support non-git ZIP/tarball installs seamlessly via manifest source_tarball or GitHub tag archive
            tb_url = ""
            tb_sha = ""
            if isinstance(tarball, dict) and tarball.get("url"):
                tb_url = str(tarball["url"])
                tb_sha = str(tarball.get("sha256", ""))
            else:
                repo = str(manifest.get("repo") or cfg.get("update", {}).get("github_repo", "jessepwj/daily-pilot"))
                tag = str(manifest.get("tag") or f"v{remote_ver}")
                tb_url = f"https://github.com/{repo}/archive/refs/tags/{tag}.tar.gz"
            res = _update_code_tarball(tb_url, tb_sha)
            code_changed = bool(res.get("changed"))
            report["steps"]["code"] = res
            if not res.get("ok"):
                report["ok"] = False
                return report
    else:
        report["steps"]["code"] = {"ok": True, "skipped": True, "reason": "up_to_date_or_skipped"}

    try:
        # 2. Sync Python deps, then make sure the new code starts with them: until here a failure puts the old code back
        include_wx = bool(cfg.get("wechat", {}).get("enabled")) and os.name == "nt"
        deps_res = _sync_python_deps(include_wechat=include_wx)
        report["steps"]["deps"] = deps_res
        if not deps_res.get("ok"):
            raise RuntimeError(f"Dependency sync failed: {deps_res.get('error')}")
        if code_changed and head_before and _is_git_repo(REPO_ROOT):
            smoke = _smoke_new_code()
            report["steps"]["smoke"] = smoke
            if not smoke["ok"]:
                raise RuntimeError(f"新版代码自检没过：{smoke['error']}")
    except Exception as exc:
        report["ok"] = False
        report["error"] = str(exc)
        if code_changed and head_before and _is_git_repo(REPO_ROOT):
            rb = _run_git(["reset", "--hard", head_before])
            report["rolled_back"] = rb.returncode == 0
        return report

    # From here the new code is in place and starts. A step that fails is reported (`warnings`) and picked up again by
    # the next run (the skills and the phone app are compared with the code); it never takes the code back.
    warnings: list[str] = []

    def step(name: str, fn: Any) -> dict[str, Any]:
        try:
            res = fn()
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        report["steps"][name] = res
        if isinstance(res, dict) and res.get("ok") is False:
            warnings.append(f"{name}：{res.get('error') or '没做成'}")
        return res

    # 3-4. Migrate config schema + sync ALL installed AI skills (by the new code when the code changed)
    if code_changed:
        post = _post_code_in_fresh_interpreter()
        report["steps"]["config"] = post.get("config") if post.get("ok") else post
        report["steps"]["skills"] = post.get("skills") if post.get("ok") else post
        if not post.get("ok"):
            warnings.append(f"配置迁移和技能同步：{post.get('error')}")
    else:
        step("config", migrate_config)
        step("skills", install_skills)

    # 5. Download Android APK & plfd.jar artifacts
    dl = step("artifacts", lambda: _download_android_artifacts(manifest))
    if "plfd_jar" in dl:
        update_state(downloaded_plfd_version=dl["plfd_jar"]["version"])

    if "companion_apk" in dl:
        apk_ver = dl["companion_apk"]["version"]
        apk_path = dl["companion_apk"]["path"]
        update_state(downloaded_apk_version=apk_ver)
        pushed = False
        push_info: dict[str, Any] = {"pushed": False}
        confirmed_version = apk_ver
        already = str(load_state().get("installed_apk_version") or "")
        if apk_ver and already and (already == apk_ver or is_newer(already, apk_ver)):
            confirmed_version = already
            push_info = {"pushed": False, "skipped": True, "reason": f"已记录手机 App 版本 {already}，无需安装 {apk_ver}"}
            push_phone = False
            pushed = True
        if push_phone:
            try:
                from daily_pilot.phone.adb import connected_registered_serial, list_connected_devices
                from daily_pilot.phone.bridge import bridge_push_apk
                from daily_pilot.phone.companion import install_apk

                devs = [d["serial"] for d in list_connected_devices() if d.get("state") == "device"]
                mine = connected_registered_serial() if devs else ""
                if devs and mine not in devs:
                    push_info = {"pushed": False, "hint": "暂时无法确认哪部手机已配对，等确认设备后再更新。"}
                elif mine:
                    from daily_pilot.phone.companion import installed_app_version

                    on_phone = installed_app_version(mine)
                    if on_phone and (on_phone == apk_ver or is_newer(on_phone, apk_ver)):
                        confirmed_version = on_phone
                        push_info = {"pushed": False, "skipped": True, "reason": f"手机 App 已是 {on_phone}，无需安装 {apk_ver}"}
                        pushed = True
                    else:
                        push_info = install_apk(apk_path, serial=mine)
                        pushed = bool(push_info.get("ok"))
                else:
                    # Zero-USB wireless OTA fallback over Companion Bridge (LAN or Tailscale!)
                    from daily_pilot.phone.bridge import bridge_update_status

                    cur = bridge_update_status()
                    on_phone = str(cur.get("installed_name") or "") if cur.get("ok") else ""
                    if on_phone and (on_phone == apk_ver or is_newer(on_phone, apk_ver)):
                        confirmed_version = on_phone
                        push_info = {"pushed": False, "skipped": True, "reason": f"手机 App 已是 {on_phone}，无需安装 {apk_ver}"}
                        pushed = True
                    else:
                        br = bridge_push_apk(apk_path, expected_version=apk_ver)
                        if br.get("outcome") == "failed" and bridge_update_status().get("silent_allowed") is False:
                            # the system refused an install without a tap (some phones do, e.g. Xiaomi HyperOS); the app has noted
                            # that and asks the person the normal way from now on: send it once more
                            br = bridge_push_apk(apk_path, expected_version=apk_ver)
                        if not br.get("ok"):
                            push_info = {"pushed": False, "error": str(br.get("error") or (br.get("updater") or {}).get("error") or "")}
                        elif br.get("outcome") in ("installed", "handed_over"):
                            push_info = br
                            pushed = True
                        else:
                            # handed to the phone but not installed: the system waits for a tap (needs_tap), or said no, or no answer yet.
                            # It stays pending and is checked again next time; it is not recorded as installed
                            push_info = {**br, "ok": False, "pushed": False, "pending": True, "needs_tap": br.get("outcome") == "needs_tap"}
            except Exception as exc:
                push_info = {"pushed": False, "error": str(exc)}
        if pushed:
            update_state(installed_apk_version=confirmed_version, pending_phone_apk_update="")
        else:
            update_state(pending_phone_apk_update=apk_ver)
            push_info["pending"] = True
            if not push_info.get("hint"):
                push_info["hint"] = "手机当前未连接，新版 APK 已下载好，下次连接手机运行 `daily-pilot phone setup` 即可一键推送。"
        report["steps"]["phone_apk"] = push_info

    # 6. New code: the full tier realigns the scheduled jobs it installed (never touches hand-made ones)
    if code_changed:
        def realign() -> dict[str, Any]:
            from daily_pilot.full_tier import after_update

            return after_update()

        step("full_tier", realign)

    # Refresh local version cache
    try:
        refresh_cache(manifest_url=manifest_url, timeout=5.0)
    except Exception:
        pass
    report["version_on_disk"] = version_on_disk()
    if warnings:
        report["warnings"] = warnings
    return report
