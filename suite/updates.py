"""Updates.

Friend mode: the invite service sends the newest pack, signed (kind "suite-pack"). It is checked against the public
key and a checksum, unpacked in a temporary folder and installed over this copy by the pack's own installer. No PIN
is asked again, and a cancelled invite is refused. Nothing from the network is run before it is verified.

Open mode: each part names its public repository in suite.json ("source": {"github": "owner/repo"}). The newest
release is downloaded over HTTPS from GitHub and copied over the part's folder. Data, models, settings and virtual
environments are never touched. (Nova itself is updated by downloading the installer again.)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import re
import shutil
import tempfile
import zipfile
import zlib
from pathlib import Path

from . import signing
from .contract import DEVICE_NAMES, MAX_FILE, ContractError, _candidates, github_repo, validate
from .friend import INSPECTED, Access
from .layout import LABEL_RE, PACK_ROOT, VERSION_FILE, VERSION_RE, Layout, plain, read_json
from .world import NetworkError, World

SHA_RE = re.compile(r"[0-9a-f]{64}")
MAX_REPLY = 80 * 1024 * 1024            # the pack as base64 (the invite service keeps it far smaller)
MAX_UNPACKED = 400 * 1024 * 1024
MAX_FILES = 40000
MAX_NOTES = 900
TIMEOUT_S = 120
KIND_PACK = "suite-pack"
# never copied over a part by an open-mode update: the person's own data and settings
KEEP_TOP = {"data", "models", "runtime", "vault", ".venv", "venv", "node_modules", "config.toml", "config.json",
            "playlists.local.json", ".git", "suite"}


# What an open-mode install without a part that names its repository does to update (the window shows it too)
BY_HAND = ("To update, download the newest SuitePack zip from the Releases page where you got Nova, unzip it and "
           "run Install-Nova.cmd again. Your keys, settings and data are kept.")


class UpdateError(Exception):
    """The message is plain words for the person."""


def valid_version(text) -> bool:
    return isinstance(text, str) and VERSION_RE.fullmatch(text) is not None


def shown(version, label) -> str:
    return label if isinstance(label, str) and LABEL_RE.fullmatch(label) else version


def installed_pack(layout: Layout) -> dict:
    info = read_json(layout.root / VERSION_FILE)
    return info if isinstance(info, dict) else {}


def is_newer(latest, installed) -> bool:
    return valid_version(latest) and (not valid_version(installed) or latest > installed)


# ---------------------------------------------------------------- safe unzip

def _bad_name(name: str, is_dir: bool) -> bool:
    parts = (name[:-1] if is_dir else name).split("/")
    return (name.startswith("/") or "\\" in name or ":" in name or ".." in parts
            or any(p in ("", ".") or p != p.rstrip(". ") for p in parts)
            # on Windows NUL, con.txt or COM1 open a device, not a file
            or any(p.split(".")[0].rstrip(" ").lower() in DEVICE_NAMES | {"conin$", "conout$"} for p in parts))


def unzip(packed: bytes, dest: Path, root: str | None = None) -> Path:
    """Write the zip into dest, one file at a time (never extractall), only if every name is safe and the sizes are
    sane. With root, every name must start with that folder. Returns dest."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(packed))
    except zipfile.BadZipFile:
        raise UpdateError("The download is not a valid zip file, so nothing was installed.") from None
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if not infos or len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise UpdateError("The download has an odd shape (too many or too large files), so nothing was installed.")
    base = Path(dest).resolve()
    for info in zf.infolist():
        name = info.filename
        if _bad_name(name, info.is_dir()) or (root and name.split("/")[0] != root):
            raise UpdateError("The download has a file name that is not allowed, so nothing was installed.")
        target = (base / name).resolve()
        if base not in target.parents and target != base:
            raise UpdateError("The download has a file name that is not allowed, so nothing was installed.")
    for info in zf.infolist():
        if info.is_dir():
            continue
        target = (base / info.filename).resolve()
        # a damaged member, a file where a folder should be, a name Windows will not take or a full disk end here as
        # words, never as a traceback the window cannot show (hunt 2026-12-02)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
            raise UpdateError("The download is damaged, so the update was not installed. Try again.") from None
        except OSError as err:
            raise UpdateError(f"A file of the update could not be written ({err.strerror or 'refused'}: "
                              f"{info.filename}), so the update was not installed. Check the disk has room and "
                              "try again.") from None
    return Path(dest)


# ---------------------------------------------------------------- friend mode

