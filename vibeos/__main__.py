"""Usage: python -m vibeos "free port 9999"
       python -m vibeos --cloud on|off|status     (cloud escalation; off by default)"""
import sys

import httpx

from . import agent, cloud

if sys.argv[1:2] == ["--cloud"]:
    arg = (sys.argv[2:3] or ["status"])[0]
    if arg in ("on", "off"):
        cloud.set_enabled(arg == "on")
    elif arg != "status":
        sys.exit("usage: python -m vibeos --cloud on|off|status")
    print(f"cloud: {'ON' if cloud.enabled() else 'OFF'}   model: {cloud.model()}   "
          f"key: {'found' if cloud.has_key() else 'missing (create ' + str(cloud.key_file()) + ')'}")
    if cloud.enabled():
        print("Each cloud question is shown to you (redacted) and sent only if you answer y.")
    sys.exit(0)

question = " ".join(sys.argv[1:]) or "How much RAM is free?"
print(f"> {question}\n(waiting for model...)")
try:
    print("\nvibeOS:", agent.run(question))
except httpx.ConnectError:
    sys.exit(f"\n[!] No model server at {agent.URL}\n    Start it first:  scripts/start-llm.sh   "
             "(wait until it says 'listening', ~10-130 s)")
except httpx.HTTPError as e:
    sys.exit(f"\n[!] Model server error: {e}")
