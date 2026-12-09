"""Contract parity at the boundary of the optional native selector."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from fractions import Fraction
from importlib.util import find_spec
from math import inf, nextafter, ulp
from os import environ
from sys import float_info

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mds650.massive_contract_selection_v1 import (
    MAX_ABSOLUTE_MONEYNESS_DISTANCE,
    TARGET_MONEYNESS,
    HistoricalOptionContract,
    MassiveContractSelectionError,
    SelectedContract,
    select_contract_grid,
)
from mds650.massive_contract_selection_v2 import (
    rust_selector_binary_sha256,
    select_contract_grid_rust,
)

ASSET = "AAPL"
AS_OF = date(2025, 1, 2)


def require_native_selector() -> None:
    """Treat a missing optional wheel as a failure when native CI is requested."""
    if find_spec("mds650_contract_grid_native") is None:
        if environ.get("MDS650_REQUIRE_NATIVE_SELECTOR") == "1":
            pytest.fail("The native selector wheel is required")
        pytest.skip("The optional native selector wheel is not installed")
    rust_selector_binary_sha256()


@pytest.fixture(scope="module", autouse=True)
def _native_selector_available() -> None:
    require_native_selector()


def _row(
    name: str,
    dte: int = 45,
    strike: float = 100.0,
    option: str = "call",
    *,
    asset: str = ASSET,
    as_of: date = AS_OF,
) -> HistoricalOptionContract:
    return HistoricalOptionContract(f"O:{name}", asset, as_of + timedelta(days=dte), strike, option)


def _signature(grid: tuple[SelectedContract, ...]) -> tuple:
    assert type(grid) is tuple
    return tuple(
        (
            type(row),
            tuple(
                (type(value), value.hex() if type(value) is float else value)
                for value in (
                    row.contract_id,
                    row.bucket,
                    row.target_moneyness,
                    row.option_type,
                    row.expiry,
                    row.strike,
                    row.dte,
                    row.moneyness,
                )
            ),
        )
        for row in grid
    )


def _compare(
    candidates: tuple[HistoricalOptionContract, ...] | list[HistoricalOptionContract],
    *,
    as_of: date = AS_OF,
    spot: float = 100.0,
) -> tuple[SelectedContract, ...]:
    request = dict(asset=ASSET, as_of=as_of, spot=spot)
    expected = select_contract_grid(candidates, **request)
    actual = select_contract_grid_rust(candidates, **request)
    assert _signature(actual) == _signature(expected)
    return actual


@pytest.mark.parametrize(
    ("dte", "bucket"),
    [
        (-1, None),
        (6, None),
        (7, "short"),
        (21, "short"),
        (22, None),
        (29, None),
        (30, "medium"),
        (60, "medium"),
        (61, None),
        (89, None),
        (90, "long"),
        (180, "long"),
        (181, None),
    ],
)
def test_native_classifies_inclusive_dte_boundaries(dte: int, bucket: str | None) -> None:
    grid = _compare((_row("EDGE", dte),))
    assert {row.bucket for row in grid} == ({bucket} if bucket is not None else set())


def test_native_returns_ordered_populated_slots_with_exact_types() -> None:
    rows = (
        _row("LONG-PUT", 180, option="put"),
        _row("SHORT-PUT", 7, option="put"),
        _row("MEDIUM-CALL", 30, 95),
        _row("OTHER", 14, asset="OTHER"),
        _row("SHORT-CALL", 21),
        _row("SHORT-CALL", 21, 100),
    )
    grid = _compare(rows)
    assert [(row.bucket, row.target_moneyness, row.option_type) for row in grid] == [
        ("short", target, option) for target in (0.975, 1.0, 1.025) for option in ("call", "put")
    ] + [("medium", target, "call") for target in (0.95, 0.975)] + [
        ("long", target, "put") for target in (0.975, 1.0, 1.025)
    ]


@pytest.mark.parametrize(
    ("rows", "winner"),
    [
        ((_row("A", 45, 101), _row("Z", 31)), "O:Z"),
        ((_row("A", 31), _row("Z", 45)), "O:Z"),
        ((_row("A", 46), _row("Z", 44)), "O:Z"),
        ((_row("A", 45, 103.125), _row("Z", 45, 96.875)), "O:Z"),
        ((_row("Z"), _row("A")), "O:A"),
        ((_row("\U00010000"), _row("\ue000")), "O:\ue000"),
        ((_row("\ud800"), _row("\ue000")), "O:\ud800"),
    ],
    ids=["distance", "midpoint", "expiry", "strike", "id", "unicode", "surrogate"],
)
def test_native_lexicographic_ties_use_the_documented_precedence(
    rows: tuple[HistoricalOptionContract, ...],
    winner: str,
) -> None:
    for batch in (rows, rows[::-1]):
        assert [row.contract_id for row in _compare(batch) if row.target_moneyness == 1.0] == [
            winner
        ]


@pytest.mark.parametrize("target", TARGET_MONEYNESS)
@pytest.mark.parametrize("edge", (-1, 1))
@pytest.mark.parametrize("spot", (1.0, 137.31))
def test_native_moneyness_around_the_binary64_cutoff(target: float, edge: int, spot: float) -> None:
    center = (target + edge * MAX_ABSOLUTE_MONEYNESS_DISTANCE) * spot
    strikes = [center]
    for direction in (-inf, inf):
        neighbor = center
        for _ in range(4):
            neighbor = nextafter(neighbor, direction)
            strikes.append(neighbor)

    observed = set()
    for strike in strikes:
        # Round the rational division before subtracting the binary target.
        moneyness = float(Fraction(strike) / Fraction(spot))
        distance = float(abs(Fraction(moneyness) - Fraction(target)))
        eligible = distance <= MAX_ABSOLUTE_MONEYNESS_DISTANCE
        observed.add(eligible)
        grid = _compare((_row("EDGE", strike=strike),), spot=spot)
        slot = [row.moneyness.hex() for row in grid if row.target_moneyness == target]
        assert slot == ([moneyness.hex()] if eligible else [])
    assert observed == {False, True}


def test_native_finite_inputs_can_overflow_or_underflow_the_ratio() -> None:
    tiny = ulp(0.0)
    huge = float_info.max
    for spot, filtered_strike in ((tiny, huge), (huge, tiny)):
        candidates = (_row("FILTERED", strike=filtered_strike), _row("ELIGIBLE", strike=spot))
        assert {row.contract_id for row in _compare(candidates, spot=spot)} == {"O:ELIGIBLE"}


@pytest.mark.parametrize("as_of", (date.min, date(1582, 10, 4), date.max - timedelta(days=180)))
def test_native_calendar_agrees_across_python_date_range(as_of: date) -> None:
    rows = (_row("DATE", 180, as_of=as_of),)
    assert {row.expiry for row in _compare(rows, as_of=as_of)} == {rows[0].expiry}


@pytest.mark.parametrize(
    "override",
    [
        {"asset": "aapl"},
        {"asset": ""},
        {"asset": None},
        {"as_of": datetime(2025, 1, 2)},
        {"as_of": "2025-01-02"},
        {"spot": True},
        {"spot": 0},
        {"spot": -1.0},
        {"spot": inf},
        {"spot": float("nan")},
        {"spot": "100"},
    ],
)
def test_native_validates_request_before_consuming_input(override: dict) -> None:
    def candidates():
        pytest.fail("Invalid request consumed the candidate iterator")
        yield _row("UNREACHABLE")

    for selector in (select_contract_grid, select_contract_grid_rust):
        request = dict(asset=ASSET, as_of=AS_OF, spot=100.0) | override
        with pytest.raises(MassiveContractSelectionError) as failure:
            selector(candidates(), **request)
        assert failure.value.args == ("MASSIVE_CONTRACT_SELECTION_INPUT_INVALID",)
        with pytest.raises(MassiveContractSelectionError) as canonical_failure:
            selector((_row("IGNORED"),), **request)
        assert canonical_failure.value.args == failure.value.args


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ((_row("DUP", 2), _row("DUP", 2, asset="OTHER")), "MASSIVE_CONTRACT_ID_CONFLICT"),
        (
            (_row("DUP", strike=2**53), _row("DUP", strike=2**53 + 1)),
            "MASSIVE_CONTRACT_ID_CONFLICT",
        ),
        ((_row("DUP"), _row("DUP", option="put"), object()), "MASSIVE_CONTRACT_ID_CONFLICT"),
        ((object(), _row("DUP"), _row("DUP", option="put")), "MASSIVE_CONTRACT_CANDIDATE_INVALID"),
    ],
)
def test_native_detects_conflicts_before_filtering(rows: tuple, message: str) -> None:
    for selector in (select_contract_grid, select_contract_grid_rust):
        with pytest.raises(MassiveContractSelectionError) as failure:
            selector(rows, asset=ASSET, as_of=AS_OF, spot=100.0)
        assert failure.value.args == (message,)


def test_native_preserves_fallback_iterators_numeric_types_and_native_errors() -> None:
    class CustomStrike(float):
        def __float__(self) -> float:
            return 100.0

    def failing_iterator():
        yield _row("OK")
        raise LookupError("synthetic iterator failure")

    rows = (_row("CUSTOM", strike=CustomStrike(300.0)), _row("ORDINARY", strike=101))
    _compare(rows)
    for selector in (select_contract_grid, select_contract_grid_rust):
        with pytest.raises(LookupError, match="synthetic iterator failure"):
            selector(failing_iterator(), asset=ASSET, as_of=AS_OF, spot=100.0)
        with pytest.raises(OverflowError, match="int too large to convert to float"):
            selector(rows, asset=ASSET, as_of=AS_OF, spot=10**1000)


@settings(max_examples=120, derandomize=True, deadline=None)
@given(
    specs=st.lists(
        st.tuples(
            st.integers(-5, 190),
            st.integers(8500, 11500),
            st.sampled_from(("call", "put")),
            st.sampled_from((ASSET, "OTHER")),
        ),
        max_size=80,
    ),
    spot=st.sampled_from((1e-120, 1.0, 137.31, 1e120)),
)
def test_native_matches_python_under_permutation_and_duplicates(
    specs: list[tuple[int, int, str, str]],
    spot: float,
) -> None:
    rows = tuple(
        _row(str(index), dte, spot * (strike / 10000), option, asset=asset)
        for index, (dte, strike, option, asset) in enumerate(specs)
    )
    actual = _compare(rows + rows[:2], spot=spot)
    assert _signature(_compare(list(reversed(rows + rows[:2])), spot=spot)) == _signature(actual)
