"""Inference must work without LightGBM and reproduce the reviewed raw predictions."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import numpy as np

from mds650.rp3.frozen_forecasters import load_frozen

ROOT = Path(__file__).resolve().parents[2]
SEALED = ROOT / "artifacts" / "rp3" / "frozen"

# From LightGBM 4.7.0 on the two independently pinned models, before replacing the reader.
REFERENCE = {
    "b1": (49, "f0766c7dac045d51d1e42ae949737e6ce42fa0a49cf9fa821bcd554ec75552c8"),
    "b1_plus_index": (
        50,
        "8e868c912a15feb5ad058e94756e69c01db7f6f1cb219c5d0b6b07bd17f5b3bb",
    ),
}


def test_prediction_does_not_require_lightgbm() -> None:
    program = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path("src").resolve()))
sys.modules["lightgbm"] = None
import numpy as np
from mds650.rp3.frozen_forecasters import load_frozen
pair = load_frozen(Path("artifacts/rp3/frozen"))
for key, columns in (("b1", 49), ("b1_plus_index", 50)):
    values = pair.boosters[key].predict(np.zeros((2, columns)))
    assert values.shape == (2,) and np.isfinite(values).all()
"""
    subprocess.run([sys.executable, "-I", "-B", "-c", program], cwd=ROOT, check=True)


def test_raw_predictions_match_the_native_reference_byte_for_byte() -> None:
    pair = load_frozen(SEALED)
    for name, (width, expected) in REFERENCE.items():
        i = np.arange(257 * width).reshape(257, width)
        design = (((i * 73 + i // 13) % 1021) - 510).astype(np.float64) / 128
        prediction = np.asarray(pair.boosters[name].predict(design), dtype="<f8")
        assert prediction.shape == (257,)
        assert np.isfinite(prediction).all()
        assert hashlib.sha256(prediction.tobytes()).hexdigest() == expected
