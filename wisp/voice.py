"""Records the microphone and turns speech into text on this computer.

start() begins recording; stop() ends it and returns a function that does the slow
transcription, to be called from another thread.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
RATE = 16000


def make_voice(config):
    return PipeWireVoice(config) if sys.platform == "linux" else LocalVoice(config)


class PipeWireVoice:
    """Linux: pw-record, plus a worker in the .venv that install.sh creates."""

    def __init__(self, config):
        self.model = config["whisper_model"]
        self.recorder = self.worker = self.path = None
        self.ready = False
        self.lock = threading.Lock()

    @property
    def recording(self):
        return self.recorder is not None

    def start(self):
        if not (HERE / ".venv/bin/python").exists():
            raise RuntimeError("voice isn't installed. Run install.sh first.")
        fd, self.path = tempfile.mkstemp(suffix=".wav", prefix="wisp-")
        os.close(fd)
        try:
            self.recorder = subprocess.Popen(
                ["pw-record", "--format", "s16", "--rate", str(RATE), "--channels", "1",
                 self.path], stderr=subprocess.DEVNULL)
        except OSError:
            os.unlink(self.path)
            raise
        # Load the model while the user is still speaking.
        threading.Thread(target=self.ensure_worker, daemon=True).start()

    def ensure_worker(self):
        with self.lock:
            if self.worker is None or self.worker.poll() is not None:
                self.worker = subprocess.Popen(
                    [HERE / ".venv/bin/python", HERE / "transcribe.py", self.model],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def stop(self):
        recorder, self.recorder = self.recorder, None
        path = self.path
        recorder.send_signal(signal.SIGINT)

        def finish():
            try:
                recorder.wait(timeout=5)
                self.ensure_worker()
                self.worker.stdin.write(path + "\n")
                self.worker.stdin.flush()
                line = self.worker.stdout.readline()
            finally:
                Path(path).unlink(missing_ok=True)
            if not line:
                raise RuntimeError("the speech recogniser stopped unexpectedly")
            reply = json.loads(line)
            if reply.get("error"):
                raise RuntimeError(reply["error"])
            self.ready = True
            return reply["text"]
        return finish

    def discard(self):
        recorder, self.recorder = self.recorder, None
        recorder.send_signal(signal.SIGINT)
        recorder.wait()
        Path(self.path).unlink(missing_ok=True)

    def close(self):
        if self.recorder:
            self.discard()
        if self.worker:
            self.worker.terminate()


class LocalVoice:
    """Windows: records and transcribes inside this process."""

    def __init__(self, config):
        self.name = config["whisper_model"]
        self.stream = self.model = None
        self.lock = threading.Lock()

    @property
    def recording(self):
        return self.stream is not None

    @property
    def ready(self):
        return self.model is not None

    def start(self):
        import sounddevice
        self.chunks = []
        stream = sounddevice.InputStream(
            samplerate=RATE, channels=1, dtype="float32",
            callback=lambda data, *_: self.chunks.append(data[:, 0].copy()))
        stream.start()
        self.stream = stream
        threading.Thread(target=self.preload, daemon=True).start()

    def preload(self):
        try:
            self.load()
        except Exception:
            pass  # reported when transcription tries again

    def load(self):
        from faster_whisper import WhisperModel
        with self.lock:
            if self.model is None:
                self.model = WhisperModel(self.name, device="cpu", compute_type="int8")
        return self.model

    def stop(self):
        stream, self.stream = self.stream, None
        stream.stop()
        stream.close()
        chunks = self.chunks

        def finish():
            import numpy
            if not chunks:
                return ""
            segments, _ = self.load().transcribe(
                numpy.concatenate(chunks), beam_size=3, vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
        return finish

    def discard(self):
        stream, self.stream = self.stream, None
        stream.abort()
        stream.close()

    def close(self):
        if self.stream:
            self.discard()
