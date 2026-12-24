"""Control mode's own steps that always wait for "allowed" and that no other part has (owner's
message 334, full access): deleting files, emptying the Recycle Bin, turning the PC off.

Files are named only by the ids find_files gave (f3), never by a path Claude wrote. They go to
the Recycle Bin; from a drive that has none they would be gone for good, and the line says so.
"undo" brings back exactly what the step moved there, each to the place it came from.
Turning the PC off waits a few seconds first, so "terminate" still stops it, and never forces an
app to close: one with unsaved work holds Windows up and asks him.
"""
from __future__ import annotations

import logging
import os
import re
import struct
import time
import unicodedata
from dataclasses import replace
from pathlib import PureWindowsPath

from .control_parts import Done, Step, acted

log = logging.getLogger("jarvis")

AT_ONCE = 20                 # files in one step: he has to be able to read all the names
POWER_WAIT_S = 5.0
POWER = {"turn_off": ("Turn the PC off", ["/s", "/t", "0"]),
         "restart": ("Restart the PC", ["/r", "/t", "0"]),
         "sign_out": ("Sign out of Windows, which closes everything that is open", ["/l"])}


# His order names it only when it says nothing else: "turn the wifi off on the computer" has all
# the words too.
_POWER_SAID = {"turn_off": ("turn off", "switch off", "power off", "shut down", "shutdown"),
               "restart": ("restart", "reboot"), "sign_out": ("sign out", "log out", "log off")}
BACK_WAIT_S = 4.0            # a file from the Recycle Bin stands at its old place by then
_FROM_1601 = 11644473600     # seconds from Windows' year one to 1970


def came_from(data: bytes) -> tuple[str, float]:
    """What the Recycle Bin's own note about a thing in it says ("$I..."): where it lay, and when it was deleted
    (time.time()). ("", 0.0) when the note can't be read."""
    try:
        version, _, when = struct.unpack_from("<qqq", data)
        raw = data[24:544] if version == 1 else data[28:28 + 2 * struct.unpack_from("<i", data, 24)[0]] if version == 2 else b""
        return raw.decode("utf-16-le").split("\0")[0], when / 1e7 - _FROM_1601
    except (struct.error, UnicodeDecodeError):
        return "", 0.0


_PC = ("pc", "computer", "laptop")
_AROUND = frozenset("""hey jarvis please now can could you just the my this of and ok okay yes allow
allowed""".split())


def power_targets(do: str, said) -> tuple:
    left = set(re.findall(r"[a-z]+", str(said).lower())) - _AROUND
    whole = any(left == {*a.split(), pc} for a in _POWER_SAID[do] for pc in _PC)
    return (_POWER_SAID[do], _PC) if whole else ()


