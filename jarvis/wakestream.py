"""The wake word's sound-to-features network, one step at a time (25 Dec 2026).

openWakeWord's embedding model looks at the last 76 mel frames (0.76 s) and is run over all
of them again every 80 ms, though only 8 are new: 1.3 ms a step, the biggest single cost of
a quiet Jarvis. Every layer of it works on a few neighbouring moments and none pads the
time axis, so the same network fed the 8 new frames, plus the 2 last frames each layer saw
before them, gives the same numbers. No past result is fed back: a rounding difference
cannot build up. Measured on this PC: the same bits, a third of the time.

StreamEmbedding takes the place of AudioFeatures.embedding_model_predict and is given the
same windows. A window that does not continue the last one (after a reset, or any other use)
is worked out whole."""
from __future__ import annotations

from pathlib import Path

import numpy as np

FRAMES, HOP, MELS = 76, 8, 32           # a window, what is new in the next one, its width
KEEP = 2                                # frames each time layer (3 tall) needs from before


# ---- the model file, rewritten to carry each layer's last frames ----------------
# An ONNX file is a protobuf. Only a list of nodes changes, so it is edited here: the onnx
# package would be one more thing to install and load.

def _varint(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def _field(no: int, value) -> bytes:
    if isinstance(value, int):
        return _varint(no << 3) + _varint(value)
    value = value.encode() if isinstance(value, str) else value
    return _varint(no << 3 | 2) + _varint(len(value)) + value


def _fields(buf: bytes) -> list[tuple[int, object, bytes]]:
    """(field number, value, its own bytes) for every field of one message."""
    out, i = [], 0

    def varint() -> int:
        nonlocal i
        n = shift = 0
        while True:
            b = buf[i]
            i += 1
            n |= (b & 127) << shift
            shift += 7
            if b < 128:
                return n
    while i < len(buf):
        start = i
        key = varint()
        kind = key & 7
        if kind == 0:
            value: object = varint()
        else:
            size = varint() if kind == 2 else {1: 8, 5: 4}[kind]
            value, i = buf[i:i + size], i + size
        out.append((key >> 3, value, buf[start:i]))
    return out


def _all(buf: bytes, no: int) -> list:
    return [v for n, v, _ in _fields(buf) if n == no]


def _ints(node: bytes, name: str) -> list[int]:
    """A node's whole-number list attribute ("kernel_shape"), [] without it."""
    for a in _all(node, 5):
        if _all(a, 1) == [name.encode()]:
            got = _all(a, 8)
            return [n for v in got for n in (_packed(v) if isinstance(v, bytes) else [v])]
    return []


def _packed(buf: bytes) -> list[int]:
    out, n, shift = [], 0, 0
    for b in buf:
        n |= (b & 127) << shift
        shift += 7
        if b < 128:
            out.append(n)
            n = shift = 0
    return out


def _join(ins: list[str], out: str) -> bytes:
    """A node putting two tensors one after the other in time (axis 2)."""
    return b"".join(_field(1, x) for x in ins) + _field(2, out) + _field(3, out) + \
        _field(4, "Concat") + _field(5, _field(1, "axis") + _field(3, 2) + _field(20, 2))


def _value(name: str, dims: list) -> bytes:
    """A float tensor going in or out; a dim is a number or a name."""
    shape = b"".join(_field(1, _field(1 if isinstance(d, int) else 2, d)) for d in dims)
    return _field(1, name) + _field(2, _field(1, _field(1, 1) + _field(2, shape)))


def streaming(model: bytes) -> tuple[bytes, list[tuple[int, int]]]:
    """The same network taking "frames" (N, 1, any number, 32) and, for each layer that
    looks across time, the frames it kept; also (channels, width) of each of those.
    ValueError when the model is not the one this was written for."""
    top = _fields(model)
    graph = _fields(next(v for n, v, _ in top if n == 7))
    nodes = [v for n, v, _ in graph if n == 1]
    dims = {_all(v, 8)[0]: [d for x in _all(v, 1) for d in (
        _packed(x) if isinstance(x, bytes) else [x])] for n, v, _ in graph if n == 5}
    if not nodes or _all(nodes[0], 4) != [b"Reshape"]:
        raise ValueError("no reshape first")
    x, width, kept, out = _all(nodes[0], 2)[0].decode(), MELS, [], []
    reshape = _all(nodes[0], 1)[1]             # its target shape: used by nothing else
    for node in nodes[1:]:
        op, tall = _all(node, 4)[0], _ints(node, "kernel_shape")[:1]
        if op not in (b"Conv", b"LeakyRelu", b"Max", b"MaxPool", b"Reshape"):
            raise ValueError(f"a layer it doesn't know: {op.decode()}")
        if op in (b"Conv", b"MaxPool") and (_ints(node, "pads") or [0])[0]:
            raise ValueError("a layer pads the time axis")
        if op == b"MaxPool":
            width //= 2
        if op == b"Conv" and tall != [1]:
            if tall != [KEEP + 1]:
                raise ValueError(f"a layer {tall} tall")
            i, source = len(kept), _all(node, 1)[0].decode()
            kept.append((dims[_all(node, 1)[1]][1], width))
            out.append(_join([f"kept{i}", source], f"seen{i}"))
            # The layer's own first input is the first field 1 of the node.
            parts = _fields(node)
            at = next(j for j, (n, _, _) in enumerate(parts) if n == 1)
            node = b"".join(_field(1, f"seen{i}") if j == at else raw
                            for j, (_, _, raw) in enumerate(parts))
        out.append(node)
    ends = [_field(11, _value(x, ["n", 1, "t", MELS]))]
    for i, (c, w) in enumerate(kept):
        ends += [_field(11, _value(f"kept{i}", ["n", c, f"k{i}", w])),
                 _field(12, _value(f"seen{i}", ["n", c, f"s{i}", w]))]
    new = b"".join([_field(1, n) for n in out] +
                   [raw for n, v, raw in graph if n not in (1, 11, 13) and
                    not (n == 5 and _all(v, 8) == [reshape])] + ends)
    return b"".join(_field(7, new) if n == 7 else raw for n, _, raw in top), kept


class StreamEmbedding:
    """AudioFeatures.embedding_model_predict, for one stream."""

    def __init__(self, path: Path | str):
        import onnxruntime as ort
        options = ort.SessionOptions()            # as openWakeWord runs it: one thread
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        model, self._kept = streaming(Path(path).read_bytes())
        self._session = ort.InferenceSession(model, sess_options=options,
                                             providers=["CPUExecutionProvider"])
        self._inputs = [i.name for i in self._session.get_inputs()]
        self._last: np.ndarray | None = None      # the window before, to know a next one
        self._state: list = []

    def _run(self, frames: np.ndarray, state: list) -> np.ndarray:
        out = self._session.run(None, dict(zip(self._inputs, [frames[None, None], *state])))
        self._state = [seen[:, :, -KEEP:] for seen in out[1:]]
        return out[0].reshape(-1)

    def _one(self, w: np.ndarray) -> np.ndarray:
        last, self._last = self._last, None       # a failed step is not built on
        if last is not None and np.array_equal(last[HOP:], w[:-HOP]):
            got = self._run(w[-HOP:], self._state)
        else:
            got = self._run(w, [np.zeros((1, c, 0, n), np.float32) for c, n in self._kept])
        self._last = w
        return got

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """x: (windows, 76, 32, 1), as openWakeWord makes them."""
        x = np.asarray(x, np.float32)
        if x.shape[1:] != (FRAMES, MELS, 1):
            raise ValueError(f"not a window of sound: {x.shape}")
        return np.stack([self._one(w.copy()) for w in x[..., 0]]).squeeze()
