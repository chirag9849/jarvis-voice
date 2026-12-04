"""Synthetic speech from the built-in Windows voices, for tests and calibration."""
from __future__ import annotations

import os
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

_PS = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($env:SIM_VOICE) { $s.SelectVoice($env:SIM_VOICE) }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$s.SetOutputToWaveFile($env:SIM_OUT, $fmt)
$s.SpeakSsml("<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>$($env:SIM_SSML)</speak>")
$s.Dispose()
"""

VOICES = ("Microsoft David Desktop", "Microsoft Zira Desktop")


def tts(ssml: str, voice: str | None = None) -> np.ndarray:
    """16 kHz mono float32. ssml may contain <break time='700ms'/>."""
    out = Path(tempfile.gettempdir()) / f"jarvis_tts_{os.getpid()}.wav"
    env = dict(os.environ, SIM_OUT=str(out), SIM_SSML=ssml, SIM_VOICE=voice or "")
    subprocess.run(["powershell", "-NoProfile", "-Command", _PS], env=env, check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    with wave.open(str(out)) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    out.unlink(missing_ok=True)
    return audio


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        ch = w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    return a.reshape(-1, ch)[:, 0] if ch > 1 else a


def write_wav(path: Path, audio: np.ndarray, rate: int = 16000) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