def fetch(access: Access, token: dict, platform: str, timeout: float = TIMEOUT_S):
    """Ask for the newest pack. The service answers {manifest: {payload, sig}, pack: base64} to an activated PC."""
    body = json.dumps({"invite": token["invite"], "pc": token["pc"], "platform": platform}).encode("utf-8")
    try:
        reply = access.world.http("POST", signing.route(access.policy, "update"), body,
                                  {"Content-Type": "application/json", "User-Agent": "Suite-Update/1"},
                                  timeout=timeout, max_bytes=MAX_REPLY)
    except NetworkError as err:
        raise UpdateError(INSPECTED if err.cert_failed else
                          "Could not reach the update service. Check your internet connection and try again.") from None
    if reply.status != 200:
        try:
            words = plain(json.loads(reply.body).get("error"))
        except (ValueError, AttributeError):
            words = ""
        raise UpdateError(words or "The update service is not ready. Try again later.")
    if len(reply.body) > MAX_REPLY:
        raise UpdateError("The update service sent something too big, so nothing was installed.")
    try:
        return json.loads(reply.body)
    except ValueError:
        raise UpdateError("The update service sent an answer that does not make sense, so nothing was "
                          "installed.") from None


def verify_reply(policy: dict, reply, platform: str) -> tuple[dict, bytes]:
    """(the signed description, the pack's bytes), or UpdateError. Checks that the service signed it, that it is a
    Suite pack for this platform, and that these very bytes are the ones it signed."""
    refused = ("The update did not check out (it is not signed by the person who invited you), so nothing was "
               "installed.")
    manifest = reply.get("manifest") if isinstance(reply, dict) else None
    body = signing.signed_body(policy, manifest)
    if (body is None or body.get("v") != 1 or body.get("kind") != KIND_PACK or not valid_version(body.get("version"))
            or not isinstance(body.get("sha256"), str) or not SHA_RE.fullmatch(body["sha256"])
            or not isinstance(body.get("notes"), str) or len(body["notes"]) > MAX_NOTES):
        raise UpdateError(refused)
    if body.get("platform") != platform:      # required: sign_pack.py always writes it (check 2026-12-04)
        raise UpdateError("The update is for a different kind of PC, so nothing was installed.")
    try:
        packed = base64.b64decode(reply.get("pack"), validate=True)
    except (TypeError, ValueError):
        raise UpdateError(refused) from None
    if not hmac.compare_digest(hashlib.sha256(packed).hexdigest(), body["sha256"]):
        raise UpdateError("The download was damaged or changed on the way (its checksum is wrong), so nothing was "
                          "installed. Try again.")
    return body, packed


def unpack_pack(packed: bytes, dest: Path, version: str) -> Path:
    """Unzip into dest and check the pack has what an installer needs. Returns the SuitePack folder."""
    unzip(packed, dest, root=PACK_ROOT)
    pack = Path(dest) / PACK_ROOT
    for need in ("suite/Install-Suite.ps1", "suite/__main__.py", "suite/activation_public.json", "suite/invite.json"):
        if not (pack / need).is_file():
            raise UpdateError(f"The update is missing {need}, so nothing was installed.")
    info = read_json(pack / VERSION_FILE)
    if not isinstance(info, dict) or info.get("version") != version:
        raise UpdateError("The update's own version does not match what was signed, so nothing was installed.")
    return pack


def run_installer(world: World, pack: Path, target: Path) -> int:
    """The pack's own installer, over this copy. No questions: keys and choices are left as they are."""
    ps1 = pack / "suite" / "Install-Suite.ps1"
    argv = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), "-Target", str(target),
            "-Update", "-PythonExe", world.python_exe()]
    return world.run(argv, cwd=str(pack)).code


def offered(access: Access) -> dict:
    """The newest pack the last signed check named, with a valid version, or {}."""
    pack = access.offered_pack()
    return pack if valid_version(pack.get("version")) else {}


def friend_status(layout: Layout, access: Access, ask: bool = True) -> dict:
    """What the window shows. state: "off" in open mode. newer: the version to update to, or "". asked: the service
    answered just now."""
    info = installed_pack(layout)
    have = info.get("version") if valid_version(info.get("version")) else ""
    out = {"mode": "friend", "state": access.status(), "version": shown(have, info.get("label")) if have else "",
           "newer": "", "asked": False}
    if access.policy is None:
        return {**out, "mode": "open", "state": "off"}
    if ask:
        out["asked"] = access.run_check(5)
        out["state"] = access.status()
    pack = offered(access)
    if is_newer(pack.get("version"), have):
        out["newer"] = shown(pack["version"], pack.get("label"))
    return out


