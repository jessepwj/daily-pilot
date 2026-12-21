"""PC remote control host management (powered by OpenUU v0.12.3 MIT)."""

from daily_pilot.pc.host import (
    OPENUU_PORT,
    OPENUU_VERSION,
    ensure_host_configured,
    filter_lan_ips,
    find_openuu_host,
    install_openuu_host,
    pair_with_phone,
    pc_status,
    setup_pc_remote,
    start_openuu_host,
    stop_openuu_host,
)

__all__ = [
    "OPENUU_PORT",
    "OPENUU_VERSION",
    "ensure_host_configured",
    "filter_lan_ips",
    "find_openuu_host",
    "install_openuu_host",
    "pair_with_phone",
    "pc_status",
    "setup_pc_remote",
    "start_openuu_host",
    "stop_openuu_host",
]
