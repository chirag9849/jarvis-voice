"""Read only: has every Brave tab its own small x that control mode can press (control_pc.close_quiet), and is an empty
tab called "New Tab"? Presses nothing, prints no title and no address, only counts."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from jarvis import browser
    tabs = browser.brave_tabs()
    print(f"tabs read: {len(tabs)}; empty ones: {sum(bool(browser._EMPTY.match(t['title'].strip())) for t in tabs)}; "
          f"browser.empty_tab finds one: {browser.empty_tab() is not None}")
    kinds: dict[str, int] = {}
    for t in tabs:
        try:
            children = t["tab"].GetChildren()
            x = next((c for c in children if c.ControlTypeName == "ButtonControl" and re.match(r"close\b", c.Name or "", re.I)), None)
            say = "no x; children: " + (", ".join(c.ControlTypeName for c in children) or "none") if x is None else \
                "x that can be pressed" if x.GetInvokePattern() else "x that can't be pressed"
        except Exception as e:
            say = f"couldn't be read ({type(e).__name__})"
        say = ("showing: " if t["showing"] else "behind: ") + say
        kinds[say] = kinds.get(say, 0) + 1
    for say, n in sorted(kinds.items()):
        print(f"{n} x {say}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
