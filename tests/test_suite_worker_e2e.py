"""The friend client (suite/) against the REAL invite Worker (suite-pack/invite/worker.js), end to end, on 127.0.0.1.

Skipped when node (22+, for node:sqlite) or suite-pack/ is absent (the public copy). The Worker runs in
suite-pack/invite/test_server.mjs on a free port with a database in memory and a signing key made fresh in a temp folder
OUTSIDE the repo. The client's World is a fake whose only real part is `http`, limited to 127.0.0.1.

What it walks through: an invite is made through the admin route; redeem for windows hands out the pack and for mac
refuses (no Mac pack); the client activates (and tells the service its platform); the hourly check is valid and then,
after the invite is cancelled, switches the parts off; a pack signed by sign_pack.py is fetched and installed by
`suite update`; a wrong kind, a wrong platform and a changed pack are refused.
"""
import base64
import hashlib
import importlib.util
import json
import shutil
import subprocess
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from suite import cli, updates
from suite.context import make_ctx
from suite.world import HttpReply, NetworkError

from tests.suite_fakes import FakeWorld, friend_files, have_crypto, temp_root, write_part

ROOT = Path(__file__).resolve().parent.parent
INVITE = ROOT / "suite-pack" / "invite"
NODE = shutil.which("node")


def node_ok() -> bool:
    if not NODE or not (INVITE / "test_server.mjs").is_file() or not (ROOT / "suite-pack" / "sign_pack.py").is_file():
        return False
    try:
        out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=20).stdout
        return int(out.strip().lstrip("v").split(".")[0]) >= 22
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def load_sign_pack():
    spec = importlib.util.spec_from_file_location("suite_pack_sign_pack", ROOT / "suite-pack" / "sign_pack.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LocalWorld(FakeWorld):
    """A fake World whose http really goes to 127.0.0.1 (and nowhere else)."""

    def __init__(self, platform="windows", machine="machine-one", address="10.9.9.9"):
        super().__init__(platform, machine)
        self.clock = time.time()
        self.address = address                       # the test server reads it as this PC's address (PIN try limits)

    def http(self, method, url, body=None, headers=None, timeout=30, max_bytes=4 << 20):
        assert url.startswith("http://127.0.0.1:"), url
        self.requests.append({"method": method, "url": url, "body": body, "headers": headers})
        request = urllib.request.Request(url, data=body, method=method, headers={**(headers or {}), "x-test-address": self.address})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as got:
                return HttpReply(got.status, got.read(max_bytes + 1))
        except urllib.error.HTTPError as err:
            return HttpReply(err.code, err.read())
        except OSError as err:
            raise NetworkError(str(err)) from None


def pack_zip(platform: str, version: str, base: Path) -> Path:
    """A small pack with what unpack_pack asks for."""
    path = base / f"SuitePack-{platform}-{version}.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("SuitePack/pack_version.json", json.dumps({"version": version, "platform": platform,
                                                               "mode": "friend"}))
        zf.writestr("SuitePack/suite/Install-Suite.ps1", "# installer\n")
        zf.writestr("SuitePack/suite/__main__.py", "")
        # the same public key the Worker signs with: sign_pack.py refuses a pack that carries another one
        zf.writestr("SuitePack/suite/activation_public.json", (base / "keys" / "signing_key.pub.json").read_text())
        zf.writestr("SuitePack/suite/invite.json", "{}")
    return path


