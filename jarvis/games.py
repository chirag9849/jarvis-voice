"""Is a GPU-heavy game running? Then Jarvis keeps off the graphics card.

Design note: "if I'm playing something like some game which requires a lot of
FPS, for which I require my graphics card, so like Counter-Strike 2 or Fortnite or FIFA
... you have to make sure it doesn't use the backup model which takes my graphics card,
so that my FPS don't drop in the game. Like, it has to be a hard rule."

Jarvis's GPU users (control mode's local model, local Whisper, the Whisper trainer) ask
`gpu_game()` / `is_gaming()` and stay off the card while it says a game runs. Missing a
game drops his FPS, so this leans towards "game"; but browsers, video players and
Wallpaper Engine (under steamapps\\common, always on the GPU) never count.

What counts (any one, except the never-a-game list):
1. a known game executable (cs2.exe, FortniteClient-Win64-Shipping.exe, FC26.exe ...),
   or an Unreal Engine game build (*-Win64-Shipping.exe), plus `[games] extra`;
2. a process whose .exe lives in a games library: Steam's steamapps\\common (every
   library in libraryfolders.vdf), Epic / Ubisoft / GOG / EA install folders, and any
   folder named Games, XboxGames, Epic Games, EA Games, Riot Games, Rockstar Games ...
   (launchers, redistributables, crash reporters and anti-cheat helpers in them don't);
   or an .exe with game engine files next to it (UnityPlayer.dll, steam_api64.dll);
3. Windows says a full-screen Direct3D app runs (SHQueryUserNotificationState) and the
   app in front isn't on the never list;
4. the app in front kept the graphics card's 3D engine >= 30% busy for 3 checks in a row
   (Windows' "GPU Engine" counters, ~1 ms a check).
3 and 4 then count that process as a game until it exits (alt-tab doesn't end it).
A game counts from when it's seen until `hold` (10 s) after it's gone.

Cost (measured 2026-11-18 on this PC, 299 processes): one check ~3 ms of CPU; every
2 s = ~0.15% of one core. The process list uses psutil's cached names; each process's
path is read once (QueryFullProcessImageNameW), not every check.
"""
from __future__ import annotations

import ctypes
import glob
import json
import logging
import os
import queue
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

log = logging.getLogger("jarvis")

# -- what counts --------------------------------------------------------------------------

# Known GPU-heavy games: lower-case .exe name -> the name shown.
KNOWN: dict[str, str] = {
    "cs2.exe": "Counter-Strike 2",
    "csgo.exe": "Counter-Strike: Global Offensive",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "fortniteclient-win64-shipping_eac.exe": "Fortnite",
    "fortniteclient-win64-shipping_be.exe": "Fortnite",
    "fortniteclient-win64-shipping_eac_eos.exe": "Fortnite",
    "fc24.exe": "EA SPORTS FC 24",
    "fc25.exe": "EA SPORTS FC 25",
    "fc26.exe": "EA SPORTS FC 26",
    "fc27.exe": "EA SPORTS FC 27",
    "fifa19.exe": "FIFA 19",
    "fifa20.exe": "FIFA 20",
    "fifa21.exe": "FIFA 21",
    "fifa22.exe": "FIFA 22",
    "fifa23.exe": "FIFA 23",
    "valorant-win64-shipping.exe": "VALORANT",
    "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends",
    "gta5.exe": "Grand Theft Auto V",
    "gta5_enhanced.exe": "Grand Theft Auto V",
    "rdr2.exe": "Red Dead Redemption 2",
    "cyberpunk2077.exe": "Cyberpunk 2077",
    "eldenring.exe": "Elden Ring",
    "overwatch.exe": "Overwatch 2",
    "rocketleague.exe": "Rocket League",
    "dota2.exe": "Dota 2",
    "tslgame.exe": "PUBG",
    "cod.exe": "Call of Duty",
    "modernwarfare.exe": "Call of Duty: Modern Warfare",
    "blackops6.exe": "Call of Duty: Black Ops 6",
    "league of legends.exe": "League of Legends",
    "rainbowsix.exe": "Rainbow Six Siege",
    "rainbowsix_vulkan.exe": "Rainbow Six Siege",
    "destiny2.exe": "Destiny 2",
    "bf2042.exe": "Battlefield 2042",
    "bf6.exe": "Battlefield 6",
    "marvel-win64-shipping.exe": "Marvel Rivals",
    "deadbydaylight-win64-shipping.exe": "Dead by Daylight",
    "palworld-win64-shipping.exe": "Palworld",
    "helldivers2.exe": "Helldivers 2",
    "starfield.exe": "Starfield",
    "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3",
    "hogwartslegacy.exe": "Hogwarts Legacy",
    "forzahorizon4.exe": "Forza Horizon 4",
    "forzahorizon5.exe": "Forza Horizon 5",
    "witcher3.exe": "The Witcher 3",
    "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft",
    "diablo iv.exe": "Diablo IV",
    "wow.exe": "World of Warcraft",
    "mk12.exe": "Mortal Kombat 1",
    "spider-man2.exe": "Marvel's Spider-Man 2",
    "re7.exe": "Resident Evil 7",
    "cities2.exe": "Cities: Skylines II",
    "shproto-win64-shipping.exe": "Silent Hill 2",
    "awayout.exe": "A Way Out",
}

