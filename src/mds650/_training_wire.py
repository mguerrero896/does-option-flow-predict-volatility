"""Length-delimited numeric pipe. No files, model input, dynamic classes or pickle."""

from __future__ import annotations

import json
import math
from typing import IO, Any

import numpy as np
from numpy.typing import NDArray

type Arrays = dict[str, NDArray[Any]]
type Fields = dict[str, Any]
MAX_HEADER = 8192
MAX_BYTES = 2**31
DTYPES = {np.dtype(k).str for k in ("bool", "u1", "i4", "i8", "f4", "f8")}


def send(pipe: IO[bytes], fields: Fields, data: Arrays) -> None:
    """Send one small metadata record followed by contiguous numerical samples."""
    items = [(k, v.dtype.str, v.shape) for k, v in data.items()]
    header = json.dumps([fields, items], allow_nan=False).encode("ascii") + b"\n"
    if (
        len(header) > MAX_HEADER
        or len(items) > 12
        or any(
            a.dtype.str not in DTYPES or a.ndim not in (1, 2) or a.nbytes > MAX_BYTES
            for a in data.values()
        )
    ):
        raise ValueError("TRAINING_NUMERIC_INPUT_REQUIRED")
    pipe.write(header)
    for a in data.values():
        if a.size:
            pipe.write(memoryview(np.ascontiguousarray(a)).cast("B"))
    pipe.flush()


def receive(pipe: IO[bytes]) -> tuple[Fields, Arrays]:
    header = pipe.readline(MAX_HEADER + 1)
    if not header:
        raise EOFError("TRAINING_WORKER_CLOSED")
    if not header.endswith(b"\n") or len(header) > MAX_HEADER:
        raise ValueError("TRAINING_BAD_HEADER")
    fields, items = json.loads(header)
    if not isinstance(fields, dict) or not isinstance(items, list) or len(items) > 12:
        raise ValueError("TRAINING_BAD_MESSAGE")
    data: Arrays = {}
    for name, kind, shape in items:
        if (
            name in data
            or kind not in DTYPES
            or len(shape) not in (1, 2)
            or any(type(x) is not int or x < 0 for x in shape)
        ):
            raise ValueError("TRAINING_BAD_ARRAY")
        n = math.prod(shape) * np.dtype(kind).itemsize
        if n > MAX_BYTES:
            raise ValueError("TRAINING_ARRAY_LIMIT")
        raw = pipe.read(n)
        if len(raw) != n:
            raise EOFError("TRAINING_TRUNCATED_ARRAY")
        data[name] = np.frombuffer(raw, dtype=kind).reshape(shape)
    return fields, data
