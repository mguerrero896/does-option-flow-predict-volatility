"""Worker entry point. No saved-model input or general-purpose command execution."""

from __future__ import annotations

import importlib.util
import os
import sys
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import numpy as np
from scipy import sparse

if TYPE_CHECKING:
    from mds650._training_wire import Arrays, Fields

# Deliberately narrower than LightGBM. This is the union of the registered fits.
_NUMERIC = {
    "seed",
    "random_state",
    "learning_rate",
    "min_child_samples",
    "max_depth",
    "n_estimators",
    "num_leaves",
    "reg_lambda",
    "verbosity",
    "verbose",
    "n_jobs",
}
_FLAGS = {"deterministic", "force_col_wise", "force_row_wise"}


def parameters(raw: Fields) -> Fields:
    for name, value in raw.items():
        if name in _NUMERIC and type(value) in (int, float):
            continue
        if name in _FLAGS and isinstance(value, bool):
            continue
        if name == "objective" and value in ("regression", "gamma"):
            continue
        if name == "metric" and value == "None":
            continue
        if (
            name == "monotone_constraints"
            and isinstance(value, list)
            and all(type(v) is int and v in (-1, 0, 1) for v in value)
        ):
            continue
        raise ValueError("TRAINING_UNREGISTERED_PARAMETER")
    return raw


def _features(data: Arrays) -> Any:
    if "indices" not in data:
        return data["x"]
    return sparse.csr_matrix(
        (data["x"], data["indices"], data["indptr"]), shape=tuple(data["shape"])
    )


@runtime_checkable
class _Backend(Protocol):
    """Only these training operations are needed from the optional package."""

    def Dataset(self, data: Any, *, label: Any, init_score: Any, free_raw_data: bool) -> object: ...
    def LGBMRegressor(self, **params: Any) -> Any: ...
    def train(
        self, params: Fields, dataset: object, *, num_boost_round: int, **options: Any
    ) -> Any: ...
    def early_stopping(self, rounds: int, *, verbose: bool) -> object: ...
    def record_evaluation(self, history: dict[str, dict[str, list[float]]]) -> object: ...


def _fit(req: Fields, data: Arrays) -> tuple[Any, Arrays]:
    from mds650.rp2.qlike_objective import lightgbm_metric, lightgbm_objective

    params = parameters(req["params"])
    lgb = import_module("lightgbm")
    if not isinstance(lgb, _Backend):
        raise RuntimeError("TRAINING_UNSUPPORTED_BACKEND")
    if req["op"] == "regressor":
        return lgb.LGBMRegressor(**params).fit(_features(data), data["y"]), {}

    if req.get("custom", False):
        params = {**params, "objective": lightgbm_objective(data["criterion"])}

    def dataset(prefix: str) -> object:
        label = data[prefix + "y"]
        start = req.get("start")
        scores = None if start is None else np.full(len(label), float(start))
        return lgb.Dataset(data[prefix + "x"], label=label, init_score=scores, free_raw_data=False)

    rounds = int(req["rounds"])
    if "valid_x" not in data:
        return lgb.train(params, dataset(""), num_boost_round=rounds), {}
    history: dict[str, dict[str, list[float]]] = {}
    metric = lightgbm_metric(data["valid_criterion"])
    if not callable(metric):
        raise TypeError("TRAINING_METRIC")
    model = lgb.train(
        params,
        dataset(""),
        num_boost_round=rounds,
        valid_sets=[dataset("valid_")],
        feval=metric,
        callbacks=[
            lgb.early_stopping(req["patience"], verbose=False),
            lgb.record_evaluation(history),
        ],
    )
    return model, {"curve": np.asarray(next(iter(next(iter(history.values())).values())))}


def _execute(models: dict[int, Any], req: Fields, data: Arrays) -> tuple[Fields, Arrays]:
    op = req["op"]
    allowed = {
        "train": {"params", "rounds", "start", "custom", "patience"},
        "regressor": {"params"},
        "predict": set(),
        "gain": set(),
        "split": set(),
        "export": set(),
        "release": set(),
    }
    if op not in allowed or req.keys() - allowed[op] - {"op", "key"}:
        raise ValueError("TRAINING_UNKNOWN_OPERATION")
    if op == "release":
        del models[req["key"]]
        return {}, {}
    if op in ("train", "regressor"):
        fitted, extra = _fit(req, data)
        key = req["key"]
        models[key] = fitted
        return {"best": int(fitted.best_iteration) if op == "train" else 0}, extra
    # This table contains objects freshly fitted in this process only. Accept no
    # path, model text, prediction flags or general LightGBM keyword arguments.
    fitted = models[req["key"]]
    if op == "predict":
        return {}, {"value": np.asarray(fitted.predict(_features(data)), dtype=np.float64)}
    if op in ("gain", "split"):
        return {}, {"value": fitted.booster_.feature_importance(importance_type=op)}
    assert op == "export"
    return {}, {"value": np.frombuffer(fitted.model_to_string().encode("utf8"), dtype=np.uint8)}


def main() -> None:
    if not sys.flags.isolated or sys.prefix == sys.base_prefix or version("lightgbm") != "4.7.0":
        raise SystemExit("TRAINING_ISOLATION_REQUIRED")
    # Reserve a private return channel even if a native library writes to stdout.
    channel = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    # Load only our package. Never add the caller's site-packages to sys.path.
    spec = importlib.util.spec_from_file_location("mds650", Path(__file__).with_name("__init__.py"))
    if spec is None or spec.loader is None:
        raise RuntimeError("TRAINING_MODULE_MISSING")
    package = importlib.util.module_from_spec(spec)
    sys.modules["mds650"] = package
    spec.loader.exec_module(package)
    from mds650._training_wire import receive, send

    models: dict[int, Any] = {}
    with channel:
        send(channel, {"ready": True, "pid": os.getpid(), "prefix": sys.prefix}, {})
        while True:
            try:
                req, data = receive(sys.stdin.buffer)
            except EOFError:
                return
            try:
                fields, values = _execute(models, req, data)
            except (ValueError, RuntimeError, TypeError, KeyError) as exc:
                # Keep customer inputs and native diagnostics off the protocol.
                send(channel, {"error": type(exc).__name__}, {})
            else:
                send(channel, fields, values)
            del req, data


if __name__ == "__main__":
    main()
