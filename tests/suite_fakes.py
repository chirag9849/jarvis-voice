"""Fakes shared by the Suite tests: a World that does nothing real, an invite service that signs, small part folders.

Nothing here touches the real registry, Task Scheduler, processes, sockets or network.
"""
from __future__ import annotations

import base64
import json
import sys
import tempfile
from pathlib import Path

from suite.world import HttpReply, NetworkError, Ran, World

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except ImportError:                                                   # pragma: no cover
    rsa = None


def make_key():
    """(private key object, public {"n","e"}, private key as base64 PKCS8 text)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    pkcs8 = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
    return key, {"n": format(numbers.n, "x"), "e": numbers.e}, base64.b64encode(pkcs8).decode("ascii")


def sign(key, body: dict) -> dict:
    payload = json.dumps(body, separators=(",", ":"))
    sig = key.sign(payload.encode("utf-8"), padding.PKCS1v15(), hashes.SHA256())
    return {"payload": payload, "sig": base64.b64encode(sig).decode("ascii")}


class FakeWorld(World):
    def __init__(self, platform="windows", machine="machine-one"):
        self._platform, self.machine = platform, machine
        self.env: dict = {}
        self.ran: list = []
        self.run_results: list = []       # Ran answers, used in order, then code 0
        self.run_hook = None              # fn(argv, cwd, input) -> Ran or None
        self.spawned: list = []
        self.mutexes: set = set()
        self.events: list = []
        self.event_ok = True
        self.ports: set = set()
        self.processes: set = set()
        self.tasks: dict = {}
        self.task_unknown: set = set()     # names Windows cannot answer for (task_exists gives None)
        self.task_ok = True
        self.requests: list = []
        self.http_handler = lambda method, url, body, headers: (_ for _ in ()).throw(NetworkError("offline"))
        self.clock = 1_800_000_000.0
        self.pyver = (3, 12, 4)
        self.live_code = 0
        self.live: list = []
        self.on_spawn = None
        self.ended: list = []             # venv folders end_venv_processes was asked about
        self.end_ok = True
        self.on_end = None                # fn(world, venv_dir)
        self.deleted: list = []
        self.delete_ok = True
        self.trees_deleted: list = []     # folders delete_tree was asked for (it deletes them for real: temp only)
        self.tree_ok = True
        self.shortcuts: dict = {}         # path -> dict(target, arguments, workdir, icon, description)
        self.shortcut_ok = True
        self.uninstall: dict = {}         # name -> values
        self.uninstall_ok = True
        self.later: list = []             # folders delete_folder_later was asked to delete
        self.pages_opened: list = []
        self.gpus: list = []              # graphics card names gpu_names answers with
        self.vc_ok = True                 # the Microsoft Visual C++ runtime is there
        self.vc_answer = (True, "")       # what install_vc_runtime answers; a True answer makes vc_ok True
        self.vc_installs = 0
        self.free = None                  # free disk space in MB (None: nobody can say)
        self.browser_exe = ""             # the browser World.browser finds
        self.notices: list = []           # notifications asked for: dict(icon, xml, command)
        self.notify_ok = True
        self.notices_forgotten = 0

    def notify(self, icon, xml, command):
        self.notices.append({"icon": icon, "xml": xml, "command": command})
        return self.notify_ok

    def notify_forget(self):
        self.notices_forgotten += 1

    def platform(self): return self._platform
    def browser(self): return self.browser_exe
    def machine_id(self): return self.machine
    def python_exe(self): return "C:/Python312/python.exe"
    def python_version(self): return self.pyver
    def get_user_env(self, name): return self.env.get(name)

    def set_user_env(self, name, value):
        self.env[name] = value

    def run(self, argv, cwd=None, input=None, timeout=None):
        self.ran.append({"argv": list(argv), "cwd": cwd, "input": input})
        if self.run_hook:
            got = self.run_hook(list(argv), cwd, input)
            if got is not None:
                return got
        return self.run_results.pop(0) if self.run_results else Ran(0, "")

    def vc_runtime_ok(self): return self.vc_ok

    def install_vc_runtime(self):
        self.vc_installs += 1
        if self.vc_answer[0]:
            self.vc_ok = True
        return self.vc_answer

    def run_live(self, argv, cwd=None):
        self.live.append(list(argv))
        if getattr(self, "on_live", None):
            self.on_live(self, argv, cwd)
        return self.live_code

    def spawn(self, argv, cwd=None):
        self.spawned.append({"argv": list(argv), "cwd": cwd})
        if self.on_spawn:
            self.on_spawn(self, argv)

    def mutex_exists(self, name): return name in self.mutexes

    def event_signal(self, name):
        self.events.append(name)
        if self.event_ok:
            self.mutexes.discard("Local\\SecondBrainRunning")
        return self.event_ok

    def port_open(self, port): return port in self.ports
    def process_running(self, name): return name in self.processes

    def task_register(self, name, xml):
        if self.task_ok:
            self.tasks[name] = xml
        return self.task_ok

    def task_remove(self, name): return self.tasks.pop(name, None) is not None
    def task_exists(self, name): return None if name in self.task_unknown else name in self.tasks
    def task_xml(self, name): return self.tasks.get(name, "")
    def free_mb(self, folder): return self.free

    def http(self, method, url, body=None, headers=None, timeout=30, max_bytes=4 << 20):
        self.requests.append({"method": method, "url": url, "body": body, "headers": headers})
        got = self.http_handler(method, url, body, headers or {})
        return got

    def end_venv_processes(self, venv_dir):
        self.ended.append(venv_dir)
        if self.on_end:
            self.on_end(self, venv_dir)
        return self.end_ok

    def delete_file(self, path):
        self.deleted.append(path)
        return self.delete_ok

    def delete_user_env(self, name):
        self.env.pop(name, None)
        return True

    def delete_tree(self, path):
        import shutil
        self.trees_deleted.append(str(path))
        if not self.tree_ok:
            return False
        # a test only ever passes folders under its own temporary root
        assert "suite-test-" in str(path), f"a test asked to delete {path}"
        shutil.rmtree(path, ignore_errors=True)
        return not Path(path).exists()

    def make_shortcut(self, path, target, arguments, workdir, icon, description):
        if not self.shortcut_ok:
            return False
        self.shortcuts[str(path)] = {"target": target, "arguments": arguments, "workdir": workdir, "icon": icon,
                                     "description": description}
        return True

    def uninstall_entry_set(self, name, values):
        if self.uninstall_ok:
            self.uninstall[name] = dict(values)
        return self.uninstall_ok

    def uninstall_entry_get(self, name):
        got = self.uninstall.get(name)
        return dict(got) if got is not None else None

    def uninstall_entry_remove(self, name):
        self.uninstall.pop(name, None)
        return True

    def delete_folder_later(self, folder):
        self.later.append(str(folder))
        return True

    def gpu_names(self): return list(self.gpus)

    def open_page(self, url):
        self.pages_opened.append(url)
        return True

    def now(self): return self.clock

    def sleep(self, seconds):
        self.clock += seconds


class FakeService:
    """The invite service: signs activations and checks with its private key."""

    def __init__(self, world: FakeWorld, key, url="https://invite.example.test/"):
        self.world, self.key, self.url = world, key, url
        self.state = "active"
        self.pin = "ABCD2345"   # the service gets the 8 characters, as friend.normalize_pin sends them
        self.pack = None
        world.http_handler = self.handle

    def handle(self, method, url, body, headers):
        data = json.loads(body) if body else {}
        route = url.rsplit("/", 1)[-1]
        now = self.world.now()
        stamp = _iso(now)
        if route == "activate":
            if data.get("pin") != self.pin:
                return HttpReply(403, json.dumps({"error": "That PIN is not right."}).encode())
            msg = sign(self.key, {"v": 1, "kind": "suite-activation", "invite": "inv-1", "pc": data["pc"],
                                  "at": stamp})
            return HttpReply(200, json.dumps(msg).encode())
        if route == "check":
            body_ = {"v": 1, "kind": "suite-check", "invite": data["invite"], "pc": data["pc"],
                     "nonce": data["nonce"], "state": self.state, "at": stamp}
            if self.pack:
                body_["pack"] = self.pack
            return HttpReply(200, json.dumps(sign(self.key, body_)).encode())
        return HttpReply(404, b"{}")


def _iso(epoch: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_part(root: Path, folder: str, **over) -> dict:
    """A valid suite.json in root/folder; over replaces fields. Returns the data written."""
    data = {"id": Path(folder).name, "title": Path(folder).name.title(), "about": "A test part.",
            "start": ["pythonw", "-m", "thing"], "running": {"kind": "mutex", "value": "Local\\ThingRunning"},
            "platforms": ["windows"], "requirements": "requirements.txt", "keys": [], "at_sign_in": False}
    data.update(over)
    d = Path(root) / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "suite.json").write_text(json.dumps(data), encoding="utf-8")
    if data.get("requirements"):
        (d / data["requirements"]).write_text("requests\n", encoding="utf-8")
    return data


def temp_root():
    return tempfile.TemporaryDirectory(prefix="suite-test-")


def friend_files(suite_dir: Path, public: dict, url="https://invite.example.test/") -> None:
    suite_dir.mkdir(parents=True, exist_ok=True)
    (suite_dir / "activation_public.json").write_text(json.dumps(public), encoding="utf-8")
    (suite_dir / "invite.json").write_text(json.dumps({"url": url}), encoding="utf-8")


def have_crypto() -> bool:
    return rsa is not None


__all__ = ["FakeWorld", "FakeService", "write_part", "temp_root", "friend_files", "make_key", "sign", "have_crypto",
           "sys"]