# Never a game, wherever it lives: browsers, players, wallpapers, overlays, launchers,
# anti-cheat helpers, Windows' own windows and Jarvis's own processes.
NEVER: frozenset[str] = frozenset({
    # browsers
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
    "arc.exe", "chromium.exe", "iexplore.exe", "msedgewebview2.exe", "zen.exe",
    "librewolf.exe", "waterfox.exe",
    # video and music players
    "vlc.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe", "mpc-be64.exe", "mpv.exe",
    "potplayer.exe", "potplayer64.exe", "potplayermini.exe", "potplayermini64.exe",
    "wmplayer.exe", "microsoft.media.player.exe", "video.ui.exe", "music.ui.exe",
    "netflix.exe", "plex.exe", "plex htpc.exe", "kodi.exe", "stremio.exe", "smplayer.exe",
    "spotify.exe", "applemusic.exe",
    # Wallpaper Engine (lives in steamapps\common, uses the GPU all the time) and Lively
    "wallpaper32.exe", "wallpaper64.exe", "webwallpaper32.exe", "wallpaperservice32.exe",
    "wallpaperservice32_c.exe", "lively.exe", "livelywpf.exe",
    # Windows itself
    "system", "system idle process", "registry", "dwm.exe", "explorer.exe", "csrss.exe",
    "winlogon.exe", "logonui.exe", "lockapp.exe", "searchhost.exe", "searchapp.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe",
    "applicationframehost.exe", "systemsettings.exe", "taskmgr.exe", "svchost.exe",
    "dllhost.exe", "rundll32.exe", "sihost.exe", "ctfmon.exe", "screenclippinghost.exe",
    "snippingtool.exe", "windowsterminal.exe", "conhost.exe", "openconsole.exe",
    "cmd.exe", "powershell.exe", "pwsh.exe", "werfault.exe", "mmc.exe",
    # NVIDIA / AMD apps and overlays, recording, chat, monitoring
    "nvidia overlay.exe", "nvidia share.exe", "nvidia app.exe", "nvidia broadcast.exe",
    "nvcontainer.exe", "nvdisplay.container.exe", "nvsphelper64.exe", "nvcplui.exe",
    "nvidia web helper.exe", "radeonsoftware.exe", "amdrsserv.exe", "amdow.exe",
    "amdrssrcext.exe", "atieclxx.exe", "cncmd.exe", "obs64.exe", "obs32.exe",
    "obs-browser-page.exe", "streamlabs obs.exe", "discord.exe", "discordptb.exe",
    "discordcanary.exe", "msiafterburner.exe", "rtss.exe", "hwinfo64.exe", "icue.exe",
    "gamebar.exe", "gamebarftserver.exe", "xboxgamebar.exe", "xboxpcapp.exe",
    "gamingservices.exe", "gamingservicesnet.exe", "losslessscaling.exe",
    # the Claude app and Jarvis's own processes
    "claude.exe", "python.exe", "pythonw.exe", "llama-server.exe", "whisper-server.exe",
    "wispr flow.exe",
    # launchers and stores
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "gameoverlayui.exe",
    "gameoverlayui64.exe", "steamerrorreporter.exe", "steamerrorreporter64.exe",
    "streaming_client.exe", "epicgameslauncher.exe", "epicwebhelper.exe",
    "epiconlineservices.exe", "epiconlineserviceshost.exe",
    "epiconlineservicesuserhelper.exe", "eadesktop.exe", "eabackgroundservice.exe",
    "eaconnect_microsoft.exe", "ealauncher.exe", "origin.exe", "originwebhelperservice.exe",
    "upc.exe", "ubisoftconnect.exe", "uplaywebcore.exe", "ubisoftgamelauncher.exe",
    "ubisoftgamelauncher64.exe", "battle.net.exe", "battle.net launcher.exe",
    "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe",
    "riotclientcrashhandler.exe", "leagueclient.exe", "leagueclientux.exe",
    "leagueclientuxrender.exe", "launcher.exe", "rockstarservice.exe",
    "socialclubhelper.exe", "playgtav.exe", "gogalaxy.exe", "galaxyclient.exe",
    "galaxyclient helper.exe", "galaxycommunication.exe", "faceit.exe", "faceitservice.exe",
    # anti-cheat and crash handlers (they run next to a game, never as one)
    "easyanticheat.exe", "easyanticheat_eos.exe", "beservice.exe", "beservice_x64.exe",
    "vgc.exe", "vgtray.exe", "crashpad_handler.exe", "crashreportclient.exe",
    "unitycrashhandler64.exe", "unitycrashhandler32.exe",
    "eosoverlayrenderer-win64-shipping.exe", "eosoverlayrenderer-win32-shipping.exe",
})

# These need the graphics card for themselves, like a game (a design rule), but nobody plays them: Jarvis hears, types and
# clicks beside them as ever (24 Dec 2026: with Rekordbox open, control mode took no order at all). is_playing().
CARD_ONLY: frozenset[str] = frozenset({"rekordbox.exe", "ravescreen.exe"})

