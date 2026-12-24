"""One Claude key for every app, what is needed first, a browser nobody is asked for, and Nova's own look (design note, from a friend's install). A fake World only; every key here is made up."""
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

from suite import contract, icons, manage, status
from suite.context import make_ctx
from suite.world import World, browser_exe

from tests.suite_fakes import FakeWorld, temp_root, write_part

REPO = Path(__file__).resolve().parent.parent
SUITE = REPO / "suite"
ONE, TWO = "sk-ant-made-up-ONE-000", "sk-ant-made-up-TWO-000"
HOME, OWN = "ANTHROPIC_API_KEY", "SECOND_BRAIN_API_KEY"


class SharedKeysBase(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis", title="Jarvis", keys=[
            {"env": "TG_TOKEN", "need": "optional", "why": "Phone."}, {"env": HOME, "need": "required", "why": "Thinks."}])
        write_part(self.root, "brain", title="Second Brain", keys=[
            {"env": OWN, "need": "required", "why": "Cards.", "shared": "claude"}])
        write_part(self.root, "mail", title="Mail", keys=[
            {"env": HOME, "need": "optional", "why": "Sorts."}], inputs=[
            {"env": "BRAVE_EXE", "label": "Browser", "kind": "file", "need": "optional", "why": "Reads.",
             "find": "browser"}])
        self.world = FakeWorld()

    def ctx(self):
        return make_ctx(self.root, self.world, self.root / "suite")

    def select(self, *ids):
        self.ctx().state.set_flag("selected", list(ids))

    def rows(self, *ids):
        return manage.needs(self.ctx(), list(ids))["keys"]


class SharedKeys(SharedKeysBase):
    def test_the_claude_key_is_asked_once_and_the_needed_ones_come_first(self):
        rows = self.rows("jarvis", "brain", "mail")
        self.assertEqual([r["env"] for r in rows], [HOME, "TG_TOKEN"])
        self.assertEqual((rows[0]["need"], rows[0]["name"], rows[0]["test"]), ("required", "Claude API key", "anthropic"))
        self.assertEqual(rows[0]["envs"], [HOME, OWN])
        self.assertCountEqual(rows[0]["parts"], ["Jarvis", "Mail", "Second Brain"])

    def test_the_one_key_is_saved_for_every_chosen_app_and_no_other(self):
        got = manage.save_entries(self.ctx(), {"keys": {HOME: ONE}, "parts": ["jarvis", "brain"]})
        self.assertTrue(got["ok"])
        self.assertEqual((self.world.env[HOME], self.world.env[OWN]), (ONE, ONE))
        self.world.env.clear()
        manage.save_entries(self.ctx(), {"keys": {HOME: ONE}, "parts": ["jarvis"]})
        self.assertEqual(self.world.env, {HOME: ONE})

    def test_only_second_brain_saves_under_its_own_name(self):
        self.assertEqual([r["env"] for r in self.rows("brain")], [OWN])

    def test_two_different_keys_stay_as_they_are(self):
        self.world.env.update({HOME: ONE, OWN: TWO})
        self.select("jarvis", "brain")
        rows = [r for r in self.rows("jarvis", "brain") if r["need"] == "required"]
        self.assertEqual({r["env"]: (r["name"], r["saved"]) for r in rows},
                         {HOME: ("Claude API key", True), OWN: ("Claude API key for Second Brain", True)})
        manage.save_entries(self.ctx(), {"keys": {HOME: "sk-ant-made-up-NEW-000"}})
        self.assertEqual(self.world.env[OWN], TWO)
        manage.save_entries(self.ctx(), {"keys": {OWN: "sk-ant-made-up-OWN-000"}})
        self.assertEqual(self.world.env[HOME], "sk-ant-made-up-NEW-000")
        manage.fill_shared_keys(self.ctx(), self.ctx().parts)
        self.assertEqual(self.world.env[OWN], "sk-ant-made-up-OWN-000")

    def test_changing_the_shared_key_changes_it_everywhere(self):
        self.world.env.update({HOME: ONE, OWN: ONE})
        self.select("jarvis", "brain")
        manage.save_entries(self.ctx(), {"keys": {HOME: TWO}})
        self.assertEqual((self.world.env[HOME], self.world.env[OWN]), (TWO, TWO))

    def test_an_app_added_later_gets_the_key_without_a_question(self):
        self.world.env[OWN] = ONE                       # only Second Brain was installed so far
        self.assertTrue(self.rows("jarvis")[0]["saved"])
        ctx = self.ctx()
        self.assertEqual(manage.fill_shared_keys(ctx, [p for p in ctx.parts if p.id == "jarvis"]), [HOME])
        self.assertEqual(self.world.env[HOME], ONE)
        self.assertEqual(ctx.state.read()[manage.SAVED][HOME], {"had_before": False})

    def test_an_app_that_lacks_the_key_takes_it_when_it_starts(self):
        self.world.env[HOME] = ONE
        self.select("jarvis", "brain")
        ctx = self.ctx()
        status.start_part(ctx, next(p for p in ctx.parts if p.id == "brain"), wait_s=0)
        self.assertEqual(self.world.env.get(OWN), ONE)

    def test_a_trial_fills_nothing(self):
        self.world.env[HOME] = ONE
        ctx = self.ctx()
        ctx.state.set_flag("trial", True)
        ctx = self.ctx()
        self.assertTrue(ctx.trial)
        self.assertEqual(manage.fill_shared_keys(ctx, ctx.parts), [])
        self.assertNotIn(OWN, self.world.env)

    def test_a_removal_names_keys_in_plain_words(self):
        self.world.env[HOME] = ONE
        self.select("jarvis")
        plan = manage.remove_plan(self.ctx(), "jarvis")
        self.assertIn("Claude API key", plan["names_removed"] + [k["name"] for k in plan["keys_kept"]])

    def test_the_contract_refuses_an_unknown_shared_key_or_find(self):
        key = {"env": "K_KEY", "need": "required", "why": "x"}
        item = {"env": "MY_EXE", "label": "Browser", "kind": "file", "need": "optional", "why": "x", "find": "browser"}
        good = {"id": "a", "title": "A", "about": "A.", "start": ["python", "a.py"],
                "running": {"kind": "port", "value": 8790}, "platforms": ["windows"], "requirements": "requirements.txt",
                "at_sign_in": False}
        for more in ({"keys": [{**key, "shared": "other"}]}, {"keys": [{**key, "shared": "claude", "test": "telegram"}]},
                     {"keys": [], "inputs": [{**item, "find": "city"}]}, {"keys": [], "inputs": [{**item, "kind": "text"}]}):
            with self.assertRaises(contract.ContractError):
                contract.validate({**good, **more}, self.root)
        part = contract.validate({**good, "keys": [{**key, "shared": "claude"}], "inputs": [item]}, self.root)
        self.assertEqual((part.keys[0]["test"], part.inputs[0]["find"]), ("anthropic", "browser"))


