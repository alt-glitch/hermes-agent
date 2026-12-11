"""A streaming rate converter for 16-bit mono PCM, fed in chunks of any size.

Linear interpolation in general; an exact integer ratio down (48 kHz to 16 kHz) averages each group of
samples instead. Samples a chunk cannot finish yet are carried into the next one, so a stream converted
in pieces equals the stream converted whole.
"""

from array import array


class Resampler:
    def __init__(self, source: int, target: int) -> None:
        self.source, self.target = source, target
        self._held = array("h")       # input samples the next output still needs
        self._offset = 0.0            # where the next output sample falls, in input samples from `_held[0]`

    def __call__(self, pcm: bytes) -> bytes:
        if self.source == self.target or not pcm:
            return pcm
        fresh = array("h")
        fresh.frombytes(pcm[: len(pcm) & ~1])
        data = self._held + fresh
        if self.source % self.target == 0:
            return self._average(data, self.source // self.target)
        return self._interpolate(data, self.source / self.target)

    def _average(self, data: array[int], group: int) -> bytes:
        whole = len(data) - len(data) % group
        out = array("h", (sum(data[at:at + group]) // group for at in range(0, whole, group)))
        self._held = data[whole:]
        return out.tobytes()

    def _interpolate(self, data: array[int], step: float) -> bytes:
        out = array("h")
        at = self._offset
        while at < len(data) - 1:
            left = int(at)
            out.append(int(data[left] + (data[left + 1] - data[left]) * (at - left)))
            at += step
        # Down by more than 2:1 the next position can fall past the last sample held: it is then counted
        # from the next chunk's first sample, which is `len(data)`, not `int(at)`.
        consumed = min(int(at), len(data))
        self._held, self._offset = data[consumed:], at - consumed
        return out.tobytes()