# Folders whose programs are never games, even inside a games library.
NEVER_FOLDERS: tuple[str, ...] = (
    "\\wallpaper_engine\\", "\\steamworks shared\\", "\\_commonredist\\",
    "\\commonredist\\", "\\directxredist\\", "\\gameinputredist\\", "\\redist\\",
    "\\epic games\\launcher\\", "\\epic online services\\", "\\riot client\\",
    "\\rockstar games\\launcher\\", "\\rockstar games\\social club\\",
    "\\xboxgames\\gamesave\\", "\\easyanticheat\\", "\\battleye\\",
    "\\steam controller configs\\", "\\__installer\\", "\\_redist\\", "\\crashreporter\\",
)

# .exe names inside a library that are helpers, not the game.
_HELPER = re.compile(
    r"launcher|bootstrap|setup|install|unins|redist|prereq|dxsetup|crashhandler|"
    r"crashreport|crash_report|crashpad|reporter|updater|patcher|helper|service|"
    r"uploader|cefprocess|cefsubprocess|browsersubprocess|easyanticheat|beservice|"
    r"battleye|dotnet|vcredist", re.I)

# Folder names that hold games, one folder per game below them.
GAME_FOLDERS = frozenset({"games", "xboxgames", "epic games", "ea games", "origin games",
                          "riot games", "rockstar games", "gog games", "my games"})

# Files that sit next to a game's .exe.
ENGINE_FILES = ("unityplayer.dll", "steam_api64.dll", "steam_api.dll")
_SHIPPING = re.compile(r"-win(64|gdk)-shipping(_\w+)?\.exe$", re.I)
_GENERIC_DIR = re.compile(r"^(bin|bin64|binaries|win64|x64|x86|win32|game|release|retail|"
                          r"shipping|live|content|common|data)$", re.I)

QUNS_RUNNING_D3D_FULL_SCREEN = 3

DEFAULTS = {
    "extra": [],          # more game .exe names
    "never": [],          # more .exe names that are never a game
    "folders": [],        # more game library folders (one folder per game below)
    "interval": 2.0,      # seconds between checks
    "hold": 10.0,         # a game still counts this long after it's gone
    "gpu_check": True,    # rule 4
    "gpu_level": 30.0,    # % of the 3D engine
    "gpu_checks": 3,      # checks in a row
}
LIB_REFRESH_S = 1800      # re-read the game libraries this often (new installs)


@dataclass
class Settings:
    known: dict = field(default_factory=lambda: dict(KNOWN))
    never: frozenset = NEVER
    folders: tuple = ()
    interval: float = 2.0
    hold: float = 10.0
    gpu_check: bool = True
    gpu_level: float = 30.0
    gpu_checks: int = 3

    @classmethod
    def from_config(cls, cfg: dict | None) -> "Settings":
        g = dict(DEFAULTS)
        g.update((cfg or {}).get("games") or {})
        known = dict(KNOWN)
        for exe in g.get("extra") or []:
            key = _exe_name(exe)
            if key:
                known.setdefault(key, _pretty_stem(str(exe).strip()))
        never = set(NEVER) | {e for e in (_exe_name(x) for x in g.get("never") or []) if e}
        for e in never:
            known.pop(e, None)
        return cls(known=known, never=frozenset(never),
                   folders=tuple(str(f) for f in g.get("folders") or []),
                   interval=max(0.05, float(g.get("interval", 2.0))),
                   hold=max(0.0, float(g.get("hold", 10.0))),
                   gpu_check=bool(g.get("gpu_check", True)),
                   gpu_level=float(g.get("gpu_level", 30.0)),
                   gpu_checks=max(1, int(g.get("gpu_checks", 3))))


def _exe_name(s) -> str:
    s = str(s or "").strip().lower()
    if not s:
        return ""
    return s if s.endswith(".exe") else s + ".exe"


# -- names ----------------------------------------------------------------------------------

_RELEASE_TAGS = re.compile(r"(?i)[-_. ]*\b(steamrip(\.com)?|fitgirl|dodi|elamigos|repack|"
                           r"tenoke|skidrow|razor1911)\b")


def _pretty(folder: str) -> str:
    """'Road-Racer-2-Repack' -> 'Road Racer 2'."""
    s = re.sub(r"\[.*?\]|\(.*?\)|[\u2122\u00ae\u00a9]", " ", folder)
    s = _RELEASE_TAGS.sub(" ", s)
    if " " not in s.strip():
        s = re.sub(r"[-_.]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -_.")
    return s or folder


def _pretty_stem(exe: str) -> str:
    stem = exe[:-4] if exe.lower().endswith(".exe") else exe
    stem = re.sub(r"(?i)-win(64|gdk)-shipping(_\w+)?$", "", stem)
    return stem or exe


def _parts(path: str) -> list[str]:
    return [p for p in re.split(r"[\\/]+", path) if p]


# -- game libraries ---------------------------------------------------------------------------

