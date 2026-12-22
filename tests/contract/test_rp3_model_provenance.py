"""The RP3 loader must approve all sealed bytes before parsing either model."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mds650.rp3 import frozen_forecasters as sut

FROZEN = Path(__file__).resolve().parents[2] / "artifacts" / "rp3" / "frozen"


def _unexpected_parser(_data: bytes) -> None:
    pytest.fail("a model was parsed before the complete pair was verified")


def test_seal_requires_an_independent_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sut, "read_verified_model", _unexpected_parser)
    with pytest.raises(ValueError, match="RP3_FROZEN_MANIFEST_UNTRUSTED"):
        sut.load_frozen(FROZEN, expected_manifest_sha256="0" * 64)


def test_missing_second_file_stops_before_first_parse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(sut, "read_verified_model", _unexpected_parser)
    for filename in (sut.MANIFEST_NAME, sut._MODEL_FILES[sut.BASE_MODEL]):
        (tmp_path / filename).write_bytes((FROZEN / filename).read_bytes())
    with pytest.raises(FileNotFoundError):
        sut.load_frozen(tmp_path)


def test_model_layout_must_match_the_sealed_pair(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sut, "read_verified_model", _unexpected_parser)
    monkeypatch.setitem(sut._MODEL_FILES, sut.BASE_MODEL, "different-filename.txt")
    with pytest.raises(ValueError, match="RP3_FROZEN_MODEL_LAYOUT_MISMATCH"):
        sut.load_frozen(FROZEN)


def test_exact_verified_bytes_are_parsed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = json.loads((FROZEN / sut.MANIFEST_NAME).read_bytes())["models"]
    parsed: list[str] = []
    reads: list[str] = []
    original_open = Path.open

    def capture(data: bytes) -> object:
        parsed.append(hashlib.sha256(data).hexdigest())
        return object()

    def track(path: Path, *args: object, **kwargs: object) -> object:
        if path.parent == FROZEN and path.suffix == ".txt":
            reads.append(path.name)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(sut, "read_verified_model", capture)
    monkeypatch.setattr(Path, "open", track)
    sut.load_frozen(FROZEN)
    assert sorted(parsed) == sorted(model["sha256"] for model in expected.values())
    assert sorted(reads) == sorted(model["file"] for model in expected.values())


def test_oversized_manifest_stops_before_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sut, "read_verified_model", _unexpected_parser)
    (tmp_path / sut.MANIFEST_NAME).write_bytes(b" " * (1024 * 1024 + 1))
    with pytest.raises(ValueError, match="RP3_FROZEN_INPUT_TOO_LARGE"):
        sut.load_frozen(tmp_path)
