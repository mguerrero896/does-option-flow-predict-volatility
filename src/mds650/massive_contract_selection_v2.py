"""Optional native execution of the stable Massive contract grid rule."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from hashlib import file_digest
from importlib import import_module
from importlib.machinery import ExtensionFileLoader, PathFinder
from pathlib import Path
from re import fullmatch
from sys import modules
from threading import Lock
from typing import Final, Protocol, cast

from mds650.massive_contract_selection_v1 import (
    HistoricalOptionContract,
    MassiveContractSelectionError,
    SelectedContract,
    select_contract_grid,
)

SELECTOR_ABI: Final = 1
_NATIVE_PACKAGE: Final = "mds650_contract_grid_native"
_NATIVE_MODULE: Final = f"{_NATIVE_PACKAGE}.{_NATIVE_PACKAGE}"


class RustSelectorError(MassiveContractSelectionError):
    """The requested Rust backend is unavailable or cannot execute the batch."""


class ContractGridSelector(Protocol):
    """Selector used by the provider preflight after resolving its backend."""

    def __call__(
        self,
        candidates: Iterable[HistoricalOptionContract],
        *,
        asset: str,
        as_of: date,
        spot: float,
    ) -> tuple[SelectedContract, ...]: ...


class _NativeSelector(Protocol):
    def __call__(
        self,
        candidates: Iterable[HistoricalOptionContract],
        asset: str,
        as_of: date,
        spot: float,
        candidate_type: type[HistoricalOptionContract],
        selected_type: type[SelectedContract],
        error_type: type[MassiveContractSelectionError],
        /,
    ) -> tuple[SelectedContract, ...] | None: ...


_load_lock = Lock()
_loaded_native: tuple[_NativeSelector, str] | None = None


def _native_path() -> Path:
    # Resolve the binary before importing the generated package, whose
    # __init__ imports the extension.
    package = PathFinder.find_spec(_NATIVE_PACKAGE)
    if package is None or package.submodule_search_locations is None:
        raise RustSelectorError("SELECTOR_RUST_EXTENSION_UNAVAILABLE")
    spec = PathFinder.find_spec(_NATIVE_MODULE, package.submodule_search_locations)
    if spec is None:
        raise RustSelectorError("SELECTOR_RUST_EXTENSION_UNAVAILABLE")
    if not isinstance(spec.loader, ExtensionFileLoader) or spec.origin is None:
        raise RustSelectorError("SELECTOR_RUST_ABI_INVALID")
    return Path(spec.origin)


def _load_native(expected_sha256: str | None = None) -> tuple[_NativeSelector, str]:
    global _loaded_native
    with _load_lock:
        if _loaded_native is not None:
            # Use the identity of the loaded code even if a later install
            # replaces the on-disk file on POSIX.
            if expected_sha256 is not None and expected_sha256 != _loaded_native[1]:
                raise RustSelectorError("SELECTOR_RUST_SHA256_MISMATCH")
            return _loaded_native

        if _NATIVE_MODULE in modules or _NATIVE_PACKAGE in modules:
            raise RustSelectorError("SELECTOR_RUST_EXTENSION_PRELOADED")
        path = _native_path()
        digest = _binary_sha256(path)
        if expected_sha256 is not None and expected_sha256 != digest:
            raise RustSelectorError("SELECTOR_RUST_SHA256_MISMATCH")
        try:
            module = import_module(_NATIVE_MODULE)
        except (ImportError, OSError) as exc:
            raise RustSelectorError("SELECTOR_RUST_EXTENSION_UNAVAILABLE") from exc
        spec = module.__spec__
        selector = getattr(module, "select_contract_grid", None)
        if (
            spec is None
            or spec.origin is None
            or Path(spec.origin) != path
            or getattr(module, "SELECTOR_ABI", None) != SELECTOR_ABI
            or not callable(selector)
        ):
            raise RustSelectorError("SELECTOR_RUST_ABI_INVALID")
        if _binary_sha256(path) != digest:
            raise RustSelectorError("SELECTOR_RUST_BINARY_CHANGED")
        _loaded_native = (cast(_NativeSelector, selector), digest)
        return _loaded_native


def _binary_sha256(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return file_digest(file, "sha256").hexdigest()
    except OSError as exc:
        raise RustSelectorError("SELECTOR_RUST_BINARY_UNREADABLE") from exc


def rust_selector_binary_sha256() -> str:
    """Return the SHA-256 of the loaded native extension."""
    _, digest = _load_native()
    return digest


def _select_native(
    native: _NativeSelector,
    candidates: Iterable[HistoricalOptionContract],
    *,
    asset: str,
    as_of: date,
    spot: float,
) -> tuple[SelectedContract, ...] | None:
    return native(
        candidates, asset, as_of, spot,
        HistoricalOptionContract, SelectedContract, MassiveContractSelectionError,
    )


def select_contract_grid_rust(
    candidates: Iterable[HistoricalOptionContract],
    *,
    asset: str,
    as_of: date,
    spot: float,
) -> tuple[SelectedContract, ...]:
    """Use Rust for ordinary batches and preserve Python semantics for custom inputs."""
    native, _ = _load_native()
    result = _select_native(native, candidates, asset=asset, as_of=as_of, spot=spot)
    if result is None:
        return select_contract_grid(candidates, asset=asset, as_of=as_of, spot=spot)
    return result


def bind_rust_contract_grid(expected_sha256: str | None) -> ContractGridSelector:
    """Bind one SHA-verified native selector for a provider preflight."""
    if expected_sha256 is None or fullmatch("[0-9a-f]{64}", expected_sha256) is None:
        raise RustSelectorError("SELECTOR_RUST_SHA256_REQUIRED")
    native, _ = _load_native(expected_sha256)

    def select(
        candidates: Iterable[HistoricalOptionContract],
        *,
        asset: str,
        as_of: date,
        spot: float,
    ) -> tuple[SelectedContract, ...]:
        result = _select_native(native, candidates, asset=asset, as_of=as_of, spot=spot)
        if result is None:
            raise RustSelectorError("SELECTOR_RUST_BATCH_UNSUPPORTED")
        return result

    return select
