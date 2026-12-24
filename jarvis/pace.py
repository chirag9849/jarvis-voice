"""How long the box waits before an action, and how long it stays up after.

Why (his log, 2026-11-17): after the decision, every action waited overlay.hold_ms
(0.9 s) with the box showing what was about to happen, so "terminate" could stop it.
Since 21:05 (a design rule) the box stays up while the action runs and "terminate" stops it
mid-way too, so for an action that's undone in one word (pause, full screen, volume,
moving a window) the wait is just delay: the median command spent ~2.0 s from the
decision to the first sign of the action. A person also needs well over 0.9 s to read
the box and say "terminate", so the wait protects little even where it stays.

timing() gives (before, linger): wait `before` seconds, then act; keep the box up at
least `linger` seconds from when it showed the action, so a quick action doesn't flash.
Starting something new waits a little; an unsure wake (maybe talk) or anything heavier
(the screen agent, settings, several steps) keeps the full wait.
"""
from __future__ import annotations

# Undone in one word, nothing new starts: act at once. 2026-11-24 (owner: "make it even
# faster ... without losing any quality"): also what only shows text in the box (an
# answer, a question, the spend report). The sound output switch and dictation (the
# mic) keep the full wait, as decided on 18 Nov.
INSTANT = {"app_control", "window", "volume", "theme", "answer", "ask", "spend"}
INSTANT_MEDIA = {"pause", "mute", "unmute", "play", "play_pause", "next", "previous"}
# Starts or opens something: a short wait. 2026-11-24: also the projector / speaker
# through his phone (17 times since 19 Nov, each waited 0.9 s), "type X" (asks first
# when the hearings disagree; Enter in a chat asks anyway), adding a task (it asks
# "allowed, allowed" itself), Prime Video / JioHotstar / Apple TV.
STARTS = {"spotify_resume", "spotify_play", "playlist_song", "youtube_play", "video", "pick_video",
          "youtube_open", "youtube_search", "web_search", "open_app", "open_place",
          "netflix_open", "next_episode", "whatsapp_open", "start_second_brain",
          "second_brain_ask", "second_brain_control", "phone_scene", "type_text", "password",
          "add_task", "streaming", "appletv"}
# Control mode (design note: "It is supposed to do things extremely fast"): these too,
# at once. "stop" and "terminate" still end them half way; the rest keep their wait.
CONTROL = (STARTS - {"type_text", "password", "add_task"}) | {"clock", "timer", "confirmed",
                                                              "close_thing", "media"}
LINGER_S = 0.7          # the box shows the action at least this long
START_S = 0.3


def timing(tool: str, args: dict | None, meta: dict | None = None,
           base: float = 0.9) -> tuple[float, float]:
    """(seconds to wait before acting, least seconds the box stays up). A base of 0
    (overlay.hold_ms = 0, as in tests and typed runs) means no waits at all."""
    args, meta = args or {}, meta or {}
    if base <= 0:
        return 0.0, 0.0
    if meta.get("unsure"):
        return base, 0.0                 # maybe talk: the full chance to say "terminate"
    if tool == "app_control" and args.get("action") == "other" and args.get("keys") != "ctrl+t":
        return base, 0.0                 # a raw shortcut: keep the wait
    if tool in INSTANT or (tool == "media" and args.get("action") in INSTANT_MEDIA):
        return 0.0, LINGER_S
    if "control" in meta and tool in CONTROL:
        return 0.0, LINGER_S if tool in STARTS else 0.0
    if tool in STARTS:
        return min(base, START_S), LINGER_S
    return base, 0.0


def for_steps(steps: list[dict], meta: dict | None = None,
              base: float = 0.9) -> tuple[float, float]:
    """Several actions in one request: the longest wait any of them needs."""
    pairs = [timing(s.get("tool", ""), s.get("args"), meta, base) for s in steps or []]
    if not pairs:
        return base, 0.0
    return max(p[0] for p in pairs), max(p[1] for p in pairs)


def linger_left(shown_at: float, now: float, linger: float) -> float:
    """How much longer the box should stay up after the action ended."""
    return max(0.0, linger - (now - shown_at))
