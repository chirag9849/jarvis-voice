"""No test may reach the owner's real Spotify (rule: never his real windows or media). On
2026-12-25 tests/test_pick_song.py found the open Spotify window and most likely pressed play
in it. A test that wants a window patches this itself."""


def install() -> None:
    try:
        from jarvis import spotify
    except ModuleNotFoundError as e:
        if e.name != "psutil":
            raise
        return  # MarkItDown's Python (office_python) has no psutil: jarvis.spotify cannot be imported there at all
    spotify._spotify_window = lambda *a, **k: None
