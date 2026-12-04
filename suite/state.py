"""What this install has done, in data/install.json. The platform is written at install time (a design rule)."""
from __future__ import annotations

import datetime as dt

from .layout import Layout, read_json, write_json

FILE = "install.json"


class State:
    def __init__(self, layout: Layout):
        self.path = layout.data / FILE

    def read(self) -> dict:
        data = read_json(self.path)
        if not isinstance(data, dict):
            data = {}
        data.setdefault("parts", {})
        data.setdefault("selected", [])
        if not isinstance(data["parts"], dict):
            data["parts"] = {}
        if not isinstance(data["selected"], list):         # a damaged file must not stop the window
            data["selected"] = []
        return data

    def save(self, data: dict) -> None:
        write_json(self.path, data)

    def record_install(self, platform: str, selected, python: str, now: float) -> None:
        data = self.read()
        data["platform"] = platform
        data["selected"] = list(selected)
        data["python"] = python
        data["installed_at"] = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(timespec="seconds")
        self.save(data)

    def set_flag(self, name: str, value) -> None:
        data = self.read()
        data[name] = value
        self.save(data)

    def part(self, part_id: str) -> dict:
        entry = self.read()["parts"].get(part_id)
        return entry if isinstance(entry, dict) else {}

    def set_part(self, part_id: str, **fields) -> None:
        data = self.read()
        entry = data["parts"].get(part_id)
        if not isinstance(entry, dict):
            entry = {}
        entry.update(fields)
        data["parts"][part_id] = entry
        self.save(data)

    def platform(self, default: str) -> str:
        value = self.read().get("platform")
        return value if isinstance(value, str) and value else default