@dataclass
class Libraries:
    """Where games are installed. `roots`: library folders with one folder per game
    below (lower-case path parts -> {game folder (lower): name}); `game_dirs`: one game's
    own folder (Epic, Ubisoft, GOG, EA) -> name; `app_roots`: a launcher's own install
    (Steam) whose files are never games, except its steamapps."""
    roots: dict = field(default_factory=dict)
    game_dirs: dict = field(default_factory=dict)
    app_roots: list = field(default_factory=list)

    def excluded(self, low_parts: list[str]) -> bool:
        joined = "\\" + "\\".join(low_parts) + "\\"
        if any(f in joined for f in NEVER_FOLDERS):
            return True
        for root in self.app_roots:
            n = len(root)
            if tuple(low_parts[:n]) == root and (len(low_parts) <= n or low_parts[n] != "steamapps"):
                return True
        return False

    def game_at(self, parts: list[str], low: list[str]) -> str | None:
        """The game whose folder holds this .exe (path parts, and the same lower-cased),
        else None."""
        best = None
        for d, name in self.game_dirs.items():
            if len(low) > len(d) and tuple(low[:len(d)]) == d and (best is None or len(d) > best[0]):
                best = (len(d), name)
        if best:
            return best[1]
        for root, names in self.roots.items():
            n = len(root)
            if len(low) > n and tuple(low[:n]) == root:
                if len(low) == n + 1:                        # the .exe right in the library
                    return _pretty_stem(parts[-1])
                return names.get(low[n]) or _pretty(parts[n])
        # any "...\steamapps\common\<game>\..."
        for i in range(len(low) - 3):
            if low[i] == "steamapps" and low[i + 1] == "common":
                return _pretty(parts[i + 2])
        # any "...\Games\<game>\..." (the innermost such folder: "Games\Riot Games\VALORANT")
        for i in range(len(low) - 3, -1, -1):
            if low[i] in GAME_FOLDERS and low[i + 1] not in GAME_FOLDERS:
                return _pretty(parts[i + 1])
        return None


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _reg_values(root, key: str, names: tuple[str, ...]) -> list[dict]:
    """For every subkey of `key`: the wanted string values. Empty on any error."""
    out = []
    try:
        import winreg
        with winreg.OpenKey(root, key) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                vals = {}
                try:
                    with winreg.OpenKey(k, sub) as sk:
                        for n in names:
                            try:
                                vals[n] = str(winreg.QueryValueEx(sk, n)[0])
                            except OSError:
                                pass
                except OSError:
                    continue
                if vals:
                    out.append(vals)
    except Exception:
        pass
    return out


def _reg_value(root, key: str, name: str) -> str | None:
    try:
        import winreg
        with winreg.OpenKey(root, key) as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except Exception:
        return None


def steam_roots() -> list[str]:
    """Steam's install folders: from the registry, else the usual places."""
    out = []
    try:
        import winreg
        for root, key, name in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                                (winreg.HKEY_LOCAL_MACHINE,
                                 r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            v = _reg_value(root, key, name)
            if v:
                out.append(v)
    except Exception:
        pass
    out += [r"D:\Steam", r"C:\Program Files (x86)\Steam"]
    seen, uniq = set(), []
    for p in out:
        p = os.path.normpath(p)
        if p.lower() not in seen and os.path.isdir(p):
            seen.add(p.lower())
            uniq.append(p)
    return uniq


def steam_libraries(steam_root: str) -> list[str]:
    """Every Steam library folder (libraryfolders.vdf), the Steam folder first."""
    libs = [steam_root]
    for vdf in (os.path.join(steam_root, "steamapps", "libraryfolders.vdf"),
                os.path.join(steam_root, "config", "libraryfolders.vdf")):
        for m in re.finditer(r'"path"\s+"((?:[^"\\]|\\.)*)"', _read_text(vdf)):
            libs.append(m.group(1).replace("\\\\", "\\"))
    seen, uniq = set(), []
    for p in libs:
        p = os.path.normpath(p)
        if p.lower() not in seen:
            seen.add(p.lower())
            uniq.append(p)
    return uniq


def steam_names(library: str) -> dict[str, str]:
    """{install folder (lower): game name} from the library's appmanifest files."""
    names = {}
    for acf in glob.glob(os.path.join(library, "steamapps", "appmanifest_*.acf")):
        text = _read_text(acf)
        name = re.search(r'"name"\s+"([^"]*)"', text)
        folder = re.search(r'"installdir"\s+"([^"]*)"', text)
        if name and folder:
            names[folder.group(1).lower()] = _pretty(name.group(1))
    return names


def _epic_games() -> list[tuple[str, str]]:
    base = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                        "Epic", "EpicGamesLauncher", "Data", "Manifests")
    out = []
    for item in glob.glob(os.path.join(base, "*.item")):
        try:
            j = json.loads(_read_text(item))
            if j.get("InstallLocation"):
                out.append((j["InstallLocation"], _pretty(j.get("DisplayName") or "")
                            or _pretty(os.path.basename(j["InstallLocation"]))))
        except Exception:
            continue
    return out


