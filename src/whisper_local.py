"""One local Whisper worker per ASR session. No network or file paths on stdin."""
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
from model_paths import native_path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "models" / "sherpa-onnx-whisper-turbo"
FILES = ("turbo-encoder.int8.onnx", "turbo-decoder.int8.onnx", "turbo-tokens.txt")
MODEL = "Whisper Turbo INT8"
RATE = 16000


def load():
    import sherpa_onnx
    encoder, decoder, tokens = [native_path(FOLDER / f) for f in FILES]
    return sherpa_onnx.OfflineRecognizer.from_whisper(
        encoder=encoder, decoder=decoder, tokens=tokens, language="", task="transcribe",
        num_threads=min(4, max(1, (os.cpu_count() or 2)//2)), provider="cpu")


def recognize(model, pcm):
    import numpy as np
    data = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    stream = model.create_stream()
    stream.accept_waveform(RATE, np.pad(data, (RATE//8, RATE//5)))
    model.decode_stream(stream)
    return " ".join(stream.result.text.split())


def child():
    model = load()
    src = sys.stdin.buffer
    while True:
        prefix = src.read(4)
        if not prefix:
            break
        size, = struct.unpack("<I", prefix)
        if not 0 < size <= RATE * 2 * 28 or size % 2:
            raise ValueError("Invalid speech buffer")
        pcm = src.read(size)
        if len(pcm) != size:
            break
        text = recognize(model, pcm)
        # One unambiguous UTF-8/ASCII line, even for multiline decoder outputs.
        print(json.dumps(text, ensure_ascii=True), flush=True)


class Reviewer:
    """A bounded in-memory queue overlaps a second pass with live transcription.

    Only post-gate speech already used by SenseVoice enters the pipe. A timeout,
    native crash or missing model leaves the first transcript intact.
    """
    def __init__(self):
        self.pending = queue.Queue(maxsize=32)
        self.results = {}
        self.failed = not all((FOLDER / f).is_file() for f in FILES)
        self.stopped = threading.Event()
        self.thread = self.proc = None
        self.submitted = 0

    def submit(self, key, samples):
        if self.failed or self.stopped.is_set() or not 0 < len(samples) <= RATE*28:
            return
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="Whisper local")
            self.thread.start()
        pcm = (samples * 32768).clip(-32768, 32767).astype("<i2").tobytes()
        if self._put((key, pcm)):
            self.submitted += 1

    def _put(self, item):
        while not self.stopped.is_set():
            try:
                self.pending.put(item, timeout=0.25)
                return True
            except queue.Full:
                continue
        return False

    def _run(self):
        try:
            self.proc = proc = subprocess.Popen(
                [sys.executable, "-I", "-X", "utf8", "-u", str(Path(__file__).resolve()), "--worker"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            while not self.stopped.is_set():
                job = self.pending.get()
                if job is None:
                    break
                key, pcm = job
                timeout = threading.Timer(60 if not self.results else 35, self._kill)
                timeout.daemon = True
                timeout.start()
                try:
                    proc.stdin.write(struct.pack("<I", len(pcm)))
                    proc.stdin.write(pcm)
                    proc.stdin.flush()
                    result = json.loads(proc.stdout.readline(65536))
                    if not isinstance(result, str):
                        raise ValueError("Invalid decoder response")
                    self.results[key] = result
                finally:
                    timeout.cancel()
        except Exception:
            self.failed = True
        finally:
            self.stopped.set()
            if self.proc is not None:
                try:
                    self.proc.stdin.close()
                    self.proc.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    self._kill()
                    self.proc.wait(timeout=3)
                finally:
                    self.proc.stdout.close()

    def _kill(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass

    def close(self):
        self.stopped.set()
        self._kill()
        try:
            self.pending.put_nowait(None)
        except queue.Full:
            pass
        if self.thread:
            self.thread.join(timeout=4)

    def finish(self, on_progress):
        if self.thread:
            self._put(None)
            while self.thread.is_alive():
                on_progress(len(self.results), self.submitted)
                self.thread.join(timeout=0.7)
        return self.results


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    child()
