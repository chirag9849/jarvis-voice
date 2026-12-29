"""The AI chats (Claude, ChatGPT, ...) by name: their addresses, their own programs, and the line in the list of
what is open when he is in one.
"""
from __future__ import annotations

import re

from .control_world import Tab


NEW = {"claude": "https://claude.ai/new", "chatgpt": "https://chatgpt.com/", "perplexity": "https://www.perplexity.ai/",
       "gemini": "https://gemini.google.com/app"}
APPS = {"claude.exe": "claude", "chatgpt.exe": "chatgpt"}          # their own programs, beside the pages
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "perplexity": "Perplexity", "gemini": "Gemini"}


_FRESH = re.compile(r"^(?:(?:new (?:session|chat|conversation)|home)\s*[-|\u2013]\s*)?(?:claude|chatgpt|perplexity|(?:google )?gemini)$", re.I)


def is_fresh(title: str) -> bool:
    """A page of an AI chat on which nothing was asked yet."""
    return _FRESH.match(" ".join(str(title or "").split())) is not None


def app_of(w) -> str:
    """The AI whose own program this window is, or ""."""
    return APPS.get(str(getattr(w, "exe", "") or "").lower(), "")


def in_app(ai: str, id_: str) -> str:
    """How to ask in the program: its box is typed into like any other, and no tab is opened beside it."""
    return (f"the {NAMES[ai]} app ({id_}): what is meant for it is typed into its own box there, type_text with enter true "
            "(a new question: its new chat first), never ai_ask.")


def line_for(s) -> str:
    """For the list of what is open: he is in an AI chat, so that is where a question goes."""
    if ai := app_of(s.get(s.front)):
        return "He is in " + in_app(ai, s.front)
    t = s.get(s.showing)
    if not isinstance(t, Tab) or t.site not in NEW:
        return ""
    return (f"He is in {NAMES[t.site]} ({t.id}): \"search ...\", \"ask ...\" or a question to look up, with no other place named, "
            "is for it: ai_ask.")
