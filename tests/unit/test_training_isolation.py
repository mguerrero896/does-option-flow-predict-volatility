"""The native backend accepts fresh numerical samples in its own interpreter."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy import sparse
from sklearn.base import clone

from mds650 import _native_training as native
from mds650 import training
from mds650._training_wire import MAX_BYTES, MAX_HEADER, receive, send


def test_normal_installation_excludes_native_training() -> None:
    # This must also run from the separate environment for the frozen RP2 tests.
    check = (
        "from importlib.util import find_spec; "
        "assert find_spec('lightgbm') is None; "
        "import mds650.modeling, mds650.rp2.ladder, mds650.rp3.frozen_forecasters; "
        "assert find_spec('lightgbm') is None"
    )
    subprocess.run(
        ["uv", "run", "--locked", "--isolated", "--no-dev", "python", "-I", "-B", "-c", check],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
    )


def test_fresh_fit_only_and_no_ambient_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    previous = sys.modules.get("lightgbm")
    training.close_worker()
    monkeypatch.setenv("SAMPLE_PRIVATE_VALUE", "no inheritance")
    original = training.subprocess.Popen
    seen = []

    def observe(*args, **kwargs):
        assert "SAMPLE_PRIVATE_VALUE" not in kwargs["env"]
        assert not {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}.intersection(kwargs["env"])
        seen.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(training.subprocess, "Popen", observe)
    x = np.arange(360, dtype=float).reshape(-1, 3)
    y = np.arange(1, len(x) + 1, dtype=float)
    model = training.TrainingRegressor(
        {"n_estimators": 4, "n_jobs": 1, "random_state": 9, "verbosity": -1, "objective": "gamma"}
    )
    try:
        first = model.fit(x, y)
        owner = first.booster_._owner
        assert owner.pid != os.getpid()
        assert owner.prefix != Path(sys.prefix).resolve()
        assert "--isolated" in seen[0] and "--locked" in seen[0]
        assert seen[0][seen[0].index("--only-group") + 1] == "native-training"
        assert sys.modules.get("lightgbm") is previous
        second = clone(model).fit(sparse.csr_matrix(x), y)
        expected = first.predict(x)
        assert np.isfinite(expected).all() and np.ptp(expected) > 0
        np.testing.assert_array_equal(second.predict(sparse.csr_matrix(x)), expected)
        for kind in ("gain", "split"):
            assert first.booster_.feature_importance(importance_type=kind).sum() > 0
        with pytest.raises(ValueError, match="UNKNOWN_IMPORTANCE"):
            first.booster_.feature_importance(importance_type="other")
        with pytest.raises(ValueError, match="REQUEST_FAILED"):
            owner.call({"op": "predict", "key": first.booster_._key, "model_file": "wrong"}, {})
        with pytest.raises(ValueError, match="REQUEST_FAILED"):
            training.TrainingRegressor({"model_str": "forbidden"}).fit(x, y)
        del second
        # A rejected request or a released handle cannot change a different fit.
        np.testing.assert_array_equal(first.predict(x), expected)
        assert len(seen) == 1
    finally:
        training.close_worker()
    assert owner.process.poll() == 0
    with pytest.raises(RuntimeError, match="FIT_EXPIRED"):
        first.predict(x)
    assert sys.modules.get("lightgbm") is previous


def test_trained_export_is_one_way_and_repeatable() -> None:
    x = np.linspace(0, 1, 200).reshape(-1, 1)
    data = {"x": x, "y": np.square(x[:, 0])}
    params = {"objective": "regression", "seed": 650, "n_jobs": 1, "verbosity": -1}
    a = training.train(params, data, num_boost_round=3)
    b = training.train(params, data, num_boost_round=3)
    assert a.model_to_string() == b.model_to_string()
    assert a.model_to_string().count("Tree=") == 3
    np.testing.assert_array_equal(a.predict(x), b.predict(x))
    with pytest.raises(ValueError, match="REQUEST_FAILED"):
        a._owner.call({"op": "load", "key": a._key}, {})


def test_without_uv_fits_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(training.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="needs uv"):
        training._Worker()


@pytest.mark.parametrize(
    "item",
    [
        {"init_model": "file"},
        {"input_model": "path"},
        {"pred_contrib": True},
        {"objective": "other"},
        {"verbosity": "-1"},
        {"monotone_constraints": [2]},
        {"seed": True},
        {"deterministic": 1},
        {"metric": "custom"},
    ],
)
def test_only_known_training_parameters(item) -> None:
    with pytest.raises(ValueError, match="UNREGISTERED_PARAMETER"):
        native.parameters(item)


def test_worker_protocol_is_bounded() -> None:
    config = dict(
        seed=0,
        deterministic=True,
        force_col_wise=True,
        metric="None",
        objective="regression",
        monotone_constraints=[-1, 0, 1],
    )
    assert native.parameters(config) == config
    with pytest.raises(ValueError, match="UNKNOWN_OPERATION"):
        native._execute({}, {"op": "load", "key": 0}, {})
    with pytest.raises(ValueError, match="UNKNOWN_OPERATION"):
        native._execute({}, {"op": "predict", "key": 0, "pred_contrib": True}, {})
    with pytest.raises(KeyError):
        native._execute({}, {"op": "predict", "key": 0}, {})
    models = {1: object()}
    assert native._execute(models, {"op": "release", "key": 1}, {}) == ({}, {})
    assert not models
    with pytest.raises(SystemExit, match="ISOLATION_REQUIRED"):
        native.main()


def test_transfer_arrays_without_object_deserialization() -> None:
    vector = np.arange(120_000, dtype=np.float64)[::3]
    matrix = vector.reshape(-1, 2)
    pipe = io.BytesIO()
    send(pipe, {"op": "test"}, {"v": vector, "m": matrix, "empty": np.empty(0)})
    pipe.seek(0)
    header, data = receive(pipe)
    assert header == {"op": "test"}
    np.testing.assert_array_equal(vector, data["v"])
    np.testing.assert_array_equal(matrix, data["m"])
    assert data["empty"].size == 0
    for a in (np.array(["file"]), np.array([object()]), np.empty((1, 1, 1))):
        with pytest.raises(ValueError, match="NUMERIC_INPUT_REQUIRED"):
            send(io.BytesIO(), {}, {"x": a})


@pytest.mark.parametrize(
    ("data", "error", "reason"),
    [
        (b"", EOFError, "CLOSED"),
        (b"x" * (MAX_HEADER + 1), ValueError, "BAD_HEADER"),
        (b"[0,0]\n", ValueError, "BAD_MESSAGE"),
        (b'[{},[["x","|O",[1]]]]\n', ValueError, "BAD_ARRAY"),
        (b'[{},[["x","|u1",[-1]]]]\n', ValueError, "BAD_ARRAY"),
        (
            (json.dumps([{}, [["x", "|u1", [MAX_BYTES + 1]]]]) + "\n").encode(),
            ValueError,
            "ARRAY_LIMIT",
        ),
        (b'[{},[["x","|u1",[10]]]]\nx', EOFError, "TRUNCATED_ARRAY"),
    ],
)
def test_invalid_frames_are_rejected(data, error, reason) -> None:
    with pytest.raises(error, match=reason):
        receive(io.BytesIO(data))