def run_friend_update(layout: Layout, world: World, access: Access, *, again: bool = False, say=print,
                      fetcher=fetch, installer=run_installer) -> int:
    """0 when Nova is now (or already was) on the newest version, 1 when nothing changed or it did not finish."""
    if access.policy is None:
        say("This copy of Nova does not use the invite service, so there is nothing to update from here.")
        return 1
    access.refresh_if_lapsed()
    state = access.status()
    if state != "ok":
        say(access.message_for(state))
        return 1
    try:
        token = access.token()
        if token is None:
            raise UpdateError("Nova is not activated on this PC, so it cannot update.")
        info = installed_pack(layout)
        have = info.get("version") if valid_version(info.get("version")) else ""
        mine = shown(have, info.get("label"))
        say("Asking for the newest Nova" + (f" (you have version {mine})" if have else "") + "...")
        platform = world.platform()
        body, packed = verify_reply(access.policy, fetcher(access, token, platform), platform)
        version = body["version"]
        if not again and have and not is_newer(version, have):
            say(f"You already have the newest Nova (version {mine}). Nothing to do.")
            return 0
        name = shown(version, body.get("label"))
        say(f"Checked: version {name} is signed by the person who invited you and arrived intact.")
        layout.data.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="suite-update-", ignore_cleanup_errors=True) as temp:
            pack = unpack_pack(packed, Path(temp), version)
            say("Installing it over your current copy. Your settings, keys and data are kept.")
            code = installer(world, pack, layout.root)
    except UpdateError as err:
        say(str(err))
        return 1
    if code != 0:
        say("The installer did not finish, so Nova may be half updated. Open Nova and press Update again. "
            "If it keeps failing, tell the person who invited you.")
        return 1
    say(f"Nova is now on version {name}.")
    for line in (ln.strip() for ln in body["notes"].split("\n")):
        if line:
            say("  " + line)
    return 0


# ---------------------------------------------------------------- open mode (GitHub releases)

def _tag_key(tag: str):
    """(version, final, rest) of a tag: "v0.1.4" -> ((0, 1, 4), 1, ()); "v0.1.4-rc1" -> ((0, 1, 4), 0, (1,)).
    Trailing zeros do not count ("v2.0" is "v2"), and a suffix (a pre-release) comes before the plain version
    (hunt 2026-12-03: "v0.1.4-rc1" counted as newer than "v0.1.4")."""
    m = re.match(r"\D*?(\d+(?:\.\d+)*)(.*)$", tag or "", re.S)
    if not m:
        return None
    nums = [int(n) for n in m.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    rest = m.group(2).strip()
    return tuple(nums), 0 if rest else 1, tuple(int(n) for n in re.findall(r"\d+", rest))


def newer_tag(latest: str, have: str) -> bool:
    """Whether latest is a later release than have. Unknown have: yes. Tags that are not numbers: just different."""
    if not latest:
        return False
    if not have:
        return True
    a, b = _tag_key(latest), _tag_key(have)
    if a is not None and b is not None:
        return a > b
    return latest != have


def github_latest(world: World, repo: str) -> dict:
    """{"tag", "zip_url", "name"} of the newest release of owner/repo (or its https://github.com/owner/repo
    address), or UpdateError."""
    try:
        repo = github_repo(repo)
    except ContractError:
        raise UpdateError(f"{plain(repo, 120)} is not a GitHub repository, so it cannot be updated from.") from None
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    try:
        reply = world.http("GET", url, None, {"Accept": "application/vnd.github+json", "User-Agent": "Suite-Update/1"},
                           timeout=20, max_bytes=2 << 20)
    except NetworkError as err:
        raise UpdateError(INSPECTED if err.cert_failed else
                          "Could not reach GitHub. Check your internet connection and try again.") from None
    if reply.status == 404:
        raise UpdateError(f"{repo} has no published release yet.")
    if reply.status != 200:
        raise UpdateError(f"GitHub answered {reply.status} for {repo}. Try again later.")
    try:
        data = json.loads(reply.body)
        tag = data["tag_name"]
    except (ValueError, KeyError, TypeError):
        raise UpdateError(f"GitHub's answer for {repo} did not make sense.") from None
    zip_url = ""
    for asset in data.get("assets") or []:
        name = asset.get("name", "") if isinstance(asset, dict) else ""
        if name.lower().endswith(".zip") and isinstance(asset.get("browser_download_url"), str):
            zip_url = asset["browser_download_url"]
            break
    zip_url = zip_url or data.get("zipball_url") or ""
    if not isinstance(tag, str) or not isinstance(zip_url, str) or not zip_url.startswith("https://"):
        raise UpdateError(f"GitHub's answer for {repo} did not make sense.")
    return {"tag": plain(tag, 60), "zip_url": zip_url, "name": plain(data.get("name") or tag, 80)}


def open_status(layout: Layout, world: World, parts: list, state_part, ask: bool = True) -> list:
    """One row per part that names a repository: id, title, have, latest, newer, error."""
    rows = []
    for p in parts:
        if not p.source:
            continue
        have = state_part(p.id).get("release") or p.version
        row = {"id": p.id, "title": p.title, "have": have, "latest": "", "newer": False, "error": ""}
        if ask:
            try:
                latest = github_latest(world, p.source["github"])
                row["latest"] = latest["tag"]
                row["newer"] = newer_tag(latest["tag"], have)
            except UpdateError as err:
                row["error"] = str(err)
        rows.append(row)
    return rows


def _copy_over(src: Path, dest: Path) -> int:
    """Copy src's files over dest, skipping the person's own things at the top level. Returns files copied."""
    count = 0
    for item in sorted(src.iterdir()):
        if item.name.lower() in KEEP_TOP:              # Windows names are not case-sensitive: Data is data
            continue
        target = dest / item.name
        if item.is_dir():
            for f in sorted(item.rglob("*")):
                if f.is_file():
                    out = dest / f.relative_to(src)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, out)
                    count += 1
        else:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            count += 1
    return count


