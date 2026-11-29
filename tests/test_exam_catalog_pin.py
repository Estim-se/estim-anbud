"""The exam's catalog is pinned at its first attempt (audit 2's six checks). Every later quarantine copied the data
folder's catalogs over the variant roots' copies, so a frozen Kalkyl run would no longer rebuild at $0 on the catalog
it priced on, nor the old engine's matched settings stay as they were. Until the first attempt each invocation
refreshes the copies, before either split; from then on they are kept and a changed catalog is only counted.
Synthetic store, fake engines; no model call.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest
from test_exam import LOCAL_NOW, NOW, FakeEngines, register, tender_zip
from test_exam_total_one_split import OPEN, _store

from anbud.evals import exam

COSTS = {"granskning": 8.0, "kalkyl": 1.0, "baseline": 2.0}


def _catalog(data_root: Path, rate: float) -> bytes:
    catalog = {"name": "estim-default", "label": "x", "currency": "SEK", "hourly_rate": rate, "items": []}
    data = json.dumps(catalog).encode()
    (data_root / "catalogs" / "estim-default.json").write_bytes(data)
    return data


def _copies(data_root: Path) -> dict[tuple[str, str], bytes]:
    return {
        (kind, variant): (exam.variant_root("co-002", kind, variant) / "catalogs" / "estim-default.json").read_bytes()
        for kind in exam.ORDER
        for variant in exam.VARIANTS
    }


def _pass(at: int, paid: bool = False) -> list[str]:
    said: list[str] = []
    kwargs = {"paid": True, "budget_usd": 500.0} if paid else {}
    exam.run_both(
        "co-002", runner=FakeEngines(COSTS), now=NOW + timedelta(minutes=at), local_now=LOCAL_NOW, say=said.append,
        **kwargs,
    )  # fmt: skip
    return said


@pytest.fixture
def store(data_root: Path) -> Path:
    _store(data_root, OPEN)
    register(data_root)
    return data_root


def test_before_the_first_attempt_each_pass_refreshes_every_copy(store: Path) -> None:
    _pass(0)
    first = _catalog(store, 700.0)
    said = _pass(1)
    assert set(_copies(store).values()) == {first}  # both splits, both inputs
    assert not [x for x in said if x.startswith("warning:") and "catalog" in x]


def test_from_the_first_attempt_the_copies_are_pinned(store: Path) -> None:
    """Mutation: `refresh=not attempted` as `refresh=True` makes it fail."""
    priced_on = _catalog(store, 650.0)
    _pass(0, paid=True)
    _catalog(store, 900.0)
    said = _pass(1)
    assert set(_copies(store).values()) == {priced_on}
    assert [x for x in said if x.startswith("warning: 4 catalog copies differ")]


def test_a_catalog_added_after_the_pin_is_copied(store: Path) -> None:
    """A copy the variant roots lack changes no run that priced on another one."""
    _pass(0, paid=True)
    other = {"name": "other", "label": "y", "currency": "SEK", "hourly_rate": 1.0, "items": []}
    (store / "catalogs" / "other.json").write_text(json.dumps(other))
    _pass(1)
    for kind in exam.ORDER:
        for variant in exam.VARIANTS:
            assert (exam.variant_root("co-002", kind, variant) / "catalogs" / "other.json").is_file()


def test_both_splits_price_on_one_catalog(store: Path) -> None:
    """The refresh comes before either split: a catalog changed before the paid invocation reaches the held-out
    split too, though the prospective split's first attempt pins it. Mutation: pinning per split, in `run_exam`, after
    the prospective split's runs, makes it fail."""
    _pass(0)
    changed = _catalog(store, 720.0)
    _pass(1, paid=True)
    assert set(_copies(store).values()) == {changed}


def test_a_tender_quarantined_again_after_the_pin_keeps_the_pinned_copy(store: Path) -> None:
    """Quarantine copies only what a variant root lacks. Mutation: quarantine's copy with `refresh=True` makes it
    fail."""
    priced_on = _catalog(store, 650.0)
    _pass(0, paid=True)
    _catalog(store, 900.0)
    originals = store / "heldout" / "co-002" / "t-0002" / "originals"
    for old in originals.glob("*.zip"):
        old.unlink()
    data = tender_zip("2026-12-21 12:00")  # a new delivery of the tender: a different zip
    (originals / f"{hashlib.sha256(data).hexdigest()}.zip").write_bytes(data)
    _pass(1)
    assert set(_copies(store).values()) == {priced_on}