class TheBrowser(SharedKeysBase):
    def test_it_is_asked_only_when_none_is_found(self):
        self.assertEqual([i["label"] for i in manage.needs(self.ctx(), ["mail"])["inputs"]], ["Browser"])
        self.world.browser_exe = "C:\\Apps\\chrome.exe"
        self.assertEqual(manage.needs(self.ctx(), ["mail"])["inputs"], [])
        self.world.env["BRAVE_EXE"] = "D:\\b\\brave.exe"          # set by hand before: still shown, to change it
        self.assertEqual(len(manage.needs(self.ctx(), ["mail"])["inputs"]), 1)

    def test_the_program_in_a_windows_open_command(self):
        self.assertEqual(browser_exe('"C:\\P F\\Google\\chrome.exe" --single-argument %1'), "C:\\P F\\Google\\chrome.exe")
        self.assertEqual(browser_exe("C:\\P F\\msedge.exe"), "C:\\P F\\msedge.exe")
        self.assertEqual(browser_exe('"C:\\Apps\\firefox.exe" -osint -url "%1"'), "")
        self.assertEqual((browser_exe(""), World().browser()), ("", ""))


class WhatAFriendReads(unittest.TestCase):
    def test_jarvis_asks_for_one_key_only(self):
        d = json.loads((REPO / "suite.json").read_text(encoding="utf-8"))
        self.assertEqual([k["env"] for k in d["keys"] if k["need"] == "required"], [HOME])
        for word in ("projector", "Outlook"):
            self.assertNotIn(word, json.dumps(d))

    def test_no_browser_brand_in_the_window(self):
        for name in ("SuiteApp.ps1", "Install-Suite.ps1", "README.md", "manage.py", "status.py", "keys.py"):
            self.assertNotIn("Brave ", (SUITE / name).read_text(encoding="utf-8"), name)


