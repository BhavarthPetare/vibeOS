"""State-changing tools with confirm-before-run.

The model only PROPOSES (propose_*). Nothing runs until a human approves
the plan via run_pending(). Commands are lists (no shell), so the model
can't smuggle extra commands through an argument. Every decision is logged.
"""
import os
import re
import subprocess
import threading
from dataclasses import dataclass, field

import psutil

from .. import audit, cloud
from ..redact import redact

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
    id: int = 0           # set by _queue(); the daemon confirms/declines by id
    payload: str = ""     # cloud_query only: the exact (redacted) text that would leave the machine
    model: str = ""       # cloud_query only: target cloud model id


PENDING: list[Action] = []
_lock = threading.Lock()  # the daemon serves requests from several threads
_next_id = 1


def _queue(act: Action) -> dict:
    """Add a plan to PENDING (nothing runs) and build the reply the model sees."""
    global _next_id
    with _lock:
        act.id, _next_id = _next_id, _next_id + 1
        PENDING.append(act)
    reply = {"status": "needs_confirmation", "id": act.id, "plan": act.summary,
             "note": "Not done yet. A human must approve."}
    if act.undo:
        reply["undo"] = act.undo
    return reply


def take(action_id: int) -> "Action | None":
    """Remove one pending action by id. Returns None if it is not (or no longer) pending,
    so the same id can never be confirmed twice."""
    with _lock:
        for i, a in enumerate(PENDING):
            if a.id == action_id:
                return PENDING.pop(i)
    return None


def needs_sudo(a: Action) -> bool:
    return any(argv[:1] == ["sudo"] for argv, _ in (a.steps or [(a.cmd, None)]))


def describe(a: Action) -> dict:
    """Everything a human needs to decide: plan, risk, exact commands, file contents, undo."""
    steps = a.steps or [(a.cmd, None)]
    return {"id": a.id, "summary": a.summary, "risk": a.risk,
            "commands": [" ".join(argv) + (" <<< (file content)" if stdin else "") for argv, stdin in steps],
            "files": {argv[-1]: stdin for argv, stdin in steps if stdin},
            "undo": a.undo, "needs_sudo": needs_sudo(a), "payload": a.payload}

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
    return _queue(Action("free_port", f"Stop {name} (pid {pid}) listening on port {port}",
                         ["kill", "-TERM", str(pid)], "medium", pid, started))


def propose_install_package(package: str) -> dict:
    if not isinstance(package, str) or not PKG_RE.match(package):
        return {"status": "refused", "reason": "invalid package name"}
    return _queue(Action("install_package", f"Install apt package '{package}' (needs sudo)",
                         ["sudo", "apt-get", "install", "-y", package], "high"))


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
    return _queue(Action("enable_zram",
                         "Enable zram swap: compressed swap in RAM (size = half of RAM, zstd, "
                         "priority above the swap file, which stays as fallback)",
                         steps[0][0], "high", steps=steps, undo=ZRAM_UNDO))


def escalate_to_cloud(question: str, summary: str = "") -> dict:
    """Queue a cloud question. Only the model-written question/summary can leave the machine,
    redacted and shortened; nothing is sent until a human approves the exact text."""
    if not cloud.enabled():
        return {"status": "refused", "reason": "cloud is off. Answer locally as well as you can. "
                "(The user can turn it on with: python -m vibeos --cloud on)"}
    if not isinstance(question, str) or not question.strip():
        return {"status": "refused", "reason": "question must be a non-empty string"}
    if not cloud.has_key():
        return {"status": "refused", "reason": f"no key: create {cloud.key_file()} "
                "with the line NVIDIA_API_KEY=nvapi-..."}
    text = f"Question: {question.strip()}"
    if isinstance(summary, str) and summary.strip():
        text += f"\n\nContext: {summary.strip()}"
    text, removed = redact(text)
    if len(text) > cloud.MAX_CHARS:
        text = text[:cloud.MAX_CHARS - 15] + " [...truncated]"
    m = cloud.model()
    note = f" (removed: {', '.join(removed)})" if removed else ""
    return _queue(Action("cloud_query", f"Send this text to cloud model {m}{note}",
                         ["POST", cloud.URL, f"model={m}"], "medium", payload=text, model=m))


# ---------- execution (only reached after a human says yes) ----------
def _execute(a: Action, sudo_prompt: bool = True) -> dict:
    if a.kind == "cloud_query":
        if not cloud.enabled():
            return {"ok": False, "detail": "cloud was turned off before confirming; nothing sent"}
        try:
            return {"ok": True, "detail": cloud.ask(a.payload, a.model)}
        except cloud.CloudError as e:
            return {"ok": False, "detail": str(e)}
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
        if not sudo_prompt and argv[:1] == ["sudo"]:
            argv = ["sudo", "-n"] + argv[1:]   # -n: fail at once if a password is needed (no hang)
        r = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:      # stop at the first failing step
            return {"ok": False, "detail": f"{' '.join(argv)} failed: {(r.stdout + r.stderr)[-400:]}"}
    if a.kind == "enable_zram" and not _zram_active():
        return {"ok": False, "detail": "steps ran but zram swap is not active; check `swapon --show`"}
    return {"ok": True, "detail": "done" if a.steps else (r.stdout + r.stderr)[-500:]}


def decide(a: Action, approved: bool, sudo_prompt: bool = True) -> dict:
    """The one place an action runs: only if approved. Every decision is logged."""
    res = _execute(a, sudo_prompt) if approved else {"ok": False, "detail": "user declined"}
    extra = {"cloud_model": a.model, "payload": a.payload} if a.kind == "cloud_query" else None
    audit.log(a.summary, a.cmd, approved, res, extra)
    return res


def run_pending(ask=input, out=print) -> list[dict]:
    """CLI gate: show each queued plan, run it only on an explicit 'y'."""
    results = []
    while PENDING:
        with _lock:
            a = PENDING.pop(0)
        d = describe(a)
        out(f"\n[CONFIRM] {a.summary}\n          risk: {a.risk}")
        out("          commands:\n            " + "\n            ".join(d["commands"]))
        if a.payload:
            out("          text that will be sent (after redaction):\n"
                + "\n".join("            | " + l for l in a.payload.splitlines()))
        for path, text in d["files"].items():
            out(f"          file {path}:\n" + "\n".join("            | " + l for l in text.splitlines()))
        if a.undo:
            out(f"          undo: {a.undo}")
        approved = ask("          run it? [y/N] ").strip().lower() == "y"
        res = decide(a, approved)
        out(f"          -> {res}")
        results.append({"action": a.summary, **res})
    return results


ACTION_TOOLS = {"propose_free_port": propose_free_port,
                "propose_install_package": propose_install_package,
                "propose_enable_zram": propose_enable_zram,
                "escalate_to_cloud": escalate_to_cloud}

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
    {"type": "function", "function": {
        "name": "escalate_to_cloud",
        "description": "Ask a bigger cloud model. Use ONLY for hard reasoning or planning you cannot do "
                       "yourself. Write a short, self-contained summary. Never include secrets, keys, "
                       "passwords, personal data or file contents. Does NOT send yet; the user must confirm.",
        "parameters": {"type": "object",
                       "properties": {"question": {"type": "string", "description": "the hard question"},
                                      "summary": {"type": "string", "description": "short context, no secrets"}},
                       "required": ["question"]}}},
]
