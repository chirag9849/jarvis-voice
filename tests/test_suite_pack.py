"""The pack builder and signer (private, in suite-pack/), with tiny fake folders. Skipped where suite-pack/ is absent
(the public copy). Also: the Windows scripts in suite/ must be plain ASCII."""
import importlib.util
import json
import re
import unittest
import zipfile
from pathlib import Path

from suite import signing, updates

from tests.suite_fakes import have_crypto, make_key, temp_root, write_part

ROOT = Path(__file__).resolve().parent.parent
PACK_DIR = ROOT / "suite-pack"
# Built from pieces, so this file itself never holds the header a secrets scan looks for (the pack check, gitleaks).
PEM_HEADER = "-----BEGIN " + "PRIVATE KEY-----"


def load(name):
    spec = importlib.util.spec_from_file_location("suite_pack_" + name, PACK_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScriptsAreAscii(unittest.TestCase):
    def test_windows_scripts_are_ascii(self):
        for name in ("Install-Nova.cmd", "Install-Nova-Trial.cmd", "Install-Suite.cmd", "Install-Suite-Trial.cmd", "Install-Suite.ps1", "SuiteApp.ps1",
                     "ShellLink.ps1", "InstallLog.ps1", "RunStep.ps1"):
            data = (ROOT / "suite" / name).read_bytes()
            self.assertTrue(all(b < 128 for b in data), name)

    def test_the_start_files_are_named_nova_and_the_old_names_only_forward(self):
        for new, old in (("Install-Nova.cmd", "Install-Suite.cmd"), ("Install-Nova-Trial.cmd", "Install-Suite-Trial.cmd")):
            text = (ROOT / "suite" / new).read_text(encoding="ascii")
            self.assertIn("Install-Suite.ps1", text)                 # the one installer script keeps its internal name
            forward = (ROOT / "suite" / old).read_text(encoding="ascii")
            self.assertIn(f'call "%~dp0{new}" %*', forward)
            self.assertLessEqual(len(forward.splitlines()), 5)
            self.assertNotIn("powershell", forward)
            raw = (ROOT / "suite" / old).read_bytes()
            self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))     # Windows line ends

    def test_the_window_and_installer_say_nova_to_a_person(self):
        app = (ROOT / "suite" / "SuiteApp.ps1").read_text(encoding="ascii")
        self.assertIn('Title="Nova"', app)
        self.assertIn('Text="Nova" FontSize', app)
        self.assertNotIn('Title="Suite"', app)

    def test_the_download_page_names_the_nova_file(self):
        page = ROOT / "suite-pack" / "invite" / "site.js"             # private: not in the public copy
        if not page.exists():
            self.skipTest("site.js is private")
        text = page.read_text(encoding="utf-8")
        self.assertIn("<b>Open Nova-Setup</b>", text)
        self.assertNotIn("Nova.zip", text)
        self.assertNotIn("Install-Suite.cmd", text)
        self.assertNotIn("<b>Open Suite</b>", text)

    def test_no_em_dashes_in_suite_text(self):
        for f in (ROOT / "suite").rglob("*"):
            if f.is_file() and f.suffix in (".py", ".md", ".ps1", ".cmd"):
                self.assertNotIn("—", f.read_text(encoding="utf-8"), f.name)


def fake_jarvis(base: Path, with_suite=True) -> Path:
    j = base / "jarvis-public"
    write_part(j.parent, j.name, id="jarvis", title="Jarvis")
    (j / "jarvis").mkdir(exist_ok=True)
    (j / "jarvis" / "app.py").write_text("x = 1\n", encoding="utf-8")
    if with_suite:
        suite = j / "suite"
        suite.mkdir()
        for name in ("__init__.py", "__main__.py", "cli.py", "Install-Nova.cmd", "Install-Nova-Trial.cmd",
                     "Install-Suite.cmd", "Install-Suite-Trial.cmd",
                     "Install-Suite.ps1", "SuiteApp.ps1", "ShellLink.ps1", "InstallLog.ps1", "RunStep.ps1", "nova.ico"):
            (suite / name).write_text("# " + name + "\n", encoding="ascii")
    return j