def ico_pixels(data: bytes) -> list:
    """Every picture in an .ico as (its header, its unpacked pixels)."""
    out = []
    for i in range(int.from_bytes(data[4:6], "little")):
        entry = data[6 + 16 * i:22 + 16 * i]
        size, at = int.from_bytes(entry[8:12], "little"), int.from_bytes(entry[12:16], "little")
        png, pos, head, packed = data[at:at + size], 8, b"", b""
        while pos < len(png):
            n, kind = int.from_bytes(png[pos:pos + 4], "big"), png[pos + 4:pos + 8]
            if kind == b"IHDR":
                head = png[pos + 8:pos + 8 + n]
            elif kind == b"IDAT":
                packed += png[pos + 8:pos + 8 + n]
            pos += n + 12
        out.append((entry[:2], head, zlib.decompress(packed)))
    return out


class TheLook(unittest.TestCase):
    def setUp(self):
        self.app = (SUITE / "SuiteApp.ps1").read_text(encoding="ascii")

    def test_the_logo_file_is_the_drawn_star_in_every_size(self):
        data = (SUITE / icons.LOGO_FILE).read_bytes()
        # the pixels, not the packed bytes: another zlib (Python 3.14 on Windows has zlib-ng) packs the same picture
        # differently
        self.assertEqual(ico_pixels(data), ico_pixels(icons.logo()[0]))
        sizes = [data[6 + 16 * i] or 256 for i in range(int.from_bytes(data[4:6], "little"))]
        self.assertEqual(sorted(sizes), [16, 20, 24, 32, 40, 48, 64, 128, 256])

    def test_every_colour_the_script_uses_belongs_to_the_look(self):
        table = self.app[self.app.index("$roles = @{"):]
        table = table[:table.index("}")]
        known = set(re.findall(r'"(#[0-9A-F]{6})" =', table))
        body = self.app[self.app.index("# ---------------------------------------------------------------- small helpers"):]
        self.assertEqual(set(re.findall(r'"(#[0-9A-Fa-f]{6})"', body)) - known, set())
        dark, light = (set(re.findall(r"(\w+) = \"#", re.search(m + r"\s*= @\{(.*?)\}", self.app, re.S).group(1)))
                       for m in ("dark", "light"))
        self.assertEqual(dark, light)
        self.assertEqual(set(re.findall(r"\$\(\$look\.(\w+)\)", self.app)) - dark, set())
        self.assertEqual(set(re.findall(r'= "(\w+)"', table)) - dark, set())

    def test_text_can_be_read_on_its_ground(self):
        def light(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        for mode in ("dark", "light"):
            look = dict(re.findall(r'(\w+) = "(#\w{6})"', re.search(mode + r"\s*= @\{(.*?)\}", self.app, re.S).group(1)))
            pairs = [(t, g) for t in ("text", "soft", "dim", "good", "warn", "bad", "bluetext") for g in ("bg", "panel")]
            for text, ground in pairs + [("bad", "badwell"), ("text", "well")]:
                a, b = sorted((light(look[text]), light(look[ground])))
                self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5, f"{mode}: {text} on {ground}")

    def test_an_icons_tile_can_be_seen_on_the_dark_window(self):
        def light(c):
            c = [x / 255 for x in c]
            c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        look = dict(re.findall(r'(\w+) = "(#\w{6})"', re.search(r"dark\s*= @\{(.*?)\}", self.app, re.S).group(1)))
        rgb = {n: [int(h[i:i + 2], 16) for i in (1, 3, 5)] for n, h in look.items()}
        much = float(re.search(r"\$lifts = @\{ dark = ([\d.]+)", self.app).group(1))
        tile = [t + (u - t) * much for t, u in zip(icons.TILE, rgb["lift"])]
        ground = light(rgb["panel"]) + 0.05
        self.assertGreaterEqual((light(tile) + 0.05) / ground, 1.25)
        self.assertGreaterEqual((light(rgb["tilerim"]) + 0.05) / ground, 3)

    def test_the_star_is_the_windows_icon_and_the_controls_parse(self):
        self.assertIn("$window.Icon = ", self.app)
        self.assertIn("nova.ico", self.app)
        styles = self.app.split('$styles = @"\n', 1)[1].split('\n"@', 1)[0]
        ET.fromstring(re.sub(r"\$\(\$look\.\w+\)", "#000000", styles))

    def test_what_is_optional_is_folded_and_says_later(self):
        self.assertIn("Optional, can be set up later", self.app)
        self.assertNotIn("(Required)", self.app)


if __name__ == "__main__":
    unittest.main()
