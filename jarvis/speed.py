"""Claude's answer a little sooner (speed sprint, 2026-12-02). One lever, OFF by default
([speed] in config.toml); off, nothing here runs and the brain's client and requests
are exactly as before (tests/test_speed.py proves it).

keepalive_s: the Anthropic client keeps its idle HTTPS connection this many seconds
(the SDK default is 5 s). A command 5-60 s after the last one then skips the new
TCP + TLS handshake (~0.35 s measured cold vs warm on his log). 0 = the SDK default.
A kept connection the server already closed fails at once: the brain then makes one
fresh try (cloud_brain.ClaudeBrain._create), never after a timeout, never twice, and
not once the command was stopped ("terminate" or a second "Hey Jarvis").
"""
from __future__ import annotations

DEFAULTS = {
    "keepalive_s": 0.0,          # 0 = the SDK's own (5 s)
}


def settings(cfg: dict | None) -> dict:
    out = dict(DEFAULTS)
    out.update((cfg or {}).get("speed") or {})
    return out


def http_client(keepalive_s: float):
    """An httpx client for anthropic.Anthropic(http_client=...) with the SDK's own
    limits and timeout, except idle connections are kept keepalive_s seconds; None
    (the SDK's own client) when 0."""
    if not keepalive_s or float(keepalive_s) <= 0:
        return None
    import anthropic
    from anthropic._constants import DEFAULT_CONNECTION_LIMITS
    # the SDK's own Limits class (anthropic 2.9.0 runs on httpx2, not httpx)
    limits = type(DEFAULT_CONNECTION_LIMITS)(max_connections=DEFAULT_CONNECTION_LIMITS.max_connections,
                          max_keepalive_connections=(
                              DEFAULT_CONNECTION_LIMITS.max_keepalive_connections),
                          keepalive_expiry=float(keepalive_s))
    return anthropic.DefaultHttpxClient(limits=limits)
