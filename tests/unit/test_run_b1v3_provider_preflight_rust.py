"""Synthetic preflight through the real native wheel and provider pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
from importlib import import_module
from pathlib import Path

import httpx
import pytest
from scripts import run_date_level_pit_preflight_v2 as cli
from tests.unit.test_massive_contract_selection_rust import require_native_selector
from tests.unit.test_run_b1v3_provider_preflight_v2 import _handler, _plan

from mds650 import massive_contract_selection_v2 as selector_v2
from mds650.b1v3_provider_preflight_runner_v2 import (
    B1V3PreflightError,
    ProviderSecrets,
    execute_preflight,
    render_report,
    write_if_identical,
    write_preflight_report,
)
from mds650.b1v3_provider_preflight_v2 import canonical_json
from mds650.massive_contract_selection_v1 import select_contract_grid
from mds650.massive_contract_selection_v2 import rust_selector_binary_sha256

WINNER = "O:AAPL240920C00004000"
SECRETS = ProviderSecrets(fmp="fmp-secret", unusual_whales="uw-secret", massive="massive-secret")


def _competitive_transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    baseline = _handler(seen)

    def handle(request: httpx.Request) -> httpx.Response:
        response = baseline.handle_request(request)
        if (
            request.url.path == "/v3/reference/options/contracts"
            and request.url.params["expired"] == "false"
        ):
            candidates = response.json()["results"]
            earlier_expiry = {
                **candidates[0],
                "ticker": "O:AAPL240903C00004000",
                "expiration_date": "2024-09-03",
            }
            response = httpx.Response(
                200,
                request=request,
                json={"results": [earlier_expiry, *candidates]},
            )
        return response

    return httpx.MockTransport(handle)


@pytest.mark.e2e
def test_native_preflight_selects_same_winner_and_preserves_report(tmp_path: Path) -> None:
    require_native_selector()
    extension = import_module("mds650_contract_grid_native.mds650_contract_grid_native")
    select_native = extension.select_contract_grid
    python_code = select_contract_grid.__code__
    binary_sha256 = rust_selector_binary_sha256()
    assert binary_sha256 == sha256(Path(extension.__file__).read_bytes()).hexdigest()
    calls = []

    def observe(frame, event, arg):
        if event == "call" and frame.f_code is python_code:
            calls.append("python_call")
        if event in ("c_call", "c_return", "c_exception") and arg is select_native:
            calls.append(event)

    python_root = tmp_path / "python"
    rust_root = tmp_path / "rust"
    seen_python: list[httpx.Request] = []
    seen_rust: list[httpx.Request] = []
    old_profile = sys.getprofile()
    sys.setprofile(observe)
    try:
        python_report = execute_preflight(
            _plan(),
            secrets=SECRETS,
            raw_root=python_root,
            free_bytes=100 * 1024**3,
            transport=_competitive_transport(seen_python),
        )
        assert calls == ["python_call"]
        rust_report = execute_preflight(
            _plan(),
            secrets=SECRETS,
            raw_root=rust_root,
            free_bytes=100 * 1024**3,
            transport=_competitive_transport(seen_rust),
            selector_backend="rust",
            selector_binary_sha256=binary_sha256,
        )
    finally:
        sys.setprofile(old_profile)

    assert calls == ["python_call", "c_call", "c_return"]
    assert rust_report["status"] == "PASS_PROVIDER_PREFLIGHT_ASSUMPTION_BOUND"
    assert rust_report["records"]["massive"][0]["contract_id"] == WINNER
    assert rust_report["report_sha256"] == python_report["report_sha256"]
    assert render_report(rust_report) == render_report(python_report)
    assert [request.url for request in seen_rust] == [request.url for request in seen_python]
    assert [request.url.path for request in seen_rust[-2:]] == [
        f"/v3/reference/options/contracts/{WINNER}",
        f"/v3/quotes/{WINNER}",
    ]
    python_cache = {
        path.relative_to(python_root): path.read_bytes() for path in python_root.rglob("*.json")
    }
    rust_cache = {
        path.relative_to(rust_root): path.read_bytes() for path in rust_root.rglob("*.json")
    }
    assert len(python_cache) == len(seen_python) == 6
    assert rust_cache == python_cache

    python_output = tmp_path / "python-report.json"
    rust_output = tmp_path / "rust-report.json"
    assert write_preflight_report(python_output, python_report) == "CREATED"
    assert not python_output.with_suffix(".selector.json").exists()
    assert (
        write_preflight_report(rust_output, rust_report, selector_binary_sha256=binary_sha256)
        == "CREATED"
    )
    assert rust_output.read_bytes() == python_output.read_bytes() == render_report(rust_report)
    receipt_path = rust_output.with_suffix(".selector.json")
    receipt_bytes = receipt_path.read_bytes()
    receipt = json.loads(receipt_bytes)
    digest = receipt.pop("receipt_sha256")
    assert digest == sha256(canonical_json(receipt)).hexdigest()
    assert receipt == {
        "schema_version": "massive-contract-grid-selector-receipt-1",
        "backend": "rust",
        "selector_abi": extension.SELECTOR_ABI,
        "binary_sha256": binary_sha256,
        "plan_sha256": rust_report["plan_sha256"],
        "report_sha256": rust_report["report_sha256"],
        "contract_selection_rule_id": rust_report["contract_selection_rule_id"],
    }
    assert (
        write_preflight_report(rust_output, rust_report, selector_binary_sha256=binary_sha256)
        == "IDENTICAL"
    )
    with pytest.raises(B1V3PreflightError, match="B1V3_PREFLIGHT_REPORT_OUTPUT_CONFLICT"):
        write_preflight_report(rust_output, rust_report, selector_binary_sha256="0" * 64)
    assert rust_output.read_bytes() == render_report(rust_report)
    assert receipt_path.read_bytes() == receipt_bytes

    occupied = tmp_path / "occupied-report.json"
    occupied.write_bytes(b"first writer")
    with pytest.raises(B1V3PreflightError, match="B1V3_PREFLIGHT_REPORT_OUTPUT_CONFLICT"):
        write_preflight_report(occupied, rust_report, selector_binary_sha256=binary_sha256)
    assert occupied.read_bytes() == b"first writer"
    assert not occupied.with_suffix(".selector.json").exists()


@pytest.mark.parametrize(
    ("binary_sha256", "message"),
    [
        (None, "B1V3_PREFLIGHT_SELECTOR_RUST_SHA256_REQUIRED"),
        ("invalid", "B1V3_PREFLIGHT_SELECTOR_RUST_SHA256_REQUIRED"),
        ("0" * 64, "B1V3_PREFLIGHT_SELECTOR_RUST_SHA256_MISMATCH"),
    ],
)
def test_native_preflight_rejects_unbound_binary_before_provider_access(
    tmp_path: Path,
    binary_sha256: str | None,
    message: str,
) -> None:
    require_native_selector()

    def forbidden(_request: httpx.Request) -> httpx.Response:
        pytest.fail("A rejected selector identity reached the provider transport")

    with pytest.raises(B1V3PreflightError) as failure:
        execute_preflight(
            _plan(),
            secrets=SECRETS,
            raw_root=tmp_path,
            free_bytes=100 * 1024**3,
            transport=httpx.MockTransport(forbidden),
            selector_backend="rust",
            selector_binary_sha256=binary_sha256,
        )
    assert failure.value.args == (message,)
    assert list(tmp_path.iterdir()) == []


def test_native_preflight_fails_closed_when_extension_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_extension():
        raise selector_v2.RustSelectorError("SELECTOR_RUST_EXTENSION_UNAVAILABLE")

    def forbidden(_request: httpx.Request) -> httpx.Response:
        pytest.fail("A missing native selector reached the provider transport")

    monkeypatch.setattr(selector_v2, "_loaded_native", None)
    monkeypatch.setattr(selector_v2, "modules", {})
    monkeypatch.setattr(selector_v2, "_native_path", missing_extension)
    with pytest.raises(B1V3PreflightError) as failure:
        execute_preflight(
            _plan(),
            secrets=SECRETS,
            raw_root=tmp_path,
            free_bytes=100 * 1024**3,
            transport=httpx.MockTransport(forbidden),
            selector_backend="rust",
            selector_binary_sha256="0" * 64,
        )
    assert failure.value.args == ("B1V3_PREFLIGHT_SELECTOR_RUST_EXTENSION_UNAVAILABLE",)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.e2e
def test_native_preflight_cli_smoke_writes_identity_without_real_providers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    require_native_selector()
    binary_sha256 = rust_selector_binary_sha256()
    seen: list[httpx.Request] = []
    report_path = tmp_path / "report.json"
    monkeypatch.setattr(cli, "_build_full_plan", lambda _path: _plan())
    monkeypatch.setattr(cli, "_free_bytes_on_data_volume", lambda _path: 100 * 1024**3)
    monkeypatch.setattr(cli, "_secrets", lambda: SECRETS)
    monkeypatch.setattr(
        cli, "execute_preflight", partial(execute_preflight, transport=_competitive_transport(seen))
    )

    result = cli.main(
        [
            "--smoke",
            "--selector-backend",
            "rust",
            "--selector-binary-sha256",
            binary_sha256,
            "--plan-output",
            str(tmp_path / "plan.json"),
            "--report-output",
            str(report_path),
            "--raw-root",
            str(tmp_path / "synthetic-cache"),
        ]
    )

    assert result == 0, capsys.readouterr().out
    report = json.loads(report_path.read_bytes())
    assert report["records"]["massive"][0]["contract_id"] == WINNER
    receipt = json.loads(report_path.with_suffix(".selector.json").read_bytes())
    assert receipt["binary_sha256"] == binary_sha256
    assert receipt["report_sha256"] == report["report_sha256"]
    assert len(seen) == 6


def test_wrong_digest_is_rejected_before_native_import() -> None:
    require_native_selector()
    module = "mds650_contract_grid_native"
    command = f"""
