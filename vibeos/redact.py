"""Strip secrets and personal data from text BEFORE it may leave the machine.

redact(text) -> (clean_text, categories_removed)
Over-redacting is fine; leaking is not. The human still sees the final text before it is sent.
"""
import re
from pathlib import Path

R = "[REDACTED]"

PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)",
                         re.S)
AUTH_HEADER = re.compile(r"(?i)\b(authorization|proxy-authorization|x-api-key|api-key)(\s*[:=]\s*)"
                         r"(?:(?:bearer|basic|token|digest)\s+)?[^\s,;'\"]+")
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
KNOWN_KEYS = re.compile(
    r"\bnvapi-[A-Za-z0-9_-]{8,}"                    # NVIDIA
    r"|\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}"      # OpenAI / Anthropic style
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"   # GitHub
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"               # AWS access key id
    r"|\bxox[abprs]-[A-Za-z0-9-]{10,}"              # Slack
    r"|\bAIza[0-9A-Za-z_-]{35}"                     # Google
    r"|\bhf_[A-Za-z0-9]{20,}"                       # Hugging Face
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+")   # JWT
KEY_VALUE = re.compile(
    r"(?i)([\w.-]*(?:password|passwd|pwd|passphrase|token|secret|api[_-]?key|apikey|access[_-]?key|"
    r"private[_-]?key|credentials?)[\w.-]*)([\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)")
URL_CREDS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@")   # scheme://user:pass@host
EMAIL = re.compile(r"\b[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\b")
LONG_TOKEN = re.compile(r"(?<![\w+/=-])[A-Za-z0-9+/_=-]{32,}")
HOME_ANY = re.compile(r"/home/[^/\s'\"]+")


def _looks_secret(tok: str) -> bool:
    """Long hex, or base64-ish with upper+lower+digit and few slashes (paths have many)."""
    body = tok.rstrip("=")
    if re.fullmatch(r"[0-9a-fA-F]{32,}", body):
        return True
    mixed = (re.search(r"[a-z]", body) and re.search(r"[A-Z]", body) and re.search(r"\d", body))
    return bool(mixed) and body.count("/") <= len(body) // 16


def redact(text: str, home: str | None = None) -> tuple[str, list[str]]:
    found = set()

    def sub(pattern, repl, s, cat):
        new, n = pattern.subn(repl, s)
        if n:
            found.add(cat)
        return new

    home = (home or str(Path.home())).rstrip("/")
    if home and home != "/" and home in text:
        text = text.replace(home, "~")
        found.add("home_path")
    text = sub(HOME_ANY, "/home/[USER]", text, "home_path")
    text = sub(PRIVATE_KEY, "[REDACTED_PRIVATE_KEY]", text, "private_key")
    text = sub(URL_CREDS, r"\1[REDACTED]@", text, "password")
    text = sub(AUTH_HEADER, lambda m: m.group(1) + m.group(2) + R, text, "auth_header")
    text = sub(BEARER, lambda m: m.group(1) + " " + R, text, "auth_header")
    text = sub(KNOWN_KEYS, R, text, "api_key")
    text = sub(KEY_VALUE, lambda m: m.group(0) if m.group(3) == R
               else m.group(1) + m.group(2) + R, text, "secret_value")
    text = sub(EMAIL, "[EMAIL]", text, "email")

    def long_tok(m):
        if _looks_secret(m.group(0)):
            found.add("token")
            return R
        return m.group(0)
    text = LONG_TOKEN.sub(long_tok, text)
    return text, sorted(found)
