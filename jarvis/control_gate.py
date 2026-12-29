"""Control mode: the one gate every step passes right before it acts.

It answers one question: is this step PROVEN harmless here? Moving, opening, reading, switching a tab, choosing
a sort, typing in an ordinary box, playing: those go. Everything else waits for his "allowed", whatever kind of
control it is drawn as. What the lists of control_kinds find ("Delete" deletes) is evidence and comes first; that
they find nothing is no proof. For a button "nobody knows it" was always a reason to wait; here the same holds
for a list row, a tick box, a radio button, a slider, a drop-down's entry, a link that is a command, an Enter
that presses something nobody can read, and an address that does something by being opened.

His order is enough for what is ordinary (`ordered`). What reaches somebody else, hands in, gives access, pays or
deletes needs "allowed" as well, also when he named it ("connect with Rohan") or pointed at it ("click that").

Two questions, and both need a yes: did he order it, and is it this one (his words, `_orders`, `_fits`); and what
can it lead to (`understood`: every word of the label is known, and says that it shows, plays, folds or chooses).
His words never answer the second one, and a label with a word that nobody here knows (another language, a price, a
person) is not understood: a needless question costs less than a wrong payment.

Pure: no Windows, no model. Every function gives a control_kinds.Risk, or None: it goes at once."""
from __future__ import annotations

from dataclasses import dataclass

from .control_kinds import Risk

# How each tool of the hands is weighed. One that isn't here waits (control_hands._do).
WEIGHED = {
    "click": "control, option", "fill": "control, option, text", "slide": "control",
    "press_keys": "control_keys.judge, enter", "type_text": "text, enter", "rewrite": "text, undone in one step",
    "scroll": "moves", "next_page": "moves", "go_to_time": "moves a player", "cells": "cells, with an undo",
    "rename_file": "a name, with an undo"}

# ---- every tool and feature that control mode can start ----------------------------------------------------

HARMLESS, UNDOABLE, RISKY, PER_STEP = "harmless", "undoable", "risky", "per step"


@dataclass(frozen=True)
class Use:
    """The feature would act by today's rules, which are looser; this tool of control mode does the same and is
    weighed step by step."""
    tool: str


def _all(effect, names: str) -> dict:
    return dict.fromkeys(names.split(), effect)


