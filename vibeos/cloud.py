"""Tiny client for NVIDIA's hosted models (OpenAI-compatible API).

Only called from actions._execute() for a `cloud_query` the human approved.
Cloud is OFF by default: ~/.config/vibeos/config.json {"cloud_enabled": false}.
Key: env NVIDIA_API_KEY, else the line NVIDIA_API_KEY=... in ~/.config/vibeos/nvidia.env.
The key is never logged, printed or returned.
"""
import json
import os
import time
from pathlib import Path

import httpx

URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MAX_CHARS = 4000          # longest text we ever send
MAX_ANSWER = 3000         # longest answer handed back to the small local model (4k context)
SYSTEM = ("You help a small local assistant on an Ubuntu laptop with a hard question. Answer "
          "concisely in plain text (under 300 words). You cannot run commands; if something must "
          "be done, list the steps for the user to review.")


class CloudError(Exception):
    pass


def config_dir() -> Path:
    return Path(os.environ.get("VIBEOS_CONFIG_DIR") or Path.home() / ".config/vibeos")


def model() -> str:
    return os.environ.get("VIBEOS_CLOUD_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")


def _config() -> dict:
    try:
        return json.loads((config_dir() / "config.json").read_text())
    except (OSError, ValueError):
        return {}


def enabled() -> bool:
    return _config().get("cloud_enabled") is True


def set_enabled(on: bool) -> None:
    cfg = _config()
    cfg["cloud_enabled"] = bool(on)
    p = config_dir() / "config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, indent=2) + "\n")


def key_file() -> Path:
    return config_dir() / "nvidia.env"


def load_key() -> str:
    k = os.environ.get("NVIDIA_API_KEY", "").strip()
    if not k:
        try:
            for line in key_file().read_text().splitlines():
                line = line.strip().removeprefix("export ").strip()
                if line.startswith("NVIDIA_API_KEY="):
                    k = line.split("=", 1)[1].strip().strip("'\"")
        except OSError:
            pass
    if not k:
        raise CloudError(f"no key: create {key_file()} with the line NVIDIA_API_KEY=nvapi-...")
    return k


def has_key() -> bool:
    try:
        load_key()
        return True
    except CloudError:
        return False


def ask(payload: str, model_id: str | None = None, transport=None, retry_wait: float = 2.0) -> str:
    """Send ONE already-redacted text, return the answer text. One retry on 429/5xx."""
    key = load_key()
    body = {"model": model_id or model(), "temperature": 0.2, "max_tokens": 800,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": payload[:MAX_CHARS]}]}
    with httpx.Client(transport=transport, timeout=httpx.Timeout(90, connect=10)) as c:
        for attempt in (1, 2):
            try:
                r = c.post(URL, json=body, headers={"Authorization": f"Bearer {key}"})
            except httpx.HTTPError as e:
                raise CloudError(f"network error: {type(e).__name__}") from None
            if (r.status_code == 429 or r.status_code >= 500) and attempt == 1:
                time.sleep(retry_wait)
                continue
            break
    if r.status_code != 200:
        # never echo request headers; the body of an error response is safe to show (shortened)
        raise CloudError(f"cloud returned HTTP {r.status_code}: {r.text[:200]}")
    try:
        text = r.json()["choices"][0]["message"].get("content") or ""
    except (ValueError, KeyError, IndexError, TypeError):
        raise CloudError("cloud reply was not in the expected format") from None
    return text.strip()[:MAX_ANSWER]