def part_in_release(top: Path, part_id: str) -> Path | None:
    """The folder of one part inside an unpacked release: the top itself, or (a repository with several parts, like
    the agents', whose folders are named "Equity Intelligence skill" and so on) the folder one or two levels down
    whose suite.json has this id. Found the same way Nova finds parts in an install. None when it is not there."""
    for folder in [top, *_candidates(top)]:
        data = read_json(folder / "suite.json", MAX_FILE)
        if isinstance(data, dict) and data.get("id") == part_id:
            return folder
    return None


def update_part_open(world: World, part, say=print, again: bool = False, have: str = "") -> str | None:
    """Download and copy the newest release over one part. Returns the new tag, or None when it is already newest.
    Raises UpdateError."""
    if not part.source:
        raise UpdateError(f"{part.title} does not name a public repository, so it cannot be updated from here.")
    latest = github_latest(world, part.source["github"])
    if not again and not newer_tag(latest["tag"], have):
        say(f"{part.title}: you already have the newest release ({have}).")
        return None
    say(f"{part.title}: downloading {latest['tag']}...")
    try:
        reply = world.http("GET", latest["zip_url"], None, {"User-Agent": "Suite-Update/1"}, timeout=TIMEOUT_S,
                           max_bytes=300 * 1024 * 1024)
    except NetworkError:
        raise UpdateError("The download was interrupted. Check your internet connection and try again.") from None
    if reply.status != 200:
        raise UpdateError(f"{part.title}: the download failed ({reply.status}).")
    with tempfile.TemporaryDirectory(prefix="suite-part-", ignore_cleanup_errors=True) as temp:
        unzip(reply.body, Path(temp))
        top = Path(temp)
        entries = [e for e in top.iterdir()]
        if len(entries) == 1 and entries[0].is_dir():       # GitHub's zipball has one folder around everything
            top = entries[0]
        found = part_in_release(top, part.id)
        if found is None:
            raise UpdateError(f"{part.title}: the release does not hold this part (no suite.json with id "
                              f"{part.id!r}), so nothing was changed.")
        try:
            validate(read_json(found / "suite.json", MAX_FILE), part.folder)
        except ContractError as err:
            raise UpdateError(f"{part.title}: the release's suite.json is not usable ({err}), so nothing was "
                              "changed.") from None
        try:
            made = _copy_over(found, part.folder)
        except OSError as err:
            # a file the running part holds open (Windows), a full disk, a file where the release has a folder
            where = plain(str(getattr(err, "filename", "") or ""), 120)
            raise UpdateError(f"{part.title}: the update stopped part way ({err.strerror or err}"
                              + (f": {where}" if where else "") + f"). Stop {part.title} in the Nova window and "
                              "press Update again.") from None
    say(f"{part.title}: updated to {latest['tag']} ({made} files). Your data and settings were kept.")
    return latest["tag"]
