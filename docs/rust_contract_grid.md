# Rust contract-grid selector

MDS650 offers a Rust batch selector for prospective Massive contract-reference preflights. The
standard Python installation continues to use the original selector. The sidecar
`mds650-contract-grid-native` supplies the compiled extension to the separate
`select_contract_grid_rust` Python entry point. Its selection rule uses the same DTE buckets,
moneyness targets, ordered tie-break and output tuple as the original selector.
[Python reference](../src/mds650/massive_contract_selection_v1.py) ·
[Rust adapter](../src/mds650/massive_contract_selection_v2.py) ·
[Rust crate](../rust/contract_grid)

## Build and install on your host

Use CPython 3.12, uv, rustup and a host linker. On Windows use an x64 Developer PowerShell
with the MSVC Build Tools and Windows SDK. Linux uses its native GNU toolchain. On macOS
install the Xcode Command Line Tools. The example uses PowerShell 7 from the repository root.
It installs the project into this checkout's virtual environment and builds one release wheel to a
fresh temporary directory. Rust is pinned to 1.97.0 and Cargo uses the sidecar's checked-in lock
file. [Cargo lock](../rust/contract_grid/Cargo.lock) · [Maturin 1.16.0](https://pypi.org/project/maturin/1.16.0/)

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
uv sync --locked --no-editable --python 3.12
$python = (uv run --locked --no-sync python -c "import sys; print(sys.executable)").Trim()
$env:RUSTUP_TOOLCHAIN = '1.97.0'
rustup toolchain install $env:RUSTUP_TOOLCHAIN --profile minimal
$wheelDir = Join-Path ([IO.Path]::GetTempPath()) ("mds650-selector-" + [guid]::NewGuid())
$buildArgs = @('--release', '--locked', '--interpreter', $python, '--out', $wheelDir)
if ($IsLinux) { $buildArgs += @('--compatibility', 'linux') }

Push-Location -LiteralPath 'rust/contract_grid'
try {
    uvx --python 3.12 --from maturin==1.16.0 maturin build @buildArgs
} finally {
    Pop-Location
}
$wheels = @(Get-ChildItem -LiteralPath $wheelDir -Filter '*.whl' -File)
if ($wheels.Count -ne 1) { throw 'Expected one selector wheel.' }
Get-FileHash -LiteralPath $wheels[0].FullName -Algorithm SHA256
uv pip install --python $python --no-deps $wheels[0].FullName
```

The Linux example creates a wheel for the build host. Build on the intended target or verify
compatibility on that target before using a Linux wheel from a different system. The native
binary is platform-specific. Preserve the precise wheel when reproducing a prospective run.
[Maturin platform tags](https://www.maturin.rs/distribution)

An exact `uv sync` can remove the sidecar because it is installed separately. Keep the wheel
and reinstall it after such a sync, or run installed code with `uv run --no-sync` from this
environment.

## Verify with synthetic inputs

Run this from the same repository root and PowerShell session. It uses no provider client.

```powershell
@"
from datetime import date, timedelta

from mds650.massive_contract_selection_v1 import HistoricalOptionContract, select_contract_grid
from mds650.massive_contract_selection_v2 import (
    rust_selector_binary_sha256,
    select_contract_grid_rust,
)

as_of = date(2025, 1, 2)
candidates = (
    HistoricalOptionContract("O:DEMO44", "DEMO", as_of + timedelta(days=44), 100.0, "call"),
    HistoricalOptionContract("O:DEMO46", "DEMO", as_of + timedelta(days=46), 100.0, "call"),
)
request = {"asset": "DEMO", "as_of": as_of, "spot": 100.0}
actual = select_contract_grid_rust(candidates, **request)
assert actual and actual == select_contract_grid(candidates, **request)
print(rust_selector_binary_sha256())
"@ | & $python -

$env:MDS650_REQUIRE_NATIVE_SELECTOR = '1'
& $python -m pytest tests/unit/test_massive_contract_selection_v1.py `
    tests/unit/test_massive_contract_selection_rust.py `
    tests/unit/test_run_b1v3_provider_preflight_rust.py
```

The binary hash printed by the fixture identifies the loaded extension (`.pyd` or `.so`).
The wheel hash identifies the archive. Record both when verifying distribution and use the
binary hash when selecting a backend for a run.

The [Rust contract grid workflow](../.github/workflows/rust-contract-grid.yml) builds a wheel
on Windows x64, Linux x64 and macOS arm64. It verifies the Maturin package hash for each
runner, runs Cargo formatting, build, tests and Clippy, and imports the installed wheel in a
fresh environment without MDS650. The same wheel is installed alongside a non-editable MDS650
installation for synthetic comparisons and a preflight test using mock HTTP transport.
The strict test flag requires the compiled selector. Each passing job makes its wheel and
SHA-256 checksum available as a workflow artifact for 14 days. Choose the job for your
platform and verify the checksum before using the installation command above.
[Hosted runner architectures](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) ·
[Download workflow artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)

## Choose the backend for a new preflight

The following entry points accept `--selector-backend rust --selector-binary-sha256 SHA` for
a prospective plan:

- [Date-level PIT preflight](../scripts/run_date_level_pit_preflight_v2.py)
- [Independent replication provider preflight](../scripts/run_b1_independent_replication_provider_preflight.py)
- [Replication market control preflight](../scripts/run_b1_replication_market_control_preflight.py)

Use the SHA-256 of the loaded binary from the selected environment. Resolve the selector
through the MDS650 API so it can check the file before the first native import. The process
keeps the verified identity of its loaded extension. Use a fresh process after reinstalling
the wheel. A mismatch fails before provider transport starts.

For a Rust run, choose a new `--raw-root` and a separate report destination outside the
historical preflight directories. The date-level command takes `--plan-output` and
`--report-output`. The other two commands take `--output-root`. Use a volume that supports
hard links for the atomic report and receipt writes.

The report keeps its existing schema. A separate receipt, at the report path with the suffix
replaced by `.selector.json`, records the backend, selector ABI, binary hash, plan hash, report
hash, selection rule identifier and receipt hash. Keep the receipt with its matching report.
If receipt publication fails, a retry accepts the existing byte-identical report and writes its
matching receipt.

For the established Python preflight route, omit both selector flags and use the original
plan requirements. The optional sidecar can be removed from this virtual environment via
`uv pip uninstall --python $python mds650-contract-grid-native`. A historical
protocol uses its declared executable closure when reproduced.

## What the selection proof covers

Within a slot, eligibility fixes a set of candidates and comparison uses the
lexicographic key `(distance, midpoint_distance, expiry, strike, contract_id)`. When
scanning the list, replace the incumbent only for a smaller eligible key. After each step
the incumbent is a minimum among the eligible candidates seen so far. A permutation
preserves the eligible comparisons. If the minimum identifies a single candidate, both
orders select that candidate. Conflict checking and deduplication supply the distinct
identifiers that make the last coordinate resolve residual ties.

The [Lean Mathlib project](../formal/contract_selector) proves the minimum, empty slot and
permutation claims for computed ranking keys. The wheel workflow checks the
Python/Rust boundary empirically, including floating-point thresholds and errors.
