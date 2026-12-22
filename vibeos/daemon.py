"""vibeosd: the agent as a small local web service (127.0.0.1 only).

Run:  .venv/bin/python -m vibeos.daemon        (port: VIBEOS_PORT, default 8765)

Safety:
- Proposals only queue. Nothing runs until POST /confirm/{id}; each id works once.
- Every POST needs the token from ~/.config/vibeos/token in header X-Vibeos-Token.
- Host header must be 127.0.0.1:<port> or localhost:<port> (blocks DNS rebinding);
  a foreign Origin header is refused; no CORS headers are sent.
- sudo runs as `sudo -n`: the daemon cannot type a password, so it fails instead of hanging.
"""
import os
import secrets
import threading
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import agent
from .tools import actions, readonly

PORT = int(os.environ.get("VIBEOS_PORT", "8765"))
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ORIGINS = {f"http://{h}" for h in HOSTS}
STATIC = Path(__file__).parent / "static" / "index.html"


def token_path() -> Path:
    base = os.environ.get("VIBEOS_CONFIG_DIR") or Path.home() / ".config/vibeos"
    return Path(base) / "token"


def load_token() -> str:
    """Create the token once (mode 0600), then always reuse it."""
    p = token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    return p.read_text().strip()


TOKEN = load_token()
app = FastAPI(title="vibeosd", docs_url=None, redoc_url=None, openapi_url=None)
_chat_lock = threading.Lock()   # one model call at a time (CPU-only, RAM-limited)


@app.middleware("http")
async def check_host(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.headers.get("host") not in HOSTS or (origin and origin not in ORIGINS):
        return JSONResponse({"detail": "forbidden host/origin"}, status_code=403)
    return await call_next(request)


def need_token(request: Request):
    given = request.headers.get("x-vibeos-token", "")
    if not secrets.compare_digest(given.encode(), TOKEN.encode()):
        raise HTTPException(403, "missing or wrong X-Vibeos-Token")


auth = Depends(need_token)


class Chat(BaseModel):
    message: str


@app.get("/")
def page():
    return FileResponse(STATIC)


@app.get("/token")
def token():
    # Safe because of the Host/Origin check: only a page served from this daemon can read it.
    return {"token": TOKEN}


@app.get("/status")
def status():
    return {"system": readonly.system_status(), "memory": readonly.memory_report()}


@app.get("/pending")
def pending():
    with actions._lock:
        return [actions.describe(a) for a in actions.PENDING]


@app.post("/chat", dependencies=[auth])
def chat(body: Chat):
    log = []
    with _chat_lock:
        try:
            reply = agent.run(body.message, chat_fn=agent.chat, out=log.append, gate=lambda: [])
        except httpx.ConnectError:
            raise HTTPException(502, f"no model server at {agent.URL} (start scripts/start-llm.sh)")
        except httpx.HTTPError as e:
            raise HTTPException(502, f"model server error: {e}")
    return {"reply": reply, "log": log, "pending": pending()}


def _decide(action_id: int, approved: bool):
    a = actions.take(action_id)      # removed from the queue first: an id works only once
    if a is None:
        raise HTTPException(404, f"no pending action {action_id}")
    return {"id": action_id, "action": a.summary, "approved": approved,
            **actions.decide(a, approved, sudo_prompt=False)}


@app.post("/confirm/{action_id}", dependencies=[auth])
def confirm(action_id: int):
    return _decide(action_id, True)


@app.post("/decline/{action_id}", dependencies=[auth])
def decline(action_id: int):
    return _decide(action_id, False)


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT)


if __name__ == "__main__":
    main()
