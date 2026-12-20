"""Read-only tools. Nothing here changes system state."""
import os

import psutil


def system_status() -> dict:
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    gb = lambda n: round(n / 1024**3, 2)
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_total_gb": gb(vm.total),
        "ram_available_gb": gb(vm.available),
        "ram_percent": vm.percent,
        "swap_used_gb": gb(sw.used),
        "swap_total_gb": gb(sw.total),
    }


def find_port(port: int) -> dict:
    hits = []
    for c in psutil.net_connections(kind="inet"):
        if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN:
            name = None
            if c.pid:
                try:
                    name = psutil.Process(c.pid).name()
                except psutil.Error:
                    pass
            hits.append({"pid": c.pid, "process": name, "address": c.laddr.ip})
    return {"port": port, "listening": hits}  # empty list = port is free


def _pressure(path: str = "/proc/pressure/memory") -> dict:
    """PSI: share of time tasks stalled on memory (avg10 = last 10 s). Empty if unsupported."""
    out = {}
    try:
        for line in open(path):
            kind, *fields = line.split()
            out[kind] = {k: float(v) for k, v in (f.split("=") for f in fields) if k.startswith("avg")}
    except OSError:
        pass
    return out


def _sysctl(name: str):
    try:
        return int(open("/proc/sys/" + name.replace(".", "/")).read())
    except (OSError, ValueError):
        return None


def memory_report(top: int = 5) -> dict:
    """RAM/swap totals, memory pressure, key tunables and the biggest apps by RSS.
    Processes are grouped by name (a browser is one line, not 40)."""
    top = max(1, min(int(top), 20))
    mb = lambda n: round(n / 1024**2)
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    groups: dict[str, list] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        mi = p.info["memory_info"]
        if mi:
            g = groups.setdefault(p.info["name"] or "?", [0, 0])
            g[0] += mi.rss
            g[1] += 1
    biggest = sorted(groups.items(), key=lambda kv: kv[1][0], reverse=True)[:top]
    try:
        zram = [d for d in os.listdir("/sys/block") if d.startswith("zram")]
    except OSError:
        zram = []
    return {
        "ram_total_mb": mb(vm.total), "ram_available_mb": mb(vm.available),
        "swap_total_mb": mb(sw.total), "swap_used_mb": mb(sw.used),
        "zram_devices": zram,
        "pressure": _pressure(),
        "swappiness": _sysctl("vm.swappiness"), "page_cluster": _sysctl("vm.page-cluster"),
        "top_by_rss": [{"name": n, "rss_mb": mb(rss), "processes": c} for n, (rss, c) in biggest],
    }


READONLY_TOOLS = {"system_status": system_status, "find_port": find_port,
                  "memory_report": memory_report}

READONLY_SCHEMAS = [
    {"type": "function", "function": {
        "name": "system_status",
        "description": "Get current CPU, RAM and swap usage of this machine.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "find_port",
        "description": "Find which process is listening on a TCP port.",
        "parameters": {"type": "object",
                       "properties": {"port": {"type": "integer", "description": "Port number"}},
                       "required": ["port"]}}},
    {"type": "function", "function": {
        "name": "memory_report",
        "description": "Detailed memory report: RAM, swap, memory pressure, swappiness and the apps using the most RAM.",
        "parameters": {"type": "object",
                       "properties": {"top": {"type": "integer", "description": "How many top apps (default 5)"}}}}},
]