@unittest.skipUnless(node_ok() and have_crypto(), "node 22+, suite-pack/ or the cryptography package is not here")
class WorkerEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = temp_root()                       # a temp folder, outside the repo: the private key lives here
        cls.base = Path(cls.tmp.name)
        keys = cls.base / "keys"
        done = subprocess.run([NODE, str(INVITE / "make_signing_key.mjs"), "--out", str(keys)],
                              capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise RuntimeError(done.stderr)
        cls.key_file = keys / "signing_key.pkcs8.b64"
        cls.public = json.loads((keys / "signing_key.pub.json").read_text(encoding="utf-8"))
        cls.server = subprocess.Popen([NODE, str(INVITE / "test_server.mjs"), "--key-file", str(cls.key_file)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        info = json.loads(cls.server.stdout.readline())
        cls.port, cls.admin_key, cls.manage_key = info["port"], info["admin_key"], info["manage_key"]
        cls.url = f"http://127.0.0.1:{cls.port}/"
        cls.sign = load_sign_pack()

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        try:
            cls.server.wait(10)
        except subprocess.TimeoutExpired:
            cls.server.kill()
        cls.server.stdout.close()
        cls.server.stderr.close()
        cls.tmp.cleanup()

    # ---- helpers
    def setUp(self):
        type(self).counter = getattr(type(self), "counter", 0) + 1      # each test is its own address
        self.address = f"10.1.0.{self.counter}"

    def call(self, method, path, body=None, key=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        head = {"x-test-address": self.address, **(headers or {})}
        if key:
            head["Authorization"] = "Bearer " + key
        request = urllib.request.Request(self.url.rstrip("/") + path, data=data, method=method, headers=head)
        try:
            with urllib.request.urlopen(request, timeout=30) as got:
                return got.status, got.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    def admin(self, method, path, body=None, **kw):
        status, data = self.call(method, path, body, key=kw.pop("key", self.manage_key), **kw)
        return status, (json.loads(data) if data[:1] == b"{" else data)

    def publish(self, platform, version, notes="Fixes.", wrong_kind=False):
        """Build a pack, sign it with sign_pack.py (the real tool) and store it on the Worker. Returns (zip, signed)."""
        zpath = pack_zip(platform, version, self.base)
        notes_file = self.base / "notes.txt"
        notes_file.write_text(notes, encoding="utf-8")
        public_file = self.base / "keys" / "signing_key.pub.json"
        signed = self.sign.sign_pack(zpath, self.key_file, public_file, notes)
        payload = signed["payload"]
        if wrong_kind:
            payload = payload.replace('"suite-pack"', '"pack"')
            signed = {**signed, "payload": payload, "sig": self.sign.sign_text(self.key_file.read_text("ascii"), payload)}
        b64 = base64.b64encode(zpath.read_bytes())
        status, data = self.call("PUT", f"/admin/pack?platform={platform}", key=self.admin_key, raw=b64, headers={
            "x-pack-sha256": signed["sha256"],
            "x-pack-manifest": base64.b64encode(signed["payload"].encode()).decode(),
            "x-pack-manifest-sig": signed["sig"]})
        return zpath, signed, status, data

    def new_invite(self, name="Friend"):
        _, profile = self.admin("POST", "/admin/profiles", {"name": name + str(time.time_ns())})
        status, invite = self.admin("POST", "/admin/invites", {"profile_id": profile["id"]})
        self.assertEqual(status, 200, invite)
        return invite

    def friend(self, platform="windows", machine="machine-one", with_part=False):
        root = self.base / f"pc-{platform}-{machine}-{time.time_ns()}"
        friend_files(root / "suite", self.public, self.url)
        if with_part:
            write_part(root, "jarvis", running={"kind": "mutex", "value": "Local\\SecondBrainRunning"},
                       stop={"kind": "event", "value": "Local\\JarvisStop"})
        world = LocalWorld(platform, machine, self.address)
        ctx = make_ctx(root, world, root / "suite")
        return root, world, ctx

    # ---- the walk
    def test_the_whole_story(self):
        # 1. the owner publishes a Windows pack (signed) and makes an invite
        _, first, status, data = self.publish("windows", "20261201.100000")
        self.assertEqual(status, 200, data)
        invite = self.new_invite()
        pin = invite["pin"]

        # 2. redeem: Windows gets the pack with its checksum, Mac has no pack and is refused with the specified code
        device = hashlib.sha256(b"device").hexdigest()
        status, body = self.call("POST", "/redeem", {"pin": pin, "device": device, "platform": "windows"})
        self.assertEqual(status, 200)
        self.assertEqual(hashlib.sha256(base64.b64decode(body)).hexdigest(), first["sha256"])
        self.call("DELETE", "/admin/pack?platform=mac", key=self.admin_key)      # the tests share one Worker
        status, body = self.call("POST", "/redeem", {"pin": pin, "device": device, "platform": "mac"})
        self.assertEqual((status, json.loads(body)), (503, {"error": "no_pack"}))

        # 3. the client activates (Windows) with the same PIN
        root, world, ctx = self.friend(with_part=True)
        self.assertEqual(ctx.access.status(), "not_activated")
        ctx.access.activate(pin)
        self.assertEqual(ctx.access.status(), "ok")
        self.assertEqual(json.loads(world.requests[0]["body"])["platform"], "windows")

        # 4. the hourly check is valid, and names the pack that is on offer
        self.assertTrue(ctx.access.run_check())
        self.assertEqual(ctx.access.offered_pack().get("version"), "20261201.100000")
        self.assertEqual(cli.main(["check", "--quiet"], world=world, root=str(root), suite_dir=root / "suite"), 0)

        # 5. a newer signed pack: the client fetches, verifies and installs it (the installer is the fake World's)
        zpath, second, status, data = self.publish("windows", "20261201.110000", "Faster start.")
        self.assertEqual(status, 200, data)
        said = []
        installs = []
        code = updates.run_friend_update(ctx.layout, world, ctx.access, say=said.append,
                                         installer=lambda w, pack, target: installs.append(pack) or 0)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(installs), 1)
        self.assertTrue(any("20261201.110000" in s for s in said))
        self.assertTrue(any("Faster start." in s for s in said))

        # 6. what the client refuses: a wrong platform, a wrong kind, a changed pack
        reply = self.fetch_reply(ctx)
        _, mac_signed = self.mac_description(second, zpath)
        with self.assertRaises(updates.UpdateError) as cm:
            updates.verify_reply(ctx.access.policy, {**reply, "manifest": mac_signed}, "windows")
        self.assertIn("different kind of PC", str(cm.exception))
        kind_text = second["payload"].replace('"suite-pack"', '"suite-learning"')
        wrong_kind = {"payload": kind_text, "sig": self.sign.sign_text(self.key_file.read_text("ascii"), kind_text)}
        with self.assertRaises(updates.UpdateError) as cm:
            updates.verify_reply(ctx.access.policy, {**reply, "manifest": wrong_kind}, "windows")
        self.assertIn("not signed", str(cm.exception))
        with self.assertRaises(updates.UpdateError) as cm:
            updates.verify_reply(ctx.access.policy, {**reply, "pack": base64.b64encode(b"changed").decode()}, "windows")
        self.assertIn("checksum", str(cm.exception))
        # ... and the Worker itself refuses to store a description of the wrong kind
        _, _, status, _ = self.publish("windows", "20261201.120000", wrong_kind=True)
        self.assertEqual(status, 400)

        # 7. the invite is cancelled: the next check blocks, and every running part is switched off
        world.mutexes.add("Local\\SecondBrainRunning")
        ctx.state.record_install("windows", ["jarvis"], "3.12", world.now())
        status, _ = self.admin("POST", "/admin/invites/cancel", {"invite_id": invite["invite_id"]})
        self.assertEqual(status, 200)
        ctx2 = make_ctx(root, world, root / "suite")
        self.assertEqual(cli.main(["check", "--quiet"], world=world, root=str(root), suite_dir=root / "suite"), 0)      # the answer came and counted: "cancelled" is an answer
        self.assertEqual(ctx2.access.status(), "cancelled")
        self.assertIn("Local\\JarvisStop", world.events)
        self.assertEqual(updates.run_friend_update(ctx2.layout, world, ctx2.access, say=lambda *_: None,
                                                   installer=lambda *a: 0), 1)

    def fetch_reply(self, ctx):
        return updates.fetch(ctx.access, ctx.access.token(), "windows")

    def mac_description(self, signed, zpath):
        """The same description, signed for Mac with the real key (what a mix-up at the owner's end would look like)."""
        body = json.loads(signed["payload"])
        body["platform"] = "mac"
        text = json.dumps(body, separators=(",", ":"))
        return text, {"payload": text, "sig": self.sign.sign_text(self.key_file.read_text("ascii"), text)}

    def test_a_mac_pc_is_recorded_as_mac_and_gets_the_mac_pack(self):
        _, _, status, _ = self.publish("windows", "20261201.100000")
        self.assertEqual(status, 200)
        _, _, status, _ = self.publish("mac", "20261201.130000", "Mac only.")
        self.assertEqual(status, 200)
        invite = self.new_invite("Mac friend")
        _, world, ctx = self.friend(platform="mac", machine="mac-one")
        ctx.access.activate(invite["pin"])
        self.assertEqual(json.loads(world.requests[0]["body"])["platform"], "mac")
        self.assertTrue(ctx.access.run_check())
        self.assertEqual(ctx.access.offered_pack().get("version"), "20261201.130000")
        body, _ = updates.verify_reply(ctx.access.policy, self.fetch_for(ctx, "mac"), "mac")
        self.assertEqual(body["platform"], "mac")

    def fetch_for(self, ctx, platform):
        return updates.fetch(ctx.access, ctx.access.token(), platform)

    def test_a_wrong_pin_and_a_second_pc_are_refused(self):
        invite = self.new_invite()
        _, _, ctx = self.friend(machine="pc-a")
        from suite.friend import ActivationError
        with self.assertRaises(ActivationError):
            ctx.access.activate("WXYZ-6789")
        ctx.access.activate(invite["pin"])
        _, _, other = self.friend(machine="pc-b")
        with self.assertRaises(ActivationError):
            other.access.activate(invite["pin"])


if __name__ == "__main__":
    unittest.main()