@unittest.skipUnless(PACK_DIR.is_dir() and have_crypto(), "suite-pack/ or cryptography is not here")
class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.base = Path(self.tmp.name)
        self.bp = load("build_pack")
        self.jarvis = fake_jarvis(self.base)
        self.sb = self.base / "sb"
        write_part(self.base, "sb", id="second-brain", title="Second Brain")
        self.agents = self.base / "agents-public"
        write_part(self.agents, "guardian")
        self.key, self.public, self.key_b64 = make_key()
        self.public_file = self.base / "activation_public.json"
        self.public_file.write_text(json.dumps(self.public), encoding="utf-8")
        self.out = self.base / "out"
        self.out.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **over):
        args = dict(jarvis=self.jarvis, second_brain=self.sb, agents=self.agents, platform="windows",
                    public_key=self.public_file, invite_url="https://invite.example.test/", log=lambda *_: None)
        args.update(over)
        return self.bp.build(self.out, **args)

    def test_friend_pack_layout(self):
        target = self.build()
        self.assertEqual(target.name, "SuitePack-windows.zip")
        with zipfile.ZipFile(target) as zf:
            names = set(zf.namelist())
            starts = sorted(n for n in names if n.startswith("SuitePack/suite/") and n.endswith(".cmd"))
            self.assertEqual(starts, ["SuitePack/suite/Install-Nova.cmd"])        # one thing to double-click
            info = json.loads(zf.read("SuitePack/pack_version.json"))
        for need in ("SuitePack/suite/Install-Suite.ps1", "SuitePack/suite/activation_public.json",
                     "SuitePack/suite/invite.json", "SuitePack/jarvis/suite.json", "SuitePack/jarvis/jarvis/app.py",
                     "SuitePack/second-brain/suite.json", "SuitePack/agents/guardian/suite.json"):
            self.assertIn(need, names)
        self.assertFalse([n for n in names if n.startswith("SuitePack/jarvis/suite/")])   # shipped once, on top
        self.assertEqual(info["platform"], "windows")
        self.assertEqual(info["label"], "1.0")
        self.assertRegex(info["version"], r"^\d{8}\.\d{6}$")

    def test_open_pack_has_no_pin_files(self):
        target = self.build(public_key=None, invite_url=None, open_mode=True)
        with zipfile.ZipFile(target) as zf:
            names = zf.namelist()
        self.assertFalse([n for n in names if n.endswith(("activation_public.json", "invite.json"))])

    NAMED = re.compile(r"[\w.%/\\\\-]+\.(?:cmd|bat|vbs|ps1|py|md|ico|json|zip)\b")
    # named in a README but made later: by the app when it runs, or by the person
    MADE_LATER = {"playlists.local.json"}
    # the open pack's part for people who build apps: their own app's files
    EXAMPLES = {"suite.json", "agent.py", "tools/fetch_models.py", "scripts/setup_models.py", "data/install.json", "SuitePack-windows.zip"}

    def real_readmes(self, **over):
        """The pack as it is built from this repository's own suite/ and README: {path in the pack: text}, and its files."""
        private = {line.strip().strip("/") for line in (ROOT / ".publicignore").read_text(encoding="utf-8").splitlines()}
        for top in ("", "suite", "jarvis", "scripts", "tools", "docs"):
            for f in (ROOT / top).iterdir():
                rel = f.relative_to(ROOT).as_posix()
                if f.is_file() and rel not in private and f.name != "suite.json" and not self.bp.FORBIDDEN.search(rel):
                    put = self.jarvis / rel
                    put.parent.mkdir(exist_ok=True)
                    put.write_bytes(f.read_bytes() if f.name == "README.md" else b"x\n")
        with zipfile.ZipFile(self.build(**over)) as zf:
            names = {n.removeprefix("SuitePack/") for n in zf.namelist()}
            return {n: zf.read("SuitePack/" + n).decode("utf-8") for n in names if re.fullmatch(r"[^/]+/README\.md", n)}, names

    def missing(self, readmes, names, fine):
        """Files a README names that the pack does not hold: looked for beside the README, from the pack's top, and a
        bare name anywhere in the README's own folder."""
        out = []
        for path, text in readmes.items():
            here = path.rsplit("/", 1)[0] + "/"
            for m in self.NAMED.finditer(text):
                said = m.group(0).replace("\\", "/")
                bare = "/" not in said and any(n.startswith(here) and n.endswith("/" + said) for n in names)
                if said not in names and here + said not in names and not bare and said not in fine:
                    out.append(f"{path}: {said}")
        return out

    def test_every_file_a_friends_readme_names_is_in_the_pack(self):
        readmes, names = self.real_readmes()
        self.assertEqual(sorted(readmes), ["jarvis/README.md", "suite/README.md"])
        self.assertEqual(self.missing(readmes, names, self.MADE_LATER), [])
        said = readmes["suite/README.md"]
        self.assertIn("Install-Nova.cmd", said)
        self.assertIn("## If a friend sent you a PIN", said)
        for words in ("Trial", "this repository", "not published", "Releases", "<!--"):
            self.assertNotIn(words, said)
        self.assertNotIn("discover -s tests", readmes["jarvis/README.md"])          # a pack carries no tests

    def test_an_open_packs_readme_keeps_the_trial_and_the_app_makers_part(self):
        readmes, names = self.real_readmes(public_key=None, invite_url=None, open_mode=True)
        self.assertEqual(self.missing(readmes, names, self.MADE_LATER | self.EXAMPLES), [])
        said = readmes["suite/README.md"]
        self.assertIn("Install-Nova-Trial.cmd", said)
        self.assertIn("## For people who build apps", said)
        self.assertNotIn("Make a pack from this repository", said)

    def test_no_readme_in_a_pack_says_how_to_run_tests_it_does_not_hold(self):
        text = ('# App\n\nIt runs here, and so do the others: see "Running the tests"\nbelow.\n\n## Running the tests\n\n```\n'
                '# on Windows\npython -m unittest discover -s tests\n```\n\nMore of it.\n\n## Files\n\nKept.\n')
        want = "# App\n\nIt runs here, and so do the others.\n\n## Files\n\nKept.\n"
        for friend in (True, False):
            self.assertEqual(self.bp.pack_readme(text, friend, "second-brain/README.md"), want)
        plain = "# App\n\n```\n# a comment\n```\n\n## Tests\n\nIt was tested on Windows.\n"
        self.assertEqual(self.bp.pack_readme(plain, True), plain)

    def test_a_readme_mark_that_is_wrong_stops_the_build(self):
        for text in ("<!-- repository only -->\nx\n", "x\n<!-- end -->\n", "<!-- open packs -->\nx\n<!-- end -->\n",
                     "<!-- open pack only -->\n<!-- repository only -->\nx\n<!-- end -->\n"):
            with self.assertRaises(self.bp.BuildError):
                self.bp.pack_readme(text, True)
        self.assertEqual(self.bp.pack_readme("a\n<!-- a plain note -->\nb\n", True), "a\n<!-- a plain note -->\nb\n")

    def test_no_pin_files_only_when_open_mode_is_asked_for(self):
        # Forgetting --public-key and --invite-url once made an open pack with no PIN and no kill switch, which
        # sign_pack.py then signed for the invite service.
        with self.assertRaises(self.bp.BuildError) as cm:
            self.build(public_key=None, invite_url=None)
        self.assertIn("--open", str(cm.exception))
        self.assertFalse((self.out / "SuitePack").exists())
        with self.assertRaises(self.bp.BuildError):
            self.build(open_mode=True)                    # --open together with PIN files
        self.assertEqual(self.bp.main(["--jarvis", str(self.jarvis), "--out", str(self.out)]), 1)

    def test_half_friend_settings_are_refused(self):
        with self.assertRaises(self.bp.BuildError):
            self.build(invite_url=None)

    def test_the_built_pack_passes_the_clients_own_checks(self):
        target = self.build()
        dest = self.base / "unpacked"
        dest.mkdir()
        info = json.loads(zipfile.ZipFile(target).read("SuitePack/pack_version.json"))
        updates.unpack_pack(target.read_bytes(), dest, info["version"])

    def test_stray_key_or_non_ascii_script_stops_the_build(self):
        (self.jarvis / ".env").write_text("A=1", encoding="utf-8")
        with self.assertRaises(self.bp.BuildError):
            self.build()
        (self.jarvis / ".env").unlink()
        (self.jarvis / "notes.txt").write_text(PEM_HEADER + "\nx\n", encoding="utf-8")
        with self.assertRaises(self.bp.BuildError):
            self.build()
        (self.jarvis / "notes.txt").unlink()
        (self.jarvis / "suite" / "SuiteApp.ps1").write_text("# café\n", encoding="utf-8")
        with self.assertRaises(self.bp.BuildError):
            self.build()
        self.assertFalse((self.out / "SuitePack").exists())

    def test_tests_folders_stay_out_of_the_pack(self):
        # The real public copies keep test files that hold a made-up private-key header on purpose (jarvis's own
        # tests here, second-brain's privacy tests). They are left out, so the build goes on and the zip is smaller.
        for base in (self.jarvis, self.sb):
            (base / "tests").mkdir(exist_ok=True)
            (base / "tests" / "test_secrets.py").write_text(f"KEY = {PEM_HEADER!r}\n", encoding="utf-8")
        target = self.build()
        with zipfile.ZipFile(target) as zf:
            names = zf.namelist()
        self.assertFalse([n for n in names if "/tests/" in n])
        self.assertIn("SuitePack/jarvis/jarvis/app.py", names)

    def test_this_repositorys_own_code_passes_the_pack_checks(self):
        # A pack is built from this repository's public copy. Its code folders and top files must pass the same
        # checks (no private-key header, ASCII-only Windows scripts), or the first real build stops. A test once held
        # the whole header, and every real build failed while the tests with small fake folders passed.
        tops = [t for t in ("jarvis", "suite", "scripts", "tools", "docs", "assets") if (ROOT / t).is_dir()]
        self.assertEqual(self.bp.check_tree(ROOT, tops), [])
        for f in sorted(ROOT.iterdir()):
            if f.is_file() and f.suffix.lower() in (".md", ".json", ".toml", ".txt", ".ps1", ".cmd"):
                self.assertNotRegex(f.read_text(encoding="utf-8", errors="ignore"), self.bp.PRIVATE_MARKER, f.name)

    def test_part_with_a_broken_suite_json_stops_the_build(self):
        (self.agents / "guardian" / "suite.json").write_text("{", encoding="utf-8")
        with self.assertRaises(self.bp.BuildError):
            self.build()

    def test_label_counts_up_from_published(self):
        (self.out / "published.json").write_text(json.dumps({"label": "1.9"}), encoding="utf-8")
        target = self.build()
        info = json.loads(zipfile.ZipFile(target).read("SuitePack/pack_version.json"))
        self.assertEqual(info["label"], "1.10")

    def test_main_returns_one_on_failure(self):
        code = self.bp.main(["--jarvis", str(self.base / "missing"), "--out", str(self.out), "--open"])
        self.assertEqual(code, 1)


