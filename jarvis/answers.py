"""His "never mind" to Jarvis's own question, decided with no model (design note)."""
from __future__ import annotations

import re

CANCEL = re.compile(
    r"^(?:no|nope|nah|no thanks|no thank you|not now|never ?mind|nevermind|cancel(?: it| that)?|"
    r"forget it|forget about it|leave it|nothing|none|skip it|stop asking|it's fine|its fine|"
    r"rehne do|rehnedo|kuch nahi|nahi|nahin|mat karo|chhodo|chodo|jaane do|jane do)$")


def is_cancel(text: str | None, alt: str | None = None) -> bool:
    """A plain "no / never mind / cancel" (the main hearing; a second hearing that says
    something else entirely doesn't stop it, it only must not be a request)."""
    from .commands import normalize
    t = normalize(text or "")
    return bool(t) and bool(CANCEL.match(t))