def _registry_games() -> list[tuple[str, str]]:
    """Ubisoft, GOG and EA install folders from the registry (best effort)."""
    out = []
    try:
        import winreg
        hk = winreg.HKEY_LOCAL_MACHINE
    except Exception:
        return out
    for v in _reg_values(hk, r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs", ("InstallDir",)):
        d = v.get("InstallDir")
        if d:
            out.append((d, _pretty(os.path.basename(os.path.normpath(d)))))
    for v in _reg_values(hk, r"SOFTWARE\WOW6432Node\GOG.com\Games", ("path", "gameName")):
        if v.get("path"):
            out.append((v["path"], _pretty(v.get("gameName") or os.path.basename(v["path"]))))
    for v in _reg_values(hk, r"SOFTWARE\WOW6432Node\EA Games", ("Install Dir", "DisplayName")):
        if v.get("Install Dir"):
            d = v["Install Dir"]
            out.append((d, _pretty(v.get("DisplayName") or os.path.basename(os.path.normpath(d)))))
    return out


def find_libraries(extra_folders=()) -> Libraries:
    libs = Libraries()
    for steam in steam_roots():
        libs.app_roots.append(tuple(p.lower() for p in _parts(steam)))
        for lib in steam_libraries(steam):
            common = tuple(p.lower() for p in _parts(os.path.join(lib, "steamapps", "common")))
            libs.roots[common] = steam_names(lib)
    for d, name in _epic_games() + _registry_games():
        parts = tuple(p.lower() for p in _parts(d))
        if len(parts) >= 2:                      # never a whole drive
            libs.game_dirs[parts] = name
    for f in extra_folders:
        parts = tuple(p.lower() for p in _parts(str(f)))
        if parts:
            libs.roots.setdefault(parts, {})
    return libs


# -- Windows calls ----------------------------------------------------------------------------

class _FmtValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _FmtItem(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _FmtValue)]


PDH_MORE_DATA = 0x800007D2
PDH_NO_DATA = 0x800007D5
PDH_FMT_DOUBLE_NOCAP = 0x200 | 0x8000
_PDH_PID = re.compile(r"^pid_(\d+)_", re.I)


class _GpuEngines:
    """Per-process 3D engine use from Windows' "GPU Engine" counters. Opening costs
    ~0.2 s of CPU once; each sample ~1 ms. Use from one thread only."""

    PATH = r"\GPU Engine(*engtype_3D)\Utilization Percentage"

    def __init__(self):
        self._q = None
        self._c = None
        self.failed = False
        self._pdh = None

    def _open(self) -> bool:
        try:
            pdh = ctypes.WinDLL("pdh")
            pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t,
                                          ctypes.POINTER(wintypes.HANDLE)]
            pdh.PdhOpenQueryW.restype = wintypes.LONG
            pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR,
                                                  ctypes.c_size_t,
                                                  ctypes.POINTER(wintypes.HANDLE)]
            pdh.PdhAddEnglishCounterW.restype = wintypes.LONG
            pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
            pdh.PdhCollectQueryData.restype = wintypes.LONG
            pdh.PdhGetFormattedCounterArrayW.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
            pdh.PdhGetFormattedCounterArrayW.restype = wintypes.LONG
            pdh.PdhCloseQuery.argtypes = [wintypes.HANDLE]
            pdh.PdhCloseQuery.restype = wintypes.LONG
            q, c = wintypes.HANDLE(), wintypes.HANDLE()
            st = pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) & 0xFFFFFFFF
            if st:
                log.info("games: GPU counters unavailable (open 0x%08X); rule 4 off", st)
                return False
            st = pdh.PdhAddEnglishCounterW(q, self.PATH, 0, ctypes.byref(c)) & 0xFFFFFFFF
            if st:
                pdh.PdhCloseQuery(q)
                log.info("games: GPU counters unavailable (add 0x%08X); rule 4 off", st)
                return False
            self._pdh, self._q, self._c = pdh, q, c
            return True
        except Exception:
            log.info("games: GPU counters unavailable; rule 4 off", exc_info=True)
            return False

    def sample(self) -> dict[int, float] | None:
        """{pid: % of the 3D engine} since the last sample; None if unavailable."""
        if self.failed:
            return None
        if self._q is None and not self._open():
            self.failed = True
            return None
        pdh = self._pdh
        st = pdh.PdhCollectQueryData(self._q) & 0xFFFFFFFF
        if st == PDH_NO_DATA:
            return {}
        if st:
            return {}
        for _ in range(2):
            size, count = wintypes.DWORD(0), wintypes.DWORD(0)
            st = pdh.PdhGetFormattedCounterArrayW(self._c, PDH_FMT_DOUBLE_NOCAP, ctypes.byref(size),
                                                  ctypes.byref(count), None) & 0xFFFFFFFF
            if st != PDH_MORE_DATA or not size.value:
                return {}
            buf = (ctypes.c_byte * size.value)()
            st = pdh.PdhGetFormattedCounterArrayW(self._c, PDH_FMT_DOUBLE_NOCAP, ctypes.byref(size),
                                                  ctypes.byref(count), buf) & 0xFFFFFFFF
            if st == PDH_MORE_DATA:
                continue
            if st:
                return {}
            items = ctypes.cast(buf, ctypes.POINTER(_FmtItem))
            out: dict[int, float] = {}
            for i in range(count.value):
                it = items[i]
                if it.FmtValue.CStatus not in (0, 1) or not it.szName:
                    continue
                m = _PDH_PID.match(it.szName)
                if m:
                    pid = int(m.group(1))
                    out[pid] = out.get(pid, 0.0) + max(0.0, it.FmtValue.doubleValue)
            return out
        return {}

    def close(self) -> None:
        if self._q is not None:
            try:
                self._pdh.PdhCloseQuery(self._q)
            except Exception:
                pass
        self._q = self._c = None


