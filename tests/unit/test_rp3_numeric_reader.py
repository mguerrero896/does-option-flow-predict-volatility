"""Bounds and numerical conventions of the limited RP3 reader."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from mds650.rp3.numpy_scoring import read_verified_model

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "rp3_score_isolated.py"

HEADER = "tree\nversion=v4\nnum_class=1\nnum_tree_per_iteration=1\nmax_feature_idx=0\n"
STUMP = """Tree=0
num_leaves=2
num_cat=0
is_linear=0
decision_type=2
split_feature=0
threshold=-1.0000000180025095e-35
left_child=-1
right_child=-2
leaf_value=8 -3

"""
CONSTANT = """Tree=1
num_leaves=1
num_cat=0
is_linear=0
decision_type=
split_feature=
threshold=
left_child=
right_child=
leaf_value=5

"""
FOOTER = "end of trees\n[boosting: gbdt]\n[objective: custom]\n[zero_as_missing: 0]\n"


def _example(tree: str = STUMP) -> bytes:
    sizes = f"tree_sizes={len(tree)} {len(CONSTANT)}\n\n"
    return (HEADER + sizes + tree + CONSTANT + FOOTER).encode("ascii")


def test_dense_zero_cutoff_chunking_and_constant_tree() -> None:
    model = read_verified_model(_example())
    edge = -1.0000000180025095e-35
    row = [np.nextafter(edge, -np.inf), edge, np.nextafter(edge, np.inf), 0, -1]
    x = np.tile(row, 1000).reshape(-1, 1)
    original = x.copy()
    x.flags.writeable = False
    np.testing.assert_array_equal(model.predict(x), np.tile([13, 2, 2, 2, 13], 1000))
    np.testing.assert_array_equal(model.predict(x[:1]), [13])
    np.testing.assert_array_equal(model.predict(x[:0]), [])
    np.testing.assert_array_equal(x, original)


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_no_silent_missing_or_infinite_values(bad: float) -> None:
    model = read_verified_model(_example())
    with pytest.raises(ValueError, match="RP3_TREE_NONFINITE"):
        model.predict(np.array([[bad]]))


def test_invalid_design() -> None:
    model = read_verified_model(_example())
    for x in (np.ones(3), np.ones((1, 2)), np.ones((1, 1), dtype=np.int64)):
        with pytest.raises(ValueError, match="RP3_TREE_DESIGN"):
            model.predict(x)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", "SIZE"),
        (b"\xff", "INCOMPLETE"),
        (_example().replace(b"tree\n", b"other\n"), "FORMAT"),
        (_example().replace(b"v4", b"v3"), "HEADER"),
        (_example().replace(b"num_class=1", b"num_class=2"), "HEADER"),
        (_example().replace(b"version=v4", b"version=v4\nversion=v4"), "FIELD"),
        (_example().replace(b"tree_sizes=", b"tree_sizes=\n\n"), "COUNT"),
        (_example().replace(b"tree_sizes=", b"tree_sizes=0 "), "LENGTH"),
        (_example().replace(b"[boosting: gbdt]", b"[boosting: rf]"), "PARAMETERS"),
        (_example(STUMP.replace("num_cat=0", "num_cat=1")), "TYPE"),
        (_example(STUMP.replace("8 -3", "8 nan")), "LEAVES"),
        (_example(STUMP.replace("decision_type=2", "decision_type=0")), "DECISION"),
        (_example(STUMP.replace("right_child=-2", "right_child=-1")), "TOPOLOGY"),
        (_example(STUMP.replace("right_child=-2", "right_child=0")), "TOPOLOGY"),
        (_example(STUMP.replace("split_feature=0", "split_feature=1")), "SPLIT"),
        (
            _example(
                STUMP.replace("num_leaves=2", "num_leaves=3")
                .replace("8 -3", "8 -3 4")
                .replace("type=2", "type=2 2")
            ),
            "SHAPE",
        ),
    ],
)
def test_unsupported_inputs_fail_closed(data: bytes, reason: str) -> None:
    with pytest.raises(ValueError, match="RP3_TREE_" + reason):
        read_verified_model(data)


@pytest.mark.parametrize(
    ("flags", "reason"),
    [([], "RP3_ISOLATION_REQUIRED"), (["-I"], "RP3_LIGHTGBM_PRESENT")],
)
def test_isolated_launcher_refuses_full_environment(flags: list[str], reason: str) -> None:
    # The standard environment is now clean. Exercise the same negative
    # assertion against the real, separately installed training distribution.
    command = [sys.executable]
    if reason == "RP3_LIGHTGBM_PRESENT":
        command = [
            "uv",
            "run",
            "--locked",
            "--isolated",
            "--no-build",
            "--only-group",
            "native-training",
            "--project",
            str(ROOT),
            "python",
        ]
    result = subprocess.run(
        [*command, *flags, "-B", str(LAUNCHER), "--self-check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert reason in result.stderr


def test_standard_install_is_sufficient_for_locked_scoring() -> None:
    """Validate both sealed models in the same default installation used by CI."""
    result = subprocess.run(
        [
            "uv",
            "run",
            "--locked",
            "--isolated",
            "--no-dev",
            "python",
            "-I",
            "-B",
            str(LAUNCHER),
            "--self-check",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
