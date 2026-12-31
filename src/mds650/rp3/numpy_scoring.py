"""Small numerical reader for the hash-verified RP3 pair.

Only the v4 scalar, numerical, custom-objective GBDTs produced by RP3 are in
scope. There is no native model parser, object deserialization, training, SHAP
or fallback here. Always authenticate both model files in load_frozen first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

type FloatArray = npt.NDArray[np.float64]
type Split = tuple[int, float, int, int]

_MAX_TREES: Final = 2000
_MAX_LEAVES: Final = 31
_BATCH: Final = 4096
# LightGBM v4.7.0, meta.h and RowPairFunctionFromDenseMatrix in src/c_api.cpp:
# the dense input path drops magnitudes <= 1e-35f (float promoted to double).
_ZERO_THRESHOLD: Final = float(np.float32(1e-35))


def _fields(block: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in block.strip().splitlines():
        key, sep, value = line.partition("=")
        if not sep or not key or key in fields:
            raise ValueError("RP3_TREE_FIELD")
        fields[key] = value
    return fields


@dataclass(frozen=True, slots=True)
class _Tree:
    splits: tuple[Split, ...]
    leaves: tuple[float, ...]


def _tree(block: str, number: int, width: int) -> _Tree:
    fields = _fields(block)
    if fields["Tree"] != str(number) or fields["num_cat"] != "0" or fields["is_linear"] != "0":
        raise ValueError("RP3_TREE_TYPE")
    size = int(fields["num_leaves"])
    leaves = tuple(map(float, fields["leaf_value"].split()))
    if not 1 <= size <= _MAX_LEAVES or len(leaves) != size or not all(map(math.isfinite, leaves)):
        raise ValueError("RP3_TREE_LEAVES")

    # Feature imputation supplies finite inputs. Only ordinary numerical <=
    # splits with no missing-value routing are supported (default-left bit).
    if fields["decision_type"].split() != ["2"] * (size - 1):
        raise ValueError("RP3_TREE_DECISION")
    rows = zip(
        map(int, fields["split_feature"].split()),
        map(float, fields["threshold"].split()),
        map(int, fields["left_child"].split()),
        map(int, fields["right_child"].split()),
        strict=True,
    )
    splits = tuple(rows)
    if len(splits) != size - 1:
        raise ValueError("RP3_TREE_SHAPE")
    # Each non-root node has exactly one parent. Child splits are numbered
    # after their parents. Leaf k is encoded as -(k + 1).
    if size > 1:
        children = set(range(1, size - 1)) | set(range(-size, 0))
        for i, (feature, threshold, left, right) in enumerate(splits):
            if not 0 <= feature < width or not math.isfinite(threshold):
                raise ValueError("RP3_TREE_SPLIT")
            for child in (left, right):
                if child not in children or 0 <= child <= i:
                    raise ValueError("RP3_TREE_TOPOLOGY")
                children.remove(child)
    return _Tree(splits, leaves)


@dataclass(frozen=True, slots=True)
class NumericEnsemble:
    width: int
    trees: tuple[_Tree, ...]

    def predict(self, design: FloatArray) -> FloatArray:
        """Compute raw scores, leaving the frozen offset and link to the caller."""
        if design.ndim != 2 or design.shape[1] != self.width or design.dtype != np.float64:
            raise ValueError("RP3_TREE_DESIGN")
        scores = np.zeros(len(design), dtype=np.float64)
        for start in range(0, len(design), _BATCH):
            x = np.array(design[start : start + _BATCH].T, order="C", copy=True)
            if not np.isfinite(x).all():
                raise ValueError("RP3_TREE_NONFINITE")
            x[np.abs(x) <= _ZERO_THRESHOLD] = 0.0
            out = scores[start : start + _BATCH]
            scratch = np.empty((2 * _MAX_LEAVES - 1, len(out)), dtype=np.float64)
            for tree in self.trees:
                # Nonnegative indices select internal nodes, negative ones
                # select the leaves at the end of this tree's slice.
                n = len(tree.leaves)
                values = scratch[: 2 * n - 1]
                values[-n:] = np.asarray(tree.leaves[::-1])[:, None]
                for i in reversed(range(n - 1)):
                    feature, threshold, left, right = tree.splits[i]
                    values[i] = np.where(x[feature] <= threshold, values[left], values[right])
                # Keep the native summation order. Leaf values include shrinkage.
                out += values[0]
        return scores


def read_verified_model(data: bytes) -> NumericEnsemble:
    """Read a verified numeric RP3 model. Never auto-detect or load other formats."""
    if not 0 < len(data) <= 16 * 1024 * 1024:
        raise ValueError("RP3_TREE_SIZE")
    try:
        text = data.decode("ascii")
        header, body = text.split("\n\n", 1)
        if not header.startswith("tree\n"):
            raise ValueError("RP3_TREE_FORMAT")
        fields = _fields(header.removeprefix("tree\n"))
        width = int(fields["max_feature_idx"]) + 1
        if (
            fields["version"] != "v4"
            or fields["num_class"] != "1"
            or fields["num_tree_per_iteration"] != "1"
            or not 1 <= width <= 512
            or "objective" in fields
            or "average_output" in fields
        ):
            raise ValueError("RP3_TREE_HEADER")
        sizes = tuple(map(int, fields["tree_sizes"].split()))
        if not 1 <= len(sizes) <= _MAX_TREES:
            raise ValueError("RP3_TREE_COUNT")
        trees = []
        offset = 0
        for i, size in enumerate(sizes):
            if not 0 < size <= len(body) - offset:
                raise ValueError("RP3_TREE_LENGTH")
            trees.append(_tree(body[offset : offset + size], i, width))
            offset += size
        footer = body[offset:]
        if not footer.startswith("end of trees\n") or not all(
            flag in footer.splitlines()
            for flag in ("[boosting: gbdt]", "[objective: custom]", "[zero_as_missing: 0]")
        ):
            raise ValueError("RP3_TREE_PARAMETERS")
    except (KeyError, UnicodeError) as exc:
        raise ValueError("RP3_TREE_INCOMPLETE") from exc
    return NumericEnsemble(width, tuple(trees))