@unittest.skipUnless(PACK_DIR.is_dir() and have_crypto(), "suite-pack/ or cryptography is not here")
class SignTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.base = Path(self.tmp.name)
        self.bp, self.sp = load("build_pack"), load("sign_pack")
        self.key, self.public, self.key_b64 = make_key()
        self.public_file = self.base / "activation_public.json"
        self.public_file.write_text(json.dumps(self.public), encoding="utf-8")
        self.key_file = self.base / "signing_key.pkcs8.b64"       # outside the repo, like the real one
        self.key_file.write_text(self.key_b64, encoding="ascii")
        jarvis = fake_jarvis(self.base)
        self.out = self.base / "out"
        self.out.mkdir()
        self.zip = self.bp.build(self.out, jarvis=jarvis, public_key=self.public_file,
                                 invite_url="https://invite.example.test/", log=lambda *_: None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_signature_checks_with_the_clients_verify(self):
        result = self.sp.sign_pack(self.zip, self.key_file, self.public_file, "Fixes\nMore fixes")
        policy = signing.check_policy({**self.public, "url": "https://invite.example.test/"})
        self.assertTrue(signing.verify(policy, result["payload"], result["sig"]))
        body = json.loads(result["payload"])
        self.assertEqual(body["kind"], "suite-pack")
        self.assertEqual(body["platform"], "windows")
        self.assertEqual(body["notes"], "Fixes\nMore fixes")
        reply = {"manifest": {"payload": result["payload"], "sig": result["sig"]}}
        import base64
        reply["pack"] = base64.b64encode(self.zip.read_bytes()).decode()
        checked, _ = updates.verify_reply(policy, reply, "windows")
        self.assertEqual(checked["version"], result["version"])

    def test_a_pack_built_with_another_public_key_stops_here(self):
        # The signature was checked against --public only, so a pack that carried another key was signed, and every
        # friend PC would then refuse its activations and updates.
        _, other_public, other_b64 = make_key()
        other_pub = self.base / "other_public.json"
        other_pub.write_text(json.dumps(other_public), encoding="utf-8")
        other_key = self.base / "other_key.b64"
        other_key.write_text(other_b64, encoding="ascii")
        with self.assertRaises(self.sp.SignError) as cm:
            self.sp.sign_pack(self.zip, other_key, other_pub, "")
        self.assertIn("inside the pack", str(cm.exception))

    def test_an_open_pack_is_never_signed_for_the_invite_service(self):
        open_out = self.base / "open"
        open_out.mkdir()
        open_zip = self.bp.build(open_out, jarvis=fake_jarvis(self.base / "o"), open_mode=True, log=lambda *_: None)
        with self.assertRaises(self.sp.SignError) as cm:
            self.sp.sign_pack(open_zip, self.key_file, self.public_file, "")
        self.assertIn("no PIN files", str(cm.exception))

    def test_wrong_key_for_the_pack_stops_here(self):
        other, _, other_b64 = make_key()
        wrong = self.base / "wrong.b64"
        wrong.write_text(other_b64, encoding="ascii")
        with self.assertRaises(self.sp.SignError):
            self.sp.sign_pack(self.zip, wrong, self.public_file, "")

    def test_key_inside_the_repo_is_refused(self):
        inside = ROOT / "tests" / "_never_a_key.b64"
        with self.assertRaises(self.sp.SignError) as cm:
            self.sp.sign_pack(self.zip, inside, self.public_file, "")
        self.assertIn("inside the repository", str(cm.exception))

    def test_notes_rules(self):
        for bad in ("a" * 1000, "has an em dash — here"):
            with self.assertRaises(self.sp.SignError):
                self.sp.sign_pack(self.zip, self.key_file, self.public_file, bad)

    def test_not_a_suite_pack(self):
        junk = self.base / "junk.zip"
        with zipfile.ZipFile(junk, "w") as zf:
            zf.writestr("x.txt", "x")
        with self.assertRaises(self.sp.SignError):
            self.sp.sign_pack(junk, self.key_file, self.public_file, "")

    def test_main_prints_one_json_line(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.sp.main(["--zip", str(self.zip), "--key", str(self.key_file), "--public",
                                 str(self.public_file)])
        self.assertEqual(code, 0)
        self.assertEqual(len(out.getvalue().strip().splitlines()), 1)
        self.assertNotIn(self.key_b64[:40], out.getvalue())


if __name__ == "__main__":
    unittest.main()
