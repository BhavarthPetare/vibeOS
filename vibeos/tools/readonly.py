"""Read-only tools. Nothing here changes system state."""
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


READONLY_TOOLS = {"system_status": system_status, "find_port": find_port}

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
]