import sys
from mds650.massive_contract_selection_v2 import RustSelectorError, bind_rust_contract_grid
try:
    bind_rust_contract_grid("0" * 64)
except RustSelectorError as error:
    assert str(error) == "SELECTOR_RUST_SHA256_MISMATCH"
else:
    raise AssertionError("accepted a foreign SHA-256")
assert not any(name == {module!r} or name.startswith({module + "."!r}) for name in sys.modules)
"""
    result = subprocess.run([sys.executable, "-B", "-c", command], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "entrypoint", ("smoke", "phase7", "market-control"),
)
def test_cli_rejects_historical_paths_for_rust(entrypoint: str, capsys) -> None:
    from scripts import (
        run_b1_independent_replication_provider_preflight as phase7,
    )
    from scripts import (
        run_b1_replication_market_control_preflight as market_control,
    )

    main, flag = {
        "smoke": (cli.main, "--smoke"),
        "phase7": (phase7.main, "--execute"),
        "market-control": (market_control.main, "--execute"),
    }[entrypoint]
    code = main([flag, "--selector-backend", "rust"])
    assert code == 2
    assert json.loads(capsys.readouterr().out)["code"] == (
        "B1V3_PREFLIGHT_SELECTOR_RUST_NEW_DESTINATION_REQUIRED"
    )


def test_immutable_report_concurrent_candidates_never_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "report.json"
    byte_options = [b"left", b"right"]

    def publish(content: bytes) -> str:
        try:
            return write_if_identical(path, content)
        except B1V3PreflightError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        states = list(pool.map(publish, byte_options))

    assert sorted(states) == ["B1V3_PREFLIGHT_REPORT_OUTPUT_CONFLICT", "CREATED"]
    assert path.read_bytes() == byte_options[states.index("CREATED")]
    assert list(tmp_path.iterdir()) == [path]
