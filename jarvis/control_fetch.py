"""Control mode's downloads: the rules, without Windows (owner's yes 2026-12-22, message 328).

At once: documents, pictures and spreadsheets, when HE asks for it in the words of this turn,
or of the turn it directly goes on from. Everything else waits for his "allowed" (message 334):
programs, installers, archives, macro files, one more than he asked for, or a download that a
page, a title or an earlier task asks for. One request is one item; "all of them" is at most
ALL. The normal path and jarvis/agent.py's own list are not changed by this: only
jarvis/control_hands.py uses it.

- asked(said): how many downloads his words ask for (0 = none).
- named(name, role): is this a Download / Save as / Export control?
- wrong_type(...): what other kind of file it is, from its address or name, before the click.
- warned(): the browser's own "this file may be dangerous".
- Watch: what arrived in the Downloads folder since the click, and whether it is complete.
"""
from __future__ import annotations

import re


PROGRAMS = frozenset("exe msi msix msixbundle appx appxbundle appinstaller bat cmd ps1 psm1 vbs "
                     "vbe js jse wsf wsh scr com lnk url reg hta jar cpl msc pif application "
                     "appref-ms dll sys crx xpi vsix apk xapk ipa dmg pkg deb rpm appimage sh "
                     "run command py pyw chm inf gadget xll settingcontent-ms".split())
MACROS = frozenset("docm dotm xlsm xltm xlam xlsb pptm potm ppam ppsm sldm".split())


# ---- his words -----------------------------------------------------------------------------


# ---- what kind of file ---------------------------------------------------------------------


def right_name(name: str) -> bool:
    """No sign in it that turns the letters round ("gpj.exe" shown as "exe.jpg")."""
    return not re.search(r"[\u202a-\u202e\u2066-\u2069]", name)


# ---- the browser's own warning -----------------------------------------------------------------


# ---- what arrived --------------------------------------------------------------------------------


