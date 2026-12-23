"""Downloads that must also work where github.com is slow or blocked.

Every download from GitHub goes through `open_url`: the real address first, then the same address
behind each configured mirror. Nothing here is needed for a normal install (the phone app ships in
`prebuilt/` and the base CLI has no dependencies); it only matters for updates and optional extras.

Config: `update.github_mirrors` (list of prefixes, `[]` turns mirrors off).
Env:    `DAILY_PILOT_GITHUB_MIRROR` (comma separated prefixes tried first, or `off`).
"""

from __future__ import annotations

import os
import shutil
import urllib.request
from pathlib import Path
from typing import Any

from daily_pilot import __version__

DEFAULT_GITHUB_MIRRORS = ["https://ghfast.top/"]
DIRECT_ONLY = False      # set by the unattended background update: github.com only, no third-party mirror in the way of its code
_MIRRORED_HOSTS = ("https://github.com/", "https://raw.githubusercontent.com/", "https://objects.githubusercontent.com/")


def github_mirrors() -> list[str]:
    if DIRECT_ONLY:
        return []
    env = os.environ.get("DAILY_PILOT_GITHUB_MIRROR", "").strip()
    if env.lower() in ("off", "none", "0"):
        return []
    try:
        from daily_pilot.config import load_config

        configured = (load_config().get("update") or {}).get("github_mirrors")
    except Exception:
        configured = None
    mirrors = [m.strip() for m in env.split(",") if m.strip()]
    mirrors += list(configured) if isinstance(configured, list) else DEFAULT_GITHUB_MIRRORS
    out: list[str] = []
    for m in mirrors:
        m = m if m.endswith("/") else m + "/"
        if m.startswith("https://") and m not in out:
            out.append(m)
    return out


_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def open_local(req: urllib.request.Request, timeout: float) -> Any:
    """Ask a program on this computer. With `http_proxy` set for the terminal, the usual way would hand the request, and the
    secret in it, to the proxy."""
    return _DIRECT.open(req, timeout=timeout)


def candidate_urls(url: str) -> list[str]:
    """The address itself, then the mirrored forms (only for hosts mirrors actually proxy)."""
    if not url.startswith(_MIRRORED_HOSTS):
        return [url]
    return [url] + [m + url for m in github_mirrors()]


def open_url(url: str, timeout: float = 60.0, headers: dict[str, str] | None = None) -> Any:
    """`urllib.request.urlopen` with mirror fallback. The response gets `.dp_via` = the address that answered."""
    hdrs = {"User-Agent": f"daily-pilot/{__version__}", **(headers or {})}
    last: Exception | None = None
    for cand in candidate_urls(url):
        try:
            resp = urllib.request.urlopen(urllib.request.Request(cand, headers=hdrs), timeout=timeout)
            resp.dp_via = cand
            return resp
        except Exception as exc:  # try the next address
            last = exc
    raise last if last else RuntimeError(f"no address to try for {url}")


def download(url: str, dest: Path, timeout: float = 60.0) -> dict[str, Any]:
    """Download to `dest` atomically. Returns {"path", "via", "mirrored"}; raises on failure."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with open_url(url, timeout=timeout) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out)
            via = getattr(resp, "dp_via", url)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"path": str(dest), "via": via, "mirrored": via != url}
