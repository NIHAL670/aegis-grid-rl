"""Isolated, counter-based random streams (integer only, platform independent).

Every draw is a pure function h64(seed, stream, entity, time, k): no hidden
generator state exists, so agent actions cannot consume or steer randomness
and each stream is isolated from every other stream by construction.
"""

MASK64 = 0xFFFFFFFFFFFFFFFF
GOLDEN = 0x9E3779B97F4A7C15
_IV = 0x243F6A8885A308D3

# stream identifiers (public)
S_TOPOLOGY = 1     # public topology & nameplate data
S_HIDDEN = 2       # hidden scenario parameters
S_DEMAND = 3
S_WIND = 4
S_LINE_FAIL = 5
S_GEN_FAIL = 6
S_SENSOR = 7
S_FORECAST = 8
S_GAS = 9
S_ADVERSARY = 10
S_INDICATOR = 11


def mix64(z):
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
    return z ^ (z >> 31)


def splitmix64_next(state):
    state = (state + GOLDEN) & MASK64
    return state, mix64(state)


def h64(*words):
    acc = _IV
    for w in words:
        if type(w) is not int or w < 0 or w > MASK64:
            raise ValueError("rng words must be ints in [0, 2^64)")
        acc = mix64(((acc ^ w) + GOLDEN) & MASK64)
    return acc


def uniform(lo, hi, *words):
    """Uniform integer in [lo, hi] (multiply-shift)."""
    n = hi - lo + 1
    if n <= 0:
        raise ValueError("empty range")
    return lo + ((h64(*words) * n) >> 64)


def noise(scale, *words):
    """Approximately normal integer noise (Irwin-Hall of 4), sd ~ 0.577*scale."""
    s = 0
    for k in range(4):
        s += uniform(0, 1000, *words, k)
    return (s - 2000) * scale // 1000


class Draw:
    """Sequential draws on an isolated sub-stream (scenario sampling)."""

    def __init__(self, seed, stream, family, group):
        self.words = (seed, stream, family, group)
        self.n = 0

    def __call__(self, lo, hi):
        v = uniform(lo, hi, *self.words, self.n)
        self.n += 1
        return v

    def choice(self, seq):
        return seq[self(0, len(seq) - 1)]
