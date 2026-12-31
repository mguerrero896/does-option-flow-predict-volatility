"""Numeric-only training client. Sealed RP3 predictions never start the worker."""

from __future__ import annotations

import atexit
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import weakref
from contextlib import suppress
from pathlib import Path
from queue import SimpleQueue
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse
from sklearn.base import BaseEstimator, RegressorMixin  # type: ignore[import-untyped]

from mds650._training_wire import Arrays as Arrays
from mds650._training_wire import Fields, receive, send

_LOCK = threading.RLock()
_KEYS = itertools.count(1)
_ENV = {
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "HOME",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "UV_CACHE_DIR",
    "UV_OFFLINE",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "POLARS_MAX_THREADS",
}


class _Worker:
    def __init__(self) -> None:
        uv = shutil.which("uv")
        script = Path(__file__).resolve().with_name("_native_training.py")
        project = script.parent / "_training_project"
        if not project.is_dir():
            project = script.parents[2]
        self.released: SimpleQueue[int] = SimpleQueue()
        if not uv or not (project / "uv.lock").is_file():
            raise RuntimeError("Training needs uv and its bundled dependency lock")
        environment = {k: v for k, v in os.environ.items() if k.upper() in _ENV}
        environment.update(UV_NO_PROGRESS="1", UV_PYTHON_DOWNLOADS="never")
        self.process = subprocess.Popen(
            [
                uv,
                "run",
                "--quiet",
                "--locked",
                "--isolated",
                "--no-build",
                "--project",
                str(project),
                "--only-group",
                "native-training",
                "--python",
                sys.executable,
                "python",
                "-I",
                "-B",
                "-u",
                str(script),
            ],
            env=environment,
            cwd=tempfile.gettempdir(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert self.process.stdout is not None and self.process.stdin is not None
        self.writer, self.reader = self.process.stdin, self.process.stdout
        try:
            status, _ = receive(self.reader)
            self.pid = int(status["pid"])
            self.prefix = Path(status["prefix"]).resolve()
            if (
                not status.get("ready")
                or self.pid == os.getpid()
                or self.prefix == Path(sys.prefix).resolve()
            ):
                raise RuntimeError("TRAINING_NOT_ISOLATED")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        with suppress(BrokenPipeError):
            self.writer.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.reader.close()

    def call(self, fields: Fields, data: Arrays) -> tuple[Fields, Arrays]:
        with _LOCK:
            if self.process.poll() is not None:
                raise RuntimeError("TRAINING_WORKER_CLOSED")
            # A finalizer may run inside an unrelated pipe operation. Drain
            # released handles only at a safe command boundary.
            while not self.released.empty():
                send(self.writer, {"op": "release", "key": self.released.get()}, {})
                released, _ = receive(self.reader)
                if released:
                    raise RuntimeError("TRAINING_RELEASE_FAILED")
            send(self.writer, fields, data)
            result, values = receive(self.reader)
            if "error" in result:
                raise ValueError(f"TRAINING_REQUEST_FAILED:{result['error']}")
            return result, values


_worker: _Worker | None = None


def _get_worker() -> _Worker:
    global _worker
    with _LOCK:
        if _worker is None:
            _worker = _Worker()
        return _worker


@atexit.register
def close_worker() -> None:
    """Release the worker and its temporary environment after the last fit."""
    global _worker
    with _LOCK:
        if _worker is not None:
            _worker.close()
            _worker = None


def _features(x: Any) -> Arrays:
    if sparse.issparse(x):
        a = x.tocsr()
        return {"x": a.data, "indices": a.indices, "indptr": a.indptr, "shape": np.asarray(a.shape)}
    return {"x": np.asarray(x)}


class Fit:
    """Handle to a single live fit. There is no method for loading a model."""

    def __init__(self, request: Fields, data: Arrays) -> None:
        self._owner = _get_worker()
        self._key = next(_KEYS)
        result, values = self._owner.call({**request, "key": self._key}, data)
        self.best_iteration = int(result["best"])
        self.curve = values.get("curve", np.empty(0))
        weakref.finalize(self, self._owner.released.put, self._key)

    def _query(self, op: str, data: Arrays) -> NDArray[Any]:
        if self._owner is not _worker:
            raise RuntimeError("TRAINING_FIT_EXPIRED")
        return self._owner.call({"op": op, "key": self._key}, data)[1]["value"]

    def predict(self, x: Any) -> NDArray[np.float64]:
        return self._query("predict", _features(x))

    def feature_importance(self, *, importance_type: str) -> NDArray[Any]:
        if importance_type not in ("gain", "split"):
            raise ValueError("TRAINING_UNKNOWN_IMPORTANCE")
        return self._query(importance_type, {})

    def model_to_string(self) -> str:
        return self._query("export", {}).tobytes().decode("utf8")


def train(
    params: Fields,
    data: Arrays,
    *,
    num_boost_round: int,
    init_score: float | None = None,
    custom: bool = False,
    patience: int | None = None,
) -> Fit:
    """Submit numerical samples and the project's fixed estimation settings."""
    return Fit(
        {
            "op": "train",
            "params": params,
            "rounds": num_boost_round,
            "start": init_score,
            "custom": custom,
            "patience": patience,
        },
        data,
    )


class TrainingRegressor(RegressorMixin, BaseEstimator):  # type: ignore[misc]  # sklearn lacks stubs
    """Scikit-learn adapter for the project's fresh gamma and regression fits."""

    def __init__(self, parameters: Fields) -> None:
        self.parameters = parameters

    def fit(self, x: Any, y: Any) -> TrainingRegressor:
        self.booster_ = Fit(
            {"op": "regressor", "params": self.parameters}, {**_features(x), "y": np.asarray(y)}
        )
        self.n_features_in_ = x.shape[1]
        return self

    def predict(self, x: Any) -> NDArray[np.float64]:
        return self.booster_.predict(x)
