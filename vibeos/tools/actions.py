"""State-changing tools with confirm-before-run.

The model only PROPOSES (propose_*). Nothing runs until a human approves
the plan via run_pending(). Commands are lists (no shell), so the model
can't smuggle extra commands through an argument. Every decision is logged.
"""
import os
import re
import subprocess
from dataclasses import dataclass, field

import psutil

from .. import audit

# Never kill these, even if the user (or model) asks.
PROTECTED_PROCS = {
    "systemd", "init", "sshd", "Xorg", "Xwayland", "gnome-shell", "gdm", "gdm3",
    "dbus-daemon", "NetworkManager", "pipewire", "wireplumber", "claude",
}
# Debian package names: lowercase letters, digits, + - . ; must start alnum.
PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]{1,63}$")


@dataclass
class Action:
    kind: str
    summary: str          # one line a human can read
    cmd: list = field(default_factory=list)   # exact argv that will run
    risk: str = "low"
    pid: int | None = None
    create_time: float | None = None   # guards against PID reuse
    steps: list = field(default_factory=list)  # [(argv, stdin_text|None)]; empty = just `cmd`
    undo: str = ""        # how to reverse it, shown before the human decides


PENDING: list[Action] = []

ZRAM_CONF_PATH = "/etc/systemd/zram-generator.conf"
ZRAM_CONF = """# written by vibeOS
[zram0]
zram-size = ram / 2
compression-algorithm = zstd
swap-priority = 100
"""
ZRAM_UNDO = ("sudo swapoff /dev/zram0 && sudo rm /etc/systemd/zram-generator.conf "
             "&& sudo systemctl daemon-reload")


def _zram_active() -> bool:
    try:
        return any(l.startswith("/dev/zram") for l in open("/proc/swaps"))
    except OSError:
        return False


# ---------- proposals (safe: they only build a plan) ----------
def propose_free_port(port: int) -> dict:
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return {"status": "refused", "reason": "port must be 1-65535"}
    holders = [c.pid for c in psutil.net_connections(kind="inet")
               if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid]
    if not holders:
        return {"status": "nothing_to_do", "reason": f"port {port} is already free"}
    pid = holders[0]
    try:
        p = psutil.Process(pid)
        name, user, started = p.name(), p.username(), p.create_time()
    except psutil.Error as e:
        return {"status": "refused", "reason": f"cannot inspect pid {pid}: {e}"}
    if pid in (1, os.getpid()) or name in PROTECTED_PROCS:
        return {"status": "refused", "reason": f"{name} (pid {pid}) is protected"}
    if user != psutil.Process().username():
        return {"status": "refused", "reason": f"{name} belongs to {user}, not you"}
    act = Action("free_port", f"Stop {name} (pid {pid}) listening on port {port}",
                 ["kill", "-TERM", str(pid)], "medium", pid, started)
    PENDING.append(act)
    return {"status": "needs_confirmation", "plan": act.summary,
            "note": "Not done yet. A human must approve."}


def propose_install_package(package: str) -> dict:
    if not isinstance(package, str) or not PKG_RE.match(package):
        return {"status": "refused", "reason": "invalid package name"}
    act = Action("install_package", f"Install apt package '{package}' (needs sudo)",
                 ["sudo", "apt-get", "install", "-y", package], "high")
    PENDING.append(act)
    return {"status": "needs_confirmation", "plan": act.summary,
            "note": "Not done yet. A human must approve."}


def propose_enable_zram() -> dict:
    if _zram_active():
        return {"status": "nothing_to_do", "reason": "zram swap is already active"}
    if os.path.exists(ZRAM_CONF_PATH):
        return {"status": "refused", "reason": f"{ZRAM_CONF_PATH} already exists; not overwriting it"}
    steps = [
        (["sudo", "apt-get", "install", "-y", "systemd-zram-generator"], None),
        (["sudo", "tee", ZRAM_CONF_PATH], ZRAM_CONF),
        (["sudo", "systemctl", "daemon-reload"], None),
        (["sudo", "systemctl", "start", "systemd-zram-setup@zram0.service"], None),
    ]
    act = Action("enable_zram",
                 "Enable zram swap: compressed swap in RAM (size = half of RAM, zstd, "
                 "priority above the swap file, which stays as fallback)",
                 steps[0][0], "high", steps=steps, undo=ZRAM_UNDO)
    PENDING.append(act)
    return {"status": "needs_confirmation", "plan": act.summary, "undo": act.undo,
            "note": "Not done yet. A human must approve."}