class WinSources:
    """The real world, read only: processes, paths, the window in front, Windows'
    notification state, GPU counters, files next to an .exe."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    def __init__(self):
        self._api = None
        self._gpu = None

    def _win(self):
        if self._api is None:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                       wintypes.LPWSTR,
                                                       ctypes.POINTER(wintypes.DWORD)]
            k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            u32 = ctypes.WinDLL("user32", use_last_error=True)
            u32.GetForegroundWindow.argtypes = []
            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u32.GetWindowThreadProcessId.restype = wintypes.DWORD
            sh = ctypes.WinDLL("shell32")
            sh.SHQueryUserNotificationState.argtypes = [ctypes.POINTER(ctypes.c_int)]
            sh.SHQueryUserNotificationState.restype = ctypes.c_long
            self._api = (k32, u32, sh)
        return self._api

    def list_procs(self) -> list[tuple[int, str]]:
        import psutil
        out = []
        for p in psutil.process_iter(["name"]):
            name = p.info.get("name")
            if name:
                out.append((p.pid, name))
        return out

    def path_of(self, pid: int) -> str | None:
        if not pid:
            return None
        k32 = self._win()[0]
        h = k32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return buf.value or None
            return None
        finally:
            k32.CloseHandle(h)

    def foreground_pid(self) -> int | None:
        _, u32, _ = self._win()
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        if not u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return None
        return pid.value or None

    def notification_state(self) -> int | None:
        sh = self._win()[2]
        v = ctypes.c_int(0)
        if sh.SHQueryUserNotificationState(ctypes.byref(v)) != 0:
            return None
        return v.value

    def gpu_3d(self) -> dict[int, float] | None:
        if self._gpu is None:
            self._gpu = _GpuEngines()
        return self._gpu.sample()

    def close(self) -> None:
        if self._gpu is not None:
            self._gpu.close()
            self._gpu = None

    @staticmethod
    def has_file(folder: str, name: str) -> bool:
        return os.path.isfile(os.path.join(folder, name))

    @staticmethod
    def libraries(extra_folders=()) -> Libraries:
        return find_libraries(extra_folders)


# -- the detector -----------------------------------------------------------------------------

# Rule order when several games show at once (lower first).
_P_KNOWN, _P_LIBRARY, _P_ENGINE, _P_FULLSCREEN, _P_GPU = range(5)


class Detector:
    """Checks what runs and keeps the answer, with the `hold` after a game is gone.
    `sources` gives the world (WinSources, or fakes in tests); `clock` the time."""

    def __init__(self, sources=None, settings: Settings | None = None, clock=time.monotonic,
                 notify=None):
        self.sources = sources or WinSources()
        self.settings = settings or Settings()
        self.clock = clock
        self.notify = notify                  # called with the new name or None
        self._state = threading.Lock()
        self._checking = threading.Lock()
        self.game: str | None = None
        self.why: str | None = None
        self.since: float | None = None
        self._last_seen = float("-inf")
        self.checked_at: float | None = None
        self.check_ms: float | None = None
        self._libs: Libraries | None = None
        self._libs_at = float("-inf")
        self._cache: dict = {}                # (pid, name) -> (prio, game, why) or None
        self._dirs: dict = {}                 # folder (lower) -> engine files there?
        self._sticky: dict = {}               # pid -> (exe name, game, why): rules 3 and 4
        self._streak = (None, 0)              # (pid, checks in a row over gpu_level)
        self._errors = 0
        self.card_only = False                # what runs only needs the card (CARD_ONLY), it isn't played
        self._played_at = float("-inf")

    # .. one check ..

    def libraries(self) -> Libraries:
        now = self.clock()
        if self._libs is None or now - self._libs_at >= LIB_REFRESH_S:
            try:
                self._libs = self.sources.libraries(self.settings.folders)
            except Exception:
                log.debug("games: couldn't read the game libraries", exc_info=True)
                self._libs = self._libs or Libraries()
            self._libs_at = now
            self._cache.clear()
        return self._libs

    def _engine_files(self, folder: str) -> bool:
        key = folder.lower()
        hit = self._dirs.get(key)
        if hit is None:
            if len(self._dirs) > 4000:
                self._dirs.clear()
            hit = False
            for f in ENGINE_FILES:
                try:
                    if self.sources.has_file(folder, f):
                        hit = True
                        break
                except Exception:
                    continue
            self._dirs[key] = hit
        return hit

    def classify(self, name: str, path: str | None):
        """(priority, game name, why) if this process is a game by rules 1-2, else None."""
        s = self.settings
        n = name.lower()
        if n in s.never:
            return None
        if n in s.known:
            return (_P_KNOWN, s.known[n], f"known game, {name}")
        if _HELPER.search(n[:-4] if n.endswith(".exe") else n):
            return None                       # launchers, installers, crash reporters ...
        if not path:
            if _SHIPPING.search(n):
                return (_P_ENGINE, _pretty_stem(name), f"Unreal Engine game, {name}")
            return None
        parts = _parts(path)
        low = [p.lower() for p in parts]
        windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
        if path.lower().startswith(windir + "\\"):
            return None
        libs = self.libraries()
        if libs.excluded(low):
            return None
        if _SHIPPING.search(n):
            return (_P_ENGINE, libs.game_at(parts, low) or _pretty_stem(name),
                    f"Unreal Engine game, {name}")
        game = libs.game_at(parts, low)
        if game:
            return (_P_LIBRARY, game, f"in a games library, {name}")
        folder = os.path.dirname(path)
        if folder and self._engine_files(folder):
            return (_P_ENGINE, self._folder_name(parts), f"game engine files next to {name}")
        return None

    @staticmethod
    def _folder_name(parts: list[str]) -> str:
        for p in reversed(parts[:-1]):
            if not _GENERIC_DIR.match(p) and not re.fullmatch(r"[A-Za-z]:", p):
                return _pretty(p)
        return _pretty_stem(parts[-1])

    def _label(self, pid: int, name: str):
        """A name for a process that counts by rule 3 or 4."""
        res = self._cache.get((pid, name))
        return res[1] if res else _pretty_stem(name)

    def check(self, with_gpu: bool = False):
        """Look once. Returns (game, why) or None, before the hold."""
        s = self.settings
        self.libraries()
        procs = self.sources.list_procs()
        names: dict[int, str] = {}
        found = []
        cache = {}
        for pid, name in procs:
            if not name:
                continue
            names[pid] = name
            key = (pid, name)
            if key in self._cache:
                res = self._cache[key]
            else:
                n = name.lower()
                path = None
                if n not in s.never and n not in s.known:
                    try:
                        path = self.sources.path_of(pid)
                    except Exception:
                        path = None
                res = self.classify(name, path)
            cache[key] = res
            if res:
                found.append(res)
        self._cache = cache
        # rules 3 and 4 keep a process as a game until it exits
        self._sticky = {pid: v for pid, v in self._sticky.items() if names.get(pid) == v[0]}
        try:
            fg = self.sources.foreground_pid()
        except Exception:
            fg = None
        fg_name = names.get(fg) if fg else None
        fg_ok = bool(fg_name) and fg_name.lower() not in s.never
        try:
            quns = self.sources.notification_state()
        except Exception:
            quns = None
        if quns == QUNS_RUNNING_D3D_FULL_SCREEN:
            if fg_ok and fg not in self._sticky:
                self._sticky[fg] = (fg_name, self._label(fg, fg_name),
                                    f"full-screen Direct3D, {fg_name}")
            elif not fg_name:
                found.append((_P_FULLSCREEN, "a full-screen game",
                              "Windows reports a full-screen Direct3D app"))
        if with_gpu and s.gpu_check:
            try:
                gpu = self.sources.gpu_3d()
            except Exception:
                gpu = None
            self._gpu_step(gpu, fg, fg_name, fg_ok)
        for pid, (exe, game, why) in self._sticky.items():
            found.append((_P_FULLSCREEN if why.startswith("full-screen") else _P_GPU, game, why))
        played = any(why.rsplit(", ", 1)[-1].lower() not in CARD_ONLY for _, _, why in found)
        now = self.clock()
        self._played_at = now if played else self._played_at
        self.card_only = bool(found) and not played and now - self._played_at >= s.hold
        if not found:
            return None
        for prio, game, why in found:            # keep the game already showing
            if game == self.game:
                return game, why
        prio, game, why = min(found, key=lambda f: (f[0], f[1]))
        return game, why

    def _gpu_step(self, gpu, fg, fg_name, fg_ok) -> None:
        s = self.settings
        if gpu is None or not fg_ok or fg in self._sticky:
            self._streak = (None, 0)
            return
        pct = gpu.get(fg, 0.0)
        if pct < s.gpu_level:
            self._streak = (None, 0)
            return
        n = self._streak[1] + 1 if self._streak[0] == fg else 1
        self._streak = (fg, n)
        if n >= s.gpu_checks:
            self._sticky[fg] = (fg_name, self._label(fg, fg_name),
                                f"kept the graphics card {pct:.0f}% busy, {fg_name}")
            self._streak = (None, 0)

    # .. keeping the answer ..

    def apply(self, found) -> None:
        """Take one check's result; the game ends `hold` s after it was last seen."""
        now = self.clock()
        change = None
        with self._state:
            self.checked_at = now
            if found:
                name, why = found
                self._last_seen = now
                if name != self.game:
                    old = self.game
                    self.game, self.why, self.since = name, why, now
                    change = ("on", name, why, old)
            elif self.game is not None and now - self._last_seen >= self.settings.hold:
                old = self.game
                self.game, self.why, self.since = None, None, None
                change = ("off", old, None, None)
        if change is None:
            return
        kind, name, why, old = change
        if kind == "on":
            if old:
                log.info("games: %s running (%s), was %s; local GPU models stay off",
                         name, why, old)
            else:
                log.info("games: %s running (%s), local GPU models off", name, why)
            new = name
        else:
            log.info("games: %s ended, local GPU models allowed again", name)
            new = None
        if self.notify is not None:
            try:
                self.notify(new)
            except Exception:
                log.debug("games: notify failed", exc_info=True)

    def tick(self, with_gpu: bool = False, blocking: bool = True) -> None:
        """One check and apply (one at a time). Errors are logged once in a while and
        the last answer stays."""
        if not self._checking.acquire(blocking=blocking):
            return
        try:
            t0 = time.perf_counter()
            try:
                found = self.check(with_gpu=with_gpu)
            except Exception:
                self.checked_at = self.clock()        # don't retry on every call
                self._errors += 1
                if self._errors in (1, 10, 100) or self._errors % 1000 == 0:
                    log.warning("games: check failed (%d times)", self._errors, exc_info=True)
                return
            self.check_ms = (time.perf_counter() - t0) * 1000
            self.apply(found)
        finally:
            self._checking.release()

    def quick(self) -> None:
        """A check from the caller's thread when no watcher keeps the answer fresh:
        at most once per `interval`, and never waits for another check."""
        if self.checked_at is not None and self.clock() - self.checked_at < self.settings.interval:
            return
        self.tick(with_gpu=False, blocking=False)


