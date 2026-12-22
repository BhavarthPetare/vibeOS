"""The agent loop: keep calling the model until it stops asking for tools.

Tool calls that only PROPOSE an action queue it; after each round the human
gate (run_pending) runs, and the outcomes go back to the model.
"""
import json
import os

import httpx

from .tools import SCHEMAS, TOOLS
from .tools.actions import run_pending

# Default = local llama-server. Override to try another model (see scripts/cloud.sh):
# VIBEOS_LLM_URL, VIBEOS_LLM_KEY (cloud only), VIBEOS_LLM_MODEL.
URL = os.environ.get("VIBEOS_LLM_URL", "http://localhost:8080/v1/chat/completions")
KEY = os.environ.get("VIBEOS_LLM_KEY", "")
MODEL = os.environ.get("VIBEOS_LLM_MODEL", "local")
MAX_ROUNDS = 6
SYSTEM = ("You are the vibeOS assistant. Use tools to answer. Action tools only "
          "propose; a human confirms afterwards. Call one tool at a time if "
          "later steps depend on earlier results. Use escalate_to_cloud only for hard "
          "reasoning you cannot do; simple system questions stay local. Be brief.")


def chat(messages: list) -> dict:
    headers = {"Authorization": f"Bearer {KEY}"} if KEY else {}
    r = httpx.post(URL, headers=headers,
                   json={"model": MODEL, "messages": messages, "tools": SCHEMAS,
                         "temperature": 0.2, "max_tokens": 512}, timeout=300)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]


def run_tool(name: str, args: dict) -> dict:
    fn = TOOLS.get(name)
    if fn is None:
        return {"error": f"unknown tool {name}"}
    try:
        return fn(**args)
    except TypeError as e:           # model sent wrong/missing arguments
        return {"error": f"bad arguments: {e}"}


def run(question: str, chat_fn=chat, ask=input, out=print, gate=None) -> str:
    """gate() is called after each tool round and returns outcomes for the model.
    Default (CLI): ask the human right now. The daemon passes a gate that returns []
    so proposals just stay queued until POST /confirm/{id}."""
    if gate is None:
        gate = lambda: run_pending(ask=ask, out=out)
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": question}]
    nudged = False
    for _ in range(MAX_ROUNDS):
        msg = chat_fn(messages)
        calls = msg.get("tool_calls")
        if not calls:
            text = (msg.get("content") or "").strip()
            if not text and not nudged and len(messages) > 2:
                # Small models sometimes stop silently after one step. Ask once more.
                nudged = True
                messages.append({"role": "user", "content":
                                 "Continue: finish the request using the tool results above."})
                continue
            return text
        messages.append(msg)
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            out(f"[tool call] {name}({args})")
            result = run_tool(name, args)
            out(f"[result]    {result}")
            messages.append({"role": "tool", "tool_call_id": call.get("id", name),
                             "content": json.dumps(result)})
        outcomes = gate()                            # <- the human gate
        if outcomes:
            messages.append({"role": "user",
                             "content": f"Confirmation results: {json.dumps(outcomes)}"})
    return "[stopped: too many tool rounds]"
