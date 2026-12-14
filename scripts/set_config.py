"""Sets one key in config.toml and keeps everything else (comments, order, other keys) as it is.

    .venv\\Scripts\\python scripts\\set_config.py llm backup off
    .venv\\Scripts\\python scripts\\set_config.py llm backup on_demand --file config.toml

The value is written as text ("off"), true / false and plain numbers as they are. A missing key is added under its
[section] (the section is added at the end when it is missing); a missing file is made. The Friend Suite uses it to
switch the backup brain on and off (2026-12-10); it never touches a key you did not name.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
BARE_RE = re.compile(r"true|false|-?\d+(?:\.\d+)?")


def _literal(value: str) -> str:
    if BARE_RE.fullmatch(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _header(line: str):
    m = re.match(r"\s*\[([^\[\]]+)\]\s*(?:#.*)?$", line)
    return m.group(1).strip() if m else None


def edit(text: str, section: str, key: str, value: str) -> str:
    """The text with [section] key = value set. Only that line changes (or is added)."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    new = f"{key} = {_literal(value)}"
    key_re = re.compile(rf"(\s*){re.escape(key)}\s*=\s*(.*)$")
    where, last = None, None            # the section's header line, its last non-blank line
    current = None
    for i, line in enumerate(lines):
        head = _header(line)
        if head is not None:
            current = head
            if head == section and where is None:
                where = last = i
            continue
        if current != section:
            continue
        if line.strip() and not line.lstrip().startswith("#"):
            last = i
            m = key_re.match(line)
            if m:
                comment = re.search(r"\s+#.*$", m.group(2))
                tail = comment.group(0) if comment and not m.group(2).lstrip().startswith(('"', "'")) else ""
                if not tail and comment:                      # a quoted value: the comment follows its closing quote
                    q = m.group(2).lstrip()
                    end = q.find(q[0], 1)
                    rest = q[end + 1:] if end > 0 else ""
                    tail = rest if rest.strip().startswith("#") else ""
                    tail = ("  " + tail.strip()) if tail else ""
                lines[i] = m.group(1) + new + (tail or "")
                return nl.join(lines) + nl
    if where is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{section}]", new]
    else:
        lines.insert(last + 1, new)
    return nl.join(lines) + nl


def set_key(path: Path, section: str, key: str, value: str) -> bool:
    """Write the change. True when the file changed."""
    path = Path(path)
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    new = edit(old, section, key, value)
    if new == old:
        return False
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(new.encode("utf-8"))
    tmp.replace(path)
    return True


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    target = ROOT / "config.toml"
    if "--file" in argv:
        i = argv.index("--file")
        if i + 1 >= len(argv):
            print("--file needs a path")
            return 2
        target = Path(argv[i + 1])
        del argv[i:i + 2]
    if len(argv) != 3 or not all(NAME_RE.fullmatch(a) for a in argv[:2]) or "\n" in argv[2] or len(argv[2]) > 200:
        print("usage: set_config.py SECTION KEY VALUE [--file config.toml]")
        return 2
    section, key, value = argv
    changed = set_key(target, section, key, value)
    print(f"{target.name}: [{section}] {key} = {value}" + ("" if changed else " (already)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
