from pathlib import Path
import wave

base = Path(__file__).resolve().parent / 'flow'
for name, delay in [('out', 1), ('mic', 13)]:
    with wave.open(str(base / (name + '.wav')), 'r') as source:
        rate = source.getframerate()
        assert (rate,source.getnchannels(),source.getsampwidth()) == (16000,1,2),source.getparams()
        raw=source.readframes(source.getnframes())
    track=bytes(delay * rate * 2) + raw
    track=track.ljust(rate * 28 * 2, b'\0')
    assert len(track) == rate * 28 * 2
    with wave.open(str(base / ('000000.' + name + '.wav')), 'wb') as result:
        result.setparams((1, 2, rate, 0, 'NONE', ''))
        result.writeframes(track)