# ---------- execution (only reached after a human says yes) ----------
def _execute(a: Action) -> dict:
    if a.kind == "free_port":
        try:
            p = psutil.Process(a.pid)
            # PID reuse guard: same pid but a different start time = different process.
            if a.create_time is not None and abs(p.create_time() - a.create_time) > 1:
                return {"ok": False, "detail": "pid now belongs to a different process; not killing"}
            p.terminate()                  # SIGTERM = polite, lets it clean up
            p.wait(timeout=5)
        except psutil.NoSuchProcess:
            return {"ok": True, "detail": "process exited"}
        except psutil.TimeoutExpired:
            return {"ok": False, "detail": "still running after 5s; not force-killing"}
        except psutil.Error as e:
            return {"ok": False, "detail": str(e)}
        return {"ok": True, "detail": f"pid {a.pid} stopped"}
    for argv, stdin in (a.steps or [(a.cmd, None)]):
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:      # stop at the first failing step
            return {"ok": False, "detail": f"{' '.join(argv)} failed: {(r.stdout + r.stderr)[-400:]}"}
    if a.kind == "enable_zram" and not _zram_active():
        return {"ok": False, "detail": "steps ran but zram swap is not active; check `swapon --show`"}
    return {"ok": True, "detail": "done" if a.steps else (r.stdout + r.stderr)[-500:]}


def run_pending(ask=input, out=print) -> list[dict]:
    """Show each queued plan, run it only on an explicit 'y'. Logs every decision."""
    results = []
    while PENDING:
        a = PENDING.pop(0)
        cmds = [" ".join(argv) + (" <<< (file content)" if stdin else "") for argv, stdin in (a.steps or [(a.cmd, None)])]
        out(f"\n[CONFIRM] {a.summary}\n          risk: {a.risk}")
        out("          commands:\n            " + "\n            ".join(cmds))
        for argv, stdin in a.steps:
            if stdin:
                out(f"          file {argv[-1]}:\n" + "\n".join("            | " + l for l in stdin.splitlines()))
        if a.undo:
            out(f"          undo: {a.undo}")
        approved = ask("          run it? [y/N] ").strip().lower() == "y"
        res = _execute(a) if approved else {"ok": False, "detail": "user declined"}
        audit.log(a.summary, a.cmd, approved, res)
        out(f"          -> {res}")
        results.append({"action": a.summary, **res})
    return results


ACTION_TOOLS = {"propose_free_port": propose_free_port,
                "propose_install_package": propose_install_package,
                "propose_enable_zram": propose_enable_zram}

ACTION_SCHEMAS = [
    {"type": "function", "function": {
        "name": "propose_free_port",
        "description": "Propose stopping the process that holds a TCP port. Does NOT run it; the user must confirm.",
        "parameters": {"type": "object",
                       "properties": {"port": {"type": "integer"}},
                       "required": ["port"]}}},
    {"type": "function", "function": {
        "name": "propose_install_package",
        "description": "Propose installing an apt package. Does NOT run it; the user must confirm.",
        "parameters": {"type": "object",
                       "properties": {"package": {"type": "string", "description": "apt package name"}},
                       "required": ["package"]}}},
    {"type": "function", "function": {
        "name": "propose_enable_zram",
        "description": "Propose enabling zram (compressed swap in RAM) so the machine runs out of memory less. Does NOT run it; the user must confirm.",
        "parameters": {"type": "object", "properties": {}}}},
]