# -- module API -------------------------------------------------------------------------------

_lock = threading.RLock()
_detector: Detector | None = None
_listeners: list = []
_watcher: threading.Thread | None = None
_stop: threading.Event | None = None          # the running watcher's own stop flag
_events: "queue.Queue" = queue.Queue()
_dispatcher: threading.Thread | None = None


def configure(cfg: dict | None = None) -> None:
    """Settings from Jarvis's config (`[games]`). Without it, read config.toml once."""
    global _detector
    if cfg is None:
        try:
            from .config import load_config
            cfg = load_config()
        except Exception:
            log.debug("games: couldn't read the config, using defaults", exc_info=True)
            cfg = {}
    settings = Settings.from_config(cfg)
    with _lock:
        if _detector is None:
            _detector = Detector(settings=settings, notify=_notify)
        else:
            _detector.settings = settings
            _detector._cache.clear()
            _detector._libs_at = float("-inf")


def _get() -> Detector:
    if _detector is None:
        configure()
    return _detector


def _watching() -> bool:
    return _watcher is not None and _watcher.is_alive()


def gpu_game() -> str | None:
    """The GPU-heavy game running now ("Counter-Strike 2"), else None. Reads the kept
    answer; without the watcher (or before its first check) it looks once itself, at
    most every `interval`, never waiting on another check (~3 ms)."""
    try:
        d = _get()
        if not _watching() or d.checked_at is None:
            d.quick()
        return d.game
    except Exception:
        log.debug("games: gpu_game failed", exc_info=True)
        return None