class RiskyPC:
    """Windows itself. Tests put a fake here."""

    def mark(self, path: str) -> str:
        """A fingerprint of the file or folder there now, "" when there is none."""
        try:
            s = os.stat(path)
        except OSError:
            return ""
        return f"{path}|{s.st_ino}|{s.st_size}|{s.st_mtime_ns}"

    def is_folder(self, path: str) -> bool:
        return os.path.isdir(path)

    def is_empty(self, path: str) -> bool:
        """A folder with nothing in it. One that can't be read is not taken for empty."""
        try:
            with os.scandir(path) as it:
                return next(it, None) is None
        except OSError:
            return False

    def has_bin(self, path: str) -> bool:
        """Only this PC's own drives have a Recycle Bin."""
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(PureWindowsPath(path).anchor) == 3

    def delete(self, path: str, for_good: bool) -> bool:
        import ctypes
        from ctypes import wintypes

        class Op(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                        ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                        ("fFlags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
                        ("names", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
        # No progress window, no question; but should a file not fit the bin, Windows asks him.
        flags = 0x0004 | 0x0010 | 0x0400 | (0 if for_good else 0x0040 | 0x4000)
        text = ctypes.create_unicode_buffer(path + "\0")         # the list ends with two zeros
        op = Op(None, 3, ctypes.cast(text, wintypes.LPCWSTR), None, flags, False, None, None)
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return rc == 0 and not op.aborted and not os.path.exists(path)

    def in_bin(self) -> tuple[int, list[str]]:
        """How many things are in the Recycle Bin, and the names of the first ones."""
        import comtypes.client
        items = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace(10).Items()
        n = int(items.Count)
        return n, [str(items.Item(i).Name) for i in range(min(n, 8))]

    def bin_items(self) -> list:
        """(where it lies in the Recycle Bin, the shell's own object for it), for each thing in it."""
        import comtypes.client
        items = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace(10).Items()
        return [(str(it.Path), it) for it in (items.Item(i) for i in range(int(items.Count)))]

    def restore(self, path: str, since: float) -> bool:
        """The one thing that was deleted from exactly this path at `since` goes back there, as with "Restore" in the Recycle
        Bin: the first one after it, for a later one of the same name he deleted himself. Never over something that stands there now."""
        found = None
        for lies, item in self.bin_items():
            folder, name = os.path.split(lies)
            if not name.upper().startswith("$R"):
                continue
            try:
                with open(os.path.join(folder, "$I" + name[2:]), "rb") as f:
                    was, when = came_from(f.read(70000))
            except OSError:
                continue
            far = (when < since, abs(when - since))      # (the note's clock may be a little behind)
            if was.lower() == path.lower() and when >= since - 2 and (found is None or far < found[0]):
                found = far, item
        if found is None or os.path.lexists(path):
            return False
        found[1].InvokeVerb("undelete")          # the verb's own name, the same in every language
        end = time.monotonic() + BACK_WAIT_S
        while not os.path.lexists(path):
            if time.monotonic() > end:
                return False
            time.sleep(0.05)
        return True

    def empty_bin(self) -> bool:
        import ctypes
        return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7) == 0

    def power(self, args: list[str]) -> bool:
        import subprocess
        return subprocess.run(["shutdown", *args], capture_output=True, timeout=10,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0


def shown(name: str) -> str:
    """A file's name as he may trust it: no hidden or right-to-left characters in it."""
    return "".join(c for c in str(name) if not unicodedata.category(c).startswith("C"))[:120]


class Risky:
    def __init__(self, app=None, world=None, pc: RiskyPC | None = None):
        self.app, self.world, self.pc = app, world, pc or RiskyPC()

    def specs(self) -> list[dict]:
        return [
            {"name": "delete_files",
             "description": "Move files or folders to the Recycle Bin, by the f ids find_files gave. "
                            "The PC shows him their names and waits for his yes.",
             "input_schema": {"type": "object", "properties": {"ids": {
                 "type": "array", "items": {"type": "string"}}}, "required": ["ids"]}},
            {"name": "empty_recycle_bin",
             "description": "Empty the Recycle Bin: what is in it is gone for good.",
             "input_schema": {"type": "object", "properties": {}}},
            {"name": "pc_power",
             "description": "Turn this PC off, restart it, or sign out of Windows. Not for Jarvis itself.",
             "input_schema": {"type": "object", "properties": {"do": {
                 "type": "string", "enum": list(POWER)}}, "required": ["do"]}}]

    def label(self, name: str, args: dict) -> str:
        return ""

    def run(self, name: str, args: dict, said: str = "", cancel=None) -> Done:
        done = getattr(self, "_" + name)(args)
        if name == "pc_power" and done.step is not None:
            done.step = replace(done.step, targets=power_targets(args["do"], said))
        return done

    # ---- files ----

    def _delete_files(self, args: dict) -> Done:
        ids = list(dict.fromkeys(str(i).strip().lower() for i in args.get("ids") or ()))
        find = getattr(self.world, "file_path", None)
        paths = [find(i) if find is not None else "" for i in ids]
        if not ids or not all(paths):
            return Done(False, "I need the f ids of the files: use find_files first.")
        if len(ids) > AT_ONCE:
            return Done(False, f"At most {AT_ONCE} at once, so that he can read what goes.")
        gone = [i for i, p in zip(ids, paths) if not self.pc.mark(p)]
        if gone:
            return Done(False, f"{', '.join(gone)}: not there any more.")
        return self._ask_delete(ids, paths)

    def _ask_delete(self, ids: list[str], paths: list[str]) -> Done:
        bare = not all(self.pc.has_bin(p) for p in paths)
        names = ", ".join(self._name(p) for p in paths)
        line = f"Delete for good (that drive has no Recycle Bin): {names}" if bare else \
            f"Move to the Recycle Bin: {names}"

        def now() -> str:
            return "\n".join(self.pc.mark(p) for p in paths)
        target = now()

        def go(cancel=None) -> Done:
            if now() != target:
                if not all(self.pc.mark(p) for p in paths):
                    return Done(False, "Something of it isn't there any more, so I deleted nothing.")
                return self._ask_delete(ids, paths)
            return self._delete(ids, paths, bare, cancel)
        return Done(False, "It waits for his yes.", ask=line, go=go,
                    step=Step("B", line, target, for_good=bare, now=now, files=tuple(paths),
                              full=any(self.pc.is_folder(p) and not self.pc.is_empty(p) for p in paths)))

    def _name(self, path: str) -> str:
        p = PureWindowsPath(path)
        what = "the folder " if self.pc.is_folder(path) else ""
        return f"{what}\"{shown(p.name)}\" in {shown(p.parent.name or str(p.parent))}" + (
            " with everything in it" if what else "")

    def _delete(self, ids: list[str], paths: list[str], for_good: bool, cancel) -> Done:
        did, left, since = [], [], time.time()
        for i, p in zip(ids, paths):
            if cancel is not None and cancel.is_set():
                left.append(p)
                continue
            acted()
            (did if self.pc.delete(p, for_good) else left).append(p)
        where = "Deleted for good" if for_good else "In the Recycle Bin"
        text = f"{where}: {', '.join(shown(PureWindowsPath(p).name) for p in did)}." if did else ""
        back = None if for_good or not did else lambda cancel=None: self._restore(did, since, cancel)
        if left:
            rest = ", ".join(shown(PureWindowsPath(p).name) for p in left)
            if for_good and did:                 # "undo" must not reach past it to an older step
                def back(cancel=None) -> Done:
                    return Done(False, "What was deleted for good can't be brought back.")
            return Done(False, f"{text} Not deleted: {rest}.".strip(), unsure=False, undo=back)
        return Done(True, text, closed=[i for i in ids], undo=back)

    def _restore(self, paths: list[str], since: float, cancel=None) -> Done:
        """"undo": each file back to where it lay. No path of it goes to Claude, only the names."""
        back, left = [], []
        for p in paths:
            if cancel is not None and cancel.is_set():
                left.append(shown(PureWindowsPath(p).name))
                continue
            acted()
            try:
                ok = not self.pc.mark(p) and self.pc.restore(p, since)
            except Exception as e:               # its words would hold a path
                log.warning("control mode: bringing a file back failed (%s)", type(e).__name__)
                ok = False
            (back if ok else left).append(shown(PureWindowsPath(p).name))
        text = f"Back where it was: {', '.join(back)}." if back else ""
        if left:
            return Done(False, f"{text} Not brought back: {', '.join(left)}. I can't open the Recycle Bin: he finds it there, unless it was "
                               "emptied, and Restore on a right click brings it back.".strip())
        return Done(True, text)

    # ---- the Recycle Bin ----

    def _empty_recycle_bin(self, args: dict) -> Done:
        try:
            n, names = self.pc.in_bin()
        except Exception:
            log.debug("control mode: couldn't read the Recycle Bin", exc_info=True)
            return Done(False, "The Recycle Bin can't be read right now, so I left it alone.")
        if not n:
            return Done(True, "The Recycle Bin is empty already.")
        rest = n - len(names)
        line = f"Delete for good what is in the Recycle Bin: {', '.join(map(shown, names))}" + (
            f" and {rest} more" if rest > 0 else "")

        def now() -> str:
            m, some = self.pc.in_bin()
            return f"{m}|" + "|".join(some)
        target = f"{n}|" + "|".join(names)

        def go(cancel=None) -> Done:
            if now() != target:
                return self._empty_recycle_bin({})
            if cancel is not None and cancel.is_set():
                return Done(False, "Stopped. The Recycle Bin is as it was.")
            acted()
            ok = self.pc.empty_bin()
            return Done(ok, f"The Recycle Bin is empty: {n} gone for good." if ok else
                        "Windows didn't empty the Recycle Bin.")
        return Done(False, "It waits for his yes.", ask=line, go=go,
                    step=Step("B", line, target, for_good=True, now=now, say="empty the recycle bin"))

    # ---- the PC ----

    def _pc_power(self, args: dict) -> Done:
        line, what = POWER[args["do"]]

        def go(cancel=None) -> Done:
            if cancel is not None and cancel.wait(POWER_WAIT_S):
                return Done(False, "Stopped. The PC stays as it is.")
            acted()
            return Done(True, "Windows is closing down now.") if self.pc.power(what) else \
                Done(False, "Windows didn't do it.")
        return Done(False, "It waits for his yes.", ask=line, go=go, step=Step("B", line, args["do"], must=True))
