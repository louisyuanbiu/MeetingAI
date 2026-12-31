"""Create an offline room session from a test clip or synthesized utterances."""
from pathlib import Path
import sys
import wave

TESTS = Path(__file__).resolve().parent
DEMO = TESTS / "room-demo" / "2026-12-28_11-00-00"


def read_clip(path):
    with wave.open(str(path), "rb") as source:
        assert (source.getnchannels(), source.getsampwidth()) == (1, 2)
        data = source.readframes(source.getnframes())
        rate = source.getframerate()
    if rate != 16000:
        import numpy as np
        samples = np.frombuffer(data, dtype="<i2")
        data = np.interp(np.arange(0, len(samples), rate / 16000), np.arange(len(samples)), samples).astype("<i2").tobytes()
    return data


def create(folder, clips):
    gap = bytes(24000)
    raw = gap.join(read_clip(path) for path in clips)
    duration = len(raw) // 32000
    chunk = 30 * 32000
    audio = folder / "audio"
    # Never overwrite a previous recording or its processing preferences.
    audio.mkdir(parents=True)
    for i, offset in enumerate(range(0, len(raw), chunk)):
        pcm = raw[offset:offset + chunk]
        with wave.open(str(audio / f"{i:06d}.mic.wav"), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            out.writeframes(pcm)
        (audio / f"{i:06d}.ready").touch()
    description = "三人合成语音演示" if len(clips) > 1 else "四人语音测试样例"
    for key, value in {"audio-mode": "room", "mic-mode": "room", "video-mode": "off",
                       "summary-mode": "local", "session": "现场讨论 · " + description,
                       "duration": f"00:{duration//60:02d}:{duration%60:02d}"}.items():
        (folder / (key + ".txt")).write_text(value, encoding="utf-8")
    (folder / "STOP").touch()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        create(Path(sys.argv[1]), [Path(name) for name in sys.argv[2:]])
    else:
        create(DEMO, [TESTS / "0-four-speakers-zh.wav"])