def is_gaming() -> bool:
    return gpu_game() is not None


def is_playing() -> bool:
    """Is a real game running? For whatever hears, types or clicks. is_gaming() is for the graphics card: it says yes
    for CARD_ONLY programs too."""
    return is_gaming() and not _get().card_only


def status() -> dict:
    """What it knows, for logs and checks."""
    d = _get()
    return {"game": d.game, "why": d.why, "watching": _watching(),
            "check_ms": None if d.check_ms is None else round(d.check_ms, 2),
            "interval": d.settings.interval, "hold": d.settings.hold}


def _notify(name) -> None:
    """Queue a change for the callbacks registered right now (in order)."""
    with _lock:
        callbacks = tuple(_listeners)
    if callbacks:
        _events.put((name, callbacks))
        _ensure_dispatcher()


def _ensure_dispatcher() -> None:
    global _dispatcher
    with _lock:
        if _dispatcher is None or not _dispatcher.is_alive():
            _dispatcher = threading.Thread(target=_dispatch, daemon=True, name="games-notify")
            _dispatcher.start()


def _dispatch() -> None:
    """Runs on_change callbacks in order, off the watcher thread: a slow one only delays
    the next callback, never a check."""
    while True:
        name, callbacks = _events.get()
        for cb in callbacks:
            try:
                cb(name)
            except Exception:
                log.exception("games: on_change callback failed")


def _loop(stop: threading.Event, d: Detector) -> None:
    first = True
    try:
        while not stop.is_set():
            # The first check skips the GPU counters (opening them takes ~0.2 s), so the
            # first answer is there in ~30 ms.
            d.tick(with_gpu=not first)
            first = False
            stop.wait(d.settings.interval)
    finally:
        try:
            d.sources.close()
        except Exception:
            pass


def start(on_change=None) -> None:
    """Start the watcher (once); `on_change(name_or_None)` is called when the game
    starts or ends. Safe to call again to add another callback."""
    global _watcher, _stop
    d = _get()
    with _lock:
        if on_change is not None and on_change not in _listeners:
            _listeners.append(on_change)
        if _watching() and _stop is not None and not _stop.is_set():
            return
        _stop = threading.Event()
        _watcher = threading.Thread(target=_loop, args=(_stop, d), daemon=True, name="games")
        _watcher.start()


def stop() -> None:
    """Stop the watcher and drop the callbacks. The last answer stays readable."""
    global _watcher
    with _lock:
        t = _watcher
        if _stop is not None:
            _stop.set()
        _watcher = None
        _listeners.clear()
    if t is not None and t is not threading.current_thread():
        t.join(timeout=2.0)


if __name__ == "__main__":                    # read-only look: python -m jarvis.games
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    configure()
    d = _get()
    d.tick(with_gpu=True)
    time.sleep(1.0)
    d.tick(with_gpu=True)
    print(status())
    for (pid, name), res in sorted(d._cache.items()):
        if res:
            print(f"  counts: {name} (pid {pid}) -> {res[1]}: {res[2]}")
    libs = d.libraries()
    print("  libraries:", ["\\".join(r) for r in libs.roots], "games:",
          sorted(libs.game_dirs.values()))
