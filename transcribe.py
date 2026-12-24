"""Speech worker: reads WAV paths on stdin, writes one JSON line per result."""
import json
import sys
import wave

import numpy as np
from faster_whisper import WhisperModel


def load(path):
    """Read 16 kHz mono 16-bit WAV directly; PyAV's newer releases break faster-whisper."""
    with wave.open(path) as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("unexpected recording format")
        data = wav.readframes(wav.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768


model, failure = None, None
try:
    model = WhisperModel(sys.argv[1], device="cpu", compute_type="int8")
except Exception as err:  # reported to the pet instead of dying silently
    failure = f"Couldn't load the speech model: {err}"

for line in sys.stdin:
    if failure:
        reply = {"error": failure}
    else:
        try:
            segments, _ = model.transcribe(load(line.strip()), beam_size=3, vad_filter=True)
            reply = {"text": " ".join(s.text.strip() for s in segments).strip()}
        except Exception as err:
            reply = {"error": f"Transcription failed: {err}"}
    print(json.dumps(reply), flush=True)
