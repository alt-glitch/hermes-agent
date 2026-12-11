"""The live-transcription rate converter: microphone PCM arrives in chunks of whatever size the audio device
delivers, so converting a stream in pieces must give what converting it whole gives (within one sample
value, the float position carried between chunks rounding differently from one kept across the whole), and
the output length must follow the rate ratio. With `int(at)` in place of `min(int(at), len(data))` (the
arithmetic of `main`'s converter) the example below fails (evidence: `_refs/tmp/tools5/speech/evidence/`).
Reached directly because the websocket comparison with `main` covers a few fixed chunkings only."""

from array import array

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.tools.media.stt.resample import Resampler

RATES = [(16000, 24000), (48000, 16000), (44100, 16000), (32000, 16000), (22050, 16000)]
samples = st.lists(st.integers(-32768, 32767), min_size=0, max_size=3000)


def _convert(source: int, target: int, pieces: list[bytes]) -> array[int]:
    convert = Resampler(source, target)
    out = array("h")
    for piece in pieces:
        out.frombytes(convert(piece))
    return out


@settings(max_examples=300, deadline=None)
# main's converter (00adf69d92) restarts the next chunk one sample late when the read position overshoots the
# chunk by more than one sample, which a ratio above 2:1 (a 44.1 kHz microphone to 16 kHz) allows.
@example(rates=(44100, 16000), values=[0, 0, 0, 0, 0, 0, 4], cuts=[1, 1, 1, 1])
@given(rates=st.sampled_from(RATES), values=samples, cuts=st.lists(st.integers(1, 1200), max_size=12))
def test_chunked_equals_whole(rates: tuple[int, int], values: list[int], cuts: list[int]) -> None:
    pcm = array("h", values).tobytes()
    pieces, at = [], 0
    for cut in cuts:
        pieces.append(pcm[at:at + cut * 2])   # whole samples only: a device never splits one
        at += cut * 2
    pieces.append(pcm[at:])
    whole, chunked = _convert(*rates, [pcm]), _convert(*rates, pieces)
    assert abs(len(whole) - len(chunked)) <= 1
    assert all(abs(a - b) <= 1 for a, b in zip(whole, chunked, strict=False))
    source, target = rates
    assert abs(len(whole) - len(values) * target / source) <= 2
