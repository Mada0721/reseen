"""
Reseen — Vectors in little room
One byte for each dimension instead of four, and one bit for a first look: among very many
vectors, only those whose signs agree the most are compared in full.
"""
import numpy as np

EXACT = 50_000     # up to here every vector is compared in full
WIDER = 8          # beyond, how many more than asked are compared in full
AT_LEAST = 16_000
SHARE = 20         # and never less than one in so many
BLOCK = 512        # rows made larger at once: they stay in the cache of the processor


def _small(rows) -> tuple[np.ndarray, np.ndarray]:
    """The step of each row, and one signed byte for each dimension."""
    steps = np.abs(rows).max(axis=1) / 127
    return steps, np.rint(rows / np.where(steps == 0, 1, steps)[:, None]).astype(np.int8)


def pack(vector) -> bytes:
    """The direction of a vector: one float, its step, then its signed bytes."""
    vector = np.asarray(vector, dtype=np.float32)
    steps, codes = _small((vector / (np.linalg.norm(vector) or 1))[None])
    return steps.astype(np.float32).tobytes() + codes.tobytes()


def size_of(dimensions: int) -> int:
    return 4 + dimensions


class CompactVectors:
    """Rows of packed vectors. The caller knows what each row stands for."""

    def __init__(self, dimensions: int, room: int = 0):
        self.dimensions = dimensions
        self._codes = np.zeros((room, dimensions), np.int8)
        self._steps = np.zeros(room, np.float32)
        self._signs = np.zeros((room, -(-dimensions // 64)), np.uint64)

    @property
    def room(self) -> int:
        return len(self._steps)

    def reserve(self, room: int, kept: int):
        old = self._codes, self._steps, self._signs
        self.__init__(self.dimensions, room)
        for new, before in zip((self._codes, self._steps, self._signs), old):
            new[:kept] = before[:kept]

    def _bits(self, codes) -> np.ndarray:
        bits = np.zeros((len(codes), self._signs.shape[1] * 8), np.uint8)
        packed = np.packbits(codes > 0, axis=1)
        bits[:, :packed.shape[1]] = packed
        return bits.view(np.uint64)

    def write_rows(self, begin: int, rows: np.ndarray):
        """Vectors as they are, whatever their length."""
        end = begin + len(rows)
        self._steps[begin:end], self._codes[begin:end] = _small(rows)
        self._signs[begin:end] = self._bits(self._codes[begin:end])

    def write(self, begin: int, blobs):
        rows = np.frombuffer(b"".join(blobs), np.uint8).reshape(len(blobs), -1)
        end = begin + len(blobs)
        self._steps[begin:end] = rows[:, :4].copy().view(np.float32)[:, 0]
        self._codes[begin:end] = rows[:, 4:].view(np.int8)
        self._signs[begin:end] = self._bits(self._codes[begin:end])

    def move(self, source: int, target: int):
        for column in (self._codes, self._steps, self._signs):
            column[target] = column[source]
            column[source] = 0

    def _scores(self, rows, query) -> np.ndarray:
        """`rows`: a slice, or the numbers of the rows."""
        codes, steps = self._codes, self._steps[rows]
        out, larger = np.empty(len(steps), np.float32), np.empty((BLOCK, self.dimensions), np.float32)
        for begin in range(0, len(steps), BLOCK):
            end = min(begin + BLOCK, len(steps))
            larger[:end - begin] = codes[rows.start + begin:rows.start + end] if isinstance(rows, slice) else codes[rows[begin:end]]
            out[begin:end] = larger[:end - begin] @ query
        return out * steps

    def _agreeing(self, chosen, query, wanted: int) -> np.ndarray:
        mine = self._bits(query[None])[0]
        apart = np.empty(len(chosen), np.uint16)
        for begin in range(0, len(chosen), 32768):
            part = chosen[begin:begin + 32768]
            block = self._signs[part[0]:part[-1] + 1] if part[-1] - part[0] == len(part) - 1 else self._signs[part]
            apart[begin:begin + len(part)] = np.bitwise_count(block ^ mine).sum(axis=1, dtype=np.uint16)
        return chosen[np.sort(np.argpartition(apart, wanted)[:wanted])]

    def nearest(self, chosen: np.ndarray, query, least=None, most=None) -> tuple[np.ndarray, np.ndarray]:
        """Among these rows, in increasing order: those at least `least` alike and their likeness, only
        about the `most` first ones when given. In no particular order."""
        query = np.ascontiguousarray(query, dtype=np.float32)
        if most is not None and len(chosen) > max(EXACT, wanted := max(AT_LEAST, WIDER * most, len(chosen) // SHARE)):
            chosen = self._agreeing(chosen, query, wanted)
        whole = len(chosen) and chosen[-1] - chosen[0] == len(chosen) - 1
        scores = self._scores(slice(int(chosen[0]), int(chosen[-1]) + 1) if whole else chosen, query)
        if least is not None:
            kept = scores >= least
            chosen, scores = chosen[kept], scores[kept]
        if most is not None and len(chosen) > most:
            top = np.argpartition(-scores, most)[:most]
            chosen, scores = chosen[top], scores[top]
        return chosen, scores
