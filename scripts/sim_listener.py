"""Feeds a synthetic "Hey Jarvis, <command>" recording through the real listener,
in real time, instead of the microphone. Nothing opens (dry run).

    .venv\\Scripts\\python scripts\\sim_listener.py "play lofi hip hop on youtube" [--voice NAME]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis import listener as L  # noqa: E402
from jarvis.app import Jarvis, _setup_logging  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.voiceid import VoiceID  # noqa: E402

PS = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($env:SIM_VOICE) { $s.SelectVoice($env:SIM_VOICE) }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($env:SIM_OUT, $fmt)
$ssml = "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>Hey Jarvis<break time='700ms'/>$($env:SIM_TEXT)</speak>"
$s.SpeakSsml($ssml)
$s.Dispose()
"""


def tts(text: str, voice: str | None) -> np.ndarray:
    out = Path(tempfile.gettempdir()) / "jarvis_sim.wav"
    env = dict(os.environ, SIM_OUT=str(out), SIM_TEXT=text, SIM_VOICE=voice or "")
    subprocess.run(["powershell", "-NoProfile", "-Command", PS], env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    with wave.open(str(out)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    return audio * 0.5


class FakeStream:
    """Stands in for sounddevice.InputStream, paced like a real mic."""

    def __init__(self, audio: np.ndarray, done: threading.Event):
        self.audio, self.pos, self.done = audio, 0, done
        self.next_t = time.monotonic()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def close(self):
        pass

    def read(self, n: int):
        self.next_t += n / L.RATE
        delay = self.next_t - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        chunk = self.audio[self.pos:self.pos + n]
        self.pos += n
        if len(chunk) < n:
            self.done.set()
            chunk = np.concatenate([chunk, np.zeros(n - len(chunk), np.float32)])
        chunk = chunk + np.random.normal(0, 0.0005, n).astype(np.float32)  # faint room noise
        return chunk.reshape(-1, 1), False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("text")
    ap.add_argument("--voice")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--no-voice-id", action="store_true",
                    help="skip the owner-voice check (a Windows voice is never the owner)")
    args = ap.parse_args()

    _setup_logging()
    import logging
    logging.getLogger("jarvis").addHandler(logging.StreamHandler(sys.stdout))

    cfg = load_config()
    speech = tts(args.text, args.voice)
    silence = np.zeros(L.RATE, np.float32)
    audio = np.concatenate([silence, speech, silence, silence, silence])
    print(f"synthetic clip: {len(audio) / L.RATE:.1f} s", flush=True)

    # Simulated commands must not land in the owner's real memory or command log
    # (2026-11-17: a simulated "Pause the video" showed up in data/memory.json).
    tmp = Path(tempfile.gettempdir())
    cfg["commands"]["log"] = str(tmp / "jarvis_sim_command_log.jsonl")
    # Nor in the owner's wake word learning data: a synthetic voice would teach the
    # personal model the wrong voice.
    import jarvis.wakelearn as wakelearn
    wakelearn.LIVE_DIR = tmp / "jarvis_sim_wake_live"
    app = Jarvis(cfg, dry_run=True)
    from jarvis.memory import Memory
    app.memory = Memory(tmp / "jarvis_sim_memory.json")
    app.tools.memory = app.memory
    finished = threading.Event()

    def run() -> None:
        if not args.no_model:
            from jarvis.cloud_brain import make_brain
            app.brain = make_brain(cfg["llm"])     # the configured brain, as in Jarvis
            app.brain.start()
        if cfg["stt"].get("whisper", {}).get("enabled", True) and not os.environ.get("SIM_NO_WHISPER"):
            from jarvis.whisper import Whisper   # the GPU speech-to-text, as Jarvis runs it
            app.whisper = Whisper(cfg["stt"]["whisper"])
            try:
                app.whisper.start()
            except Exception as e:
                print("whisper didn't start:", e)
                app.whisper = None
        if args.no_voice_id:
            cfg["voice"]["enabled"] = False
            cfg["voice"]["floor_while_playing"] = 0.0   # the playback gate too
        voice = VoiceID(cfg["voice"])
        lis = L.Listener(cfg, app.overlay, voice)
        lis._open_stream = lambda: FakeStream(audio, finished)
        if os.environ.get("SIM_PC_SILENT"):      # ignore whatever the PC is playing now
            lis.pc_sound.playing = lambda level=0.02: False
        if os.environ.get("SIM_PC_PLAYING"):     # act as if a video is playing
            lis.pc_sound.playing = lambda level=0.02: True
            # "game": sound that isn't from a media app (no pause key)
            media = os.environ["SIM_PC_PLAYING"] != "game"
            lis.pc_sound.media_playing = lambda level=0.01: media
        app.listener = lis
        t0 = time.monotonic()
        lis.start(app)
        finished.wait(60)
        while lis.state != "idle" and time.monotonic() - t0 < 60:
            time.sleep(0.1)
        time.sleep(0.5)
        for part in (lis, app.brain, getattr(app, "whisper", None)):
            if part:
                part.stop()
        app.overlay.close()

    threading.Thread(target=run, daemon=True).start()
    app.overlay.run()
    os._exit(0)


if __name__ == "__main__":
    main()
