"""Signatures from the invite service: RSASSA-PKCS1-v1_5 with SHA-256, checked with the standard library only.

This is the same check Relay's PC side makes (the same public key shape and the same padding comparison), so the
two can use one signing tool. Every signed payload must carry a "kind" that starts with "suite-": a proof made for
Relay can never pass as a proof for the Suite.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit

from .layout import INVITE_FILE, PUBLIC_KEY_FILE, read_json

MIN_KEY_BITS = 2048
KIND_PREFIX = "suite-"
# DER header of a SHA-256 DigestInfo (RFC 8017, section 9.2)
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def check_policy(policy) -> dict:
    """Raise ValueError unless this is exactly a public key (n, e) and a service address."""
    if not isinstance(policy, dict) or set(policy) != {"n", "e", "url"}:
        raise ValueError("it must hold exactly n, e and url")
    n, e, url = policy["n"], policy["e"], policy["url"]
    if not isinstance(n, str) or not re.fullmatch(r"[0-9a-fA-F]+", n) or int(n, 16).bit_length() < MIN_KEY_BITS:
        raise ValueError(f"n must be a hex public key of at least {MIN_KEY_BITS} bits")
    if type(e) is not int or e != 65537:
        raise ValueError("e must be the number 65537")
    parts = urlsplit(url) if isinstance(url, str) else None
    if not parts or not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname == "127.0.0.1")):
        raise ValueError("url must start with https")
    return policy


def read_policy(suite_dir) -> dict:
    """The public key joined with the service address. ValueError when either file is unusable."""
    from pathlib import Path
    folder = Path(suite_dir)
    key = read_json(folder / PUBLIC_KEY_FILE)
    invite = read_json(folder / INVITE_FILE)
    if not isinstance(key, dict) or not isinstance(invite, dict) or set(invite) != {"url"}:
        raise ValueError("the activation files are not usable")
    return check_policy({"n": key.get("n"), "e": key.get("e"), "url": invite.get("url")})


def route(policy: dict, name: str) -> str:
    """The address of one service route (activate, check, update), the way Relay builds it."""
    return urljoin(policy["url"], name)


def verify(policy: dict, payload, sig) -> bool:
    """The whole expected block is built and compared; the padding is never parsed."""
    try:
        n, e = int(policy["n"], 16), policy["e"]
        size = (n.bit_length() + 7) // 8
        raw = base64.b64decode(sig, validate=True)
        s = int.from_bytes(raw, "big")
        digest = SHA256_PREFIX + hashlib.sha256(payload.encode("utf-8")).digest()
    except (TypeError, ValueError, AttributeError, KeyError):
        return False
    if len(raw) != size or s >= n or size < len(digest) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return pow(s, e, n).to_bytes(size, "big") == expected


def signed_body(policy: dict, message) -> dict | None:
    """The payload of a {"payload", "sig"} message, only if the service signed it and it is a Suite payload."""
    if not isinstance(message, dict) or not verify(policy, message.get("payload"), message.get("sig")):
        return None
    try:
        body = json.loads(message["payload"])
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    kind = body.get("kind")
    if not isinstance(kind, str) or not kind.startswith(KIND_PREFIX):
        return None
    return body
