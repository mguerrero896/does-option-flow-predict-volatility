"""Run the sealed RP3 batch command in an inference-only environment.

See SECURITY.md for environment setup. Invoke with python -I. The self-check
uses synthetic rows and neither reads evaluation inputs nor writes a bank.
"""

from __future__ import annotations

import runpy
import sys
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    if not sys.flags.isolated:
        raise SystemExit("RP3_ISOLATION_REQUIRED: use python -I")
    sys.path.insert(0, str(ROOT / "src"))
    if find_spec("lightgbm") is not None:
        raise SystemExit("RP3_LIGHTGBM_PRESENT: use a separate rp3-score environment")
    if sys.argv[1:] == ["--self-check"]:
        import numpy as np

        from mds650.rp3.frozen_forecasters import load_frozen

        pair = load_frozen(ROOT / "artifacts" / "rp3" / "frozen")
        for name, model in pair.boosters.items():
            values = model.predict(np.zeros((2, model.width), dtype=np.float64))
            if values.shape != (2,) or not np.isfinite(values).all():
                raise SystemExit(f"RP3_SELF_CHECK_FAILED: {name}")
        print("RP3_SELF_CHECK_OK: sealed models verified, LightGBM absent, synthetic inputs only")
        return
    # Preserve the original CLI, look-counter, date, storage and duplicate checks.
    runpy.run_path(str(ROOT / "scripts" / "rp3_score_batch.py"), run_name="__main__")


if __name__ == "__main__":
    main()