# name -> its effect, or (the argument that says what it does, {value: effect}); "" is a call without it.
# HARMLESS: shows, opens, plays, reads. UNDOABLE: only here, and taken back by the opposite order.
# RISKY: `tool` asks. PER_STEP: it judges each step and asks itself; the comment says where.
# A tool, a feature or a value that isn't here is asked about: a new way to act is never free because nobody
# thought of it. tests/test_control_tools.py walks over the real lists.
TOOLS: dict = {
    # control mode's own
    **_all(PER_STEP, " ".join(WEIGHED)),                             # control_hands: control, option, enter ...
    **_all(HARMLESS, "ask say look_again not_for_me wait_for_rest stop_running join_running jot look elements find list_open "
                     "switch reopen search find_files mark leave_control_mode watch"),
    **_all(UNDOABLE, "undo arrange media play volume timer note"),
    "open_item": PER_STEP,                                           # becomes a click (control_brain._on_page)
    "open": PER_STEP,                                                # control_world: programs, `address`
    "close": PER_STEP,                                               # control_world.closes only ids he named
    **_all(PER_STEP, "delete_files empty_recycle_bin pc_power"),     # control_risky: each one asks
    "fill_saved_password": PER_STEP,                                 # jarvis.passwords: only on the saved site
    # today's tools
    **_all(HARMLESS, "answer ignore open_app whatsapp_open next_episode web_search youtube_search youtube_play "
                     "youtube_open netflix_open spotify_play spotify_resume video pick_video pick_song "
                     "playlist_song credit"),
    **_all(UNDOABLE, "remember forget_rule audio_output wifi_connect theme dictate set_default add_task "
                     "start_second_brain stop_second_brain second_brain_ask email_draft ai_ask"),
    "open_place": PER_STEP,                                          # tools: a program or a script is refused
    "screen_task": PER_STEP,                                         # agent._gated -> `screen`
    "second_brain_do": PER_STEP,                                     # tools: asks
    "feature": PER_STEP,                                             # control_talk.Old: the feature's own line here
    "jarvis_shutdown": PER_STEP,                                     # control_talk.Old refuses it
    "keys": Use("press_keys"),
    "app_control": ("action", {
        **_all(HARMLESS, "audio_track back captions exit_full_screen faster forward full_screen last_tab mute next "
                         "next_episode next_tab page_back page_forward previous previous_tab repeat restart "
                         "scroll_down scroll_up shuffle skip_intro slower speed subtitles tab_1 tab_2 tab_3 tab_4 "
                         "tab_5 tab_6 tab_7 tab_8 theatre volume_down volume_up zoom_in zoom_out zoom_reset "
                         "reopen_closed_tab"),
        "like": UNDOABLE, "reload": Use("press_keys"), "other": Use("press_keys")}),    # control_keys weighs both
    "window": UNDOABLE,
    "window_ctl": ("op", {**_all(UNDOABLE, "focus minimize maximize restore move"), "close": Use("close")}),
    "browser": ("op", {**_all(HARMLESS, "switch full_screen new_tab back forward"), "close": Use("close"),
                       "navigate": RISKY, "reload": RISKY}),
    "second_brain_control": ("action", _all(UNDOABLE, "pause resume search clear bring_back show_me open_note "
                                                      "note review tour presenter")),
    "relay_control": ("action", _all(UNDOABLE, "pause resume stop start status")),
    "appletv": ("op", _all(HARMLESS, "open play pause play_pause play_title open_title search full_screen "
                                     "exit_full_screen forward back next previous")),
    # fixed phrases with a page or a list of their own
    **_all(HARMLESS, "spend guardian agents stocks"), "api_resume": UNDOABLE,
    # the feature modules
    **_all(HARMLESS, "commands_page brief clock what_can_i_say summarize ask_page join_meeting song_id continue_watching "
                     "chats download_watch what_is_this memory_about recall find_file screenshot streaming fast_media new_tab tab_switch scroll "
                     "promises calendar_event"),
    **_all(UNDOABLE, "hearing brightness headphones lock_pc monitor_input primary_monitor phone_scene clipboard_back ends_off "
                     "move_windows dialog_folder show_claude rewrite_selected snippet applications page_watch price_alert"),
    "move_file": UNDOABLE,                                           # filing: never overwrites
    "call_mute": ("to", {"off": UNDOABLE, "on": RISKY}),             # jarvis.callmute: on lets others hear and see him
    "half_windows": UNDOABLE,                                        # jarvis.stage: "undo" puts them back
    "save_pdf": HARMLESS,                                            # jarvis.office: a new file, never over another
    "check_file": HARMLESS,                                          # jarvis.filecheck: reads, writes its own report
    "stream_profile": ("op", _all(UNDOABLE, "set clear change show") | {"": HARMLESS}),
    "close_thing": Use("close"),                                     # Ctrl+W asks nobody what is typed in there
    "like": UNDOABLE,
    "handy": PER_STEP,                                               # handy: asks before it sends
    "password": RISKY,
    "press_key": Use("press_keys"), "type_text ": Use("type_text"),  # the feature of the same name (`feature`)
    "labels": ("op", {"show": HARMLESS, "hide": HARMLESS, "click": PER_STEP}),
    "later": ("do", {"add": UNDOABLE, "remove": UNDOABLE, "list": HARMLESS, "play": HARMLESS, "": HARMLESS,
                     "clear": RISKY}),                               # the whole list, and no way back
    "routine": ("op", {**_all(HARMLESS, "list show create scheduled skip"), **_all(UNDOABLE, "add_step remove_step leaving study "
                       "study_stop goodnight schedule unschedule"), "run": PER_STEP, "delete": PER_STEP,     # its steps ask; it asks
                       "answer": RISKY}),                            # the yes to its question is his to say
    "away": UNDOABLE,
    "telegram": ("op", {"status": HARMLESS, "unpair": UNDOABLE, "pair": RISKY}),       # lets a phone command the PC
}


def tool(name: str, args: dict | None = None, feature: bool = False) -> Risk | Use | None:
    """The one question before a tool or a feature starts. None: go (or it judges its own steps). Use: do it with
    that tool. feature: a command of a feature module; its "type_text" isn't the tool of that name."""
    got = TOOLS.get("type_text " if feature and name == "type_text" else str(name))
    if isinstance(got, tuple):
        key, by = got
        got = by.get(str((args or {}).get(key) or "").lower())
    if got is None:
        return Risk("B", "unknown", why="I don't know what it does")
    return got if isinstance(got, Use) else Risk("B", "risky") if got is RISKY else None


# ---- evidence: what a label begins with, what it speaks of -------------------------------------------------


# ---- his order -------------------------------------------------------------------------------------------


# ---- (1) is it an order, and is it this one? -------------------------------------------------------------


# ---- the controls ----------------------------------------------------------------------------------------


# ---- the last word: unknown waits ------------------------------------------------------------------------


# ---- Enter, and an address --------------------------------------------------------------------------------


# ---- the screen agent (tool screen_task), in control mode only --------------------------------------------
