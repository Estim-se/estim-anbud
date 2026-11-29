"""Zero is no price, an unknown quantity is never one unit, and the verifier's reserved places match the report.

Synthetic catalog, no model, $0. Each test names its mutation.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _granskning_synth import CALC_POSTS, basis, catalog, flag

from anbud.granskning.catalog import Catalog, CatalogItem
from anbud.granskning.kronor import is_minor, price
from anbud.granskning.settings import CONFIG_DIR, Settings, load_settings

S = load_settings()


def _one(hourly_rate: float = 500.0, **figures: float | None) -> Catalog:
    item = CatalogItem(id="x", name="Armatur", **figures)
    return Catalog(name="estim-default", label="Syntetisk katalog", hourly_rate=hourly_rate, items=[item])


# --- zero is no price --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("unit_price", "hours"), [(0, 0), (0, None), (None, 0), (None, None)])
@pytest.mark.parametrize("kind", ["missing_post", "quantity_gap"])
def test_an_item_without_a_figure_above_zero_is_unpriced_never_0_kr(
    kind: str, unit_price: float | None, hours: float | None
) -> None:
    """Mutation: `if not item.unit_price and not item.hours:` -> the old `is None and … is None` check in unit_cost."""
    c = _one(unit_price=unit_price, hours=hours)
    assert c.unit_cost(c.items[0]) is None
    k = price(basis(kind=kind, catalog_id="x", quantity=4), c, {}, S)
    assert not k.priced and k.reason == "katalogposten saknar pris, eller katalogen saknar timpris"


@pytest.mark.parametrize(
    ("unit_price", "hours", "cost"), [(100, 0, 100), (100, None, 100), (0, 0.5, 250), (None, 0.5, 250), (100, 0.5, 350)]
)
def test_an_item_with_either_figure_above_zero_stays_priced(
    unit_price: float | None, hours: float | None, cost: float
) -> None:
    """Mutation: `not item.unit_price and not item.hours` -> `not item.unit_price or not item.hours` in unit_cost."""
    c = _one(unit_price=unit_price, hours=hours)
    assert c.unit_cost(c.items[0]) == cost
    assert price(basis(catalog_id="x", quantity=4), c, {}, S).point == 4 * cost


def test_hours_still_need_a_rate_and_a_price_alone_does_not() -> None:
    """Mutation: `if item.hours and self.hourly_rate <= 0:` -> `if self.hourly_rate <= 0:` in unit_cost."""
    with_hours, without = _one(0, unit_price=100, hours=0.5), _one(0, unit_price=100, hours=0)
    assert with_hours.unit_cost(with_hours.items[0]) is None and without.unit_cost(without.items[0]) == 100


def test_a_zero_item_still_lets_the_next_candidate_price() -> None:
    """Mutation: `if not item.unit_price and not item.hours:` -> the old `is None and … is None` check: 0 kr wins."""
    base = catalog()
    zero = CatalogItem(id="zero", name="Nollpost", unit_price=0, hours=0)
    c = base.model_copy(update={"items": [zero, *base.items]})
    by_name = price(basis(item="Vägguttag", catalog_id="zero", quantity=2), c, {}, S)
    assert by_name.priced and by_name.point == 2 * 350 and "Vägguttag" in by_name.label
    gap = basis(kind="quantity_gap", catalog_id="zero", post_ref="p", quantity=2)
    post = CALC_POSTS[0].model_copy(update={"id": "p", "quantity": None, "amount": None})
    by_post = price(gap, c, {"p": post}, S)
    assert by_post.priced and by_post.point == 2 * 350


# --- an unknown quantity -----------------------------------------------------------------------------------------


def test_a_missing_post_without_a_quantity_or_hours_is_unpriced_and_never_minor() -> None:
    """Mutation: a line `basis = basis.model_copy(update={"quantity": basis.quantity or 1})` above `unpriced =` in
    `_priced`: one unit's price."""
    for b in (basis(item="Vägguttag"), basis(item="Vägguttag", catalog_id="i2"), basis(item="Laddbox")):
        k = price(b, catalog(), {}, S)
        assert not k.priced and k.reason == "saknar mängd" and not is_minor(k, flag(), S)


def test_without_a_catalog_the_reason_is_still_the_missing_catalog() -> None:
    """Mutation: `"saknar mängd" if catalog is not None else NO_CATALOG` -> `"saknar mängd"`."""
    for b in (basis(item="Vägguttag"), basis(item="Vägguttag", quantity=2)):
        assert price(b, None, {}, S).reason == "ingen katalog"


def test_a_stated_quantity_of_one_stays_priced() -> None:
    """Mutation: `if basis.quantity is not None:` -> `if basis.quantity is not None and basis.quantity != 1:`."""
    k = price(basis(item="Vägguttag", quantity=1), catalog(), {}, S)
    assert k.priced and k.point == 350 and k.label.startswith("Saknad post: 1 st Vägguttag")


def test_with_only_hours_the_hours_are_priced_even_when_the_item_has_a_unit_price() -> None:
    """Mutation: `if basis.hours:` -> `if False:`."""
    k = price(basis(item="Vägguttag", hours=40), catalog(), {}, S)
    assert k.priced and k.point == 40 * 500 and k.label.startswith("Saknad post: 40 h arbete")
    no_rate = price(basis(item="Vägguttag", hours=40), catalog(hourly_rate=0), {}, S)
    assert not no_rate.priced and no_rate.reason == "katalogen saknar timpris"


def test_zero_hours_never_turn_an_unknown_quantity_into_0_kr() -> None:
    """Mutation: `if basis.hours:` -> `if basis.hours is not None:`."""
    k = price(basis(item="Vägguttag", hours=0), catalog(), {}, S)
    assert not k.priced and k.reason == "saknar mängd"


def test_a_quantity_still_comes_before_the_hours_and_the_hours_before_the_catalogs_reason() -> None:
    """Mutation: `unpriced = why` -> `raise`: the hours no longer price an item the catalog lacks."""
    both = price(basis(item="Vägguttag", quantity=3, hours=40), catalog(), {}, S)
    assert both.point == 3 * 350
    fallback = price(basis(item="Laddbox", quantity=3, hours=40), catalog(), {}, S)
    assert fallback.priced and fallback.point == 40 * 500
    neither = price(basis(item="Laddbox", quantity=3), catalog(), {}, S)
    assert not neither.priced and neither.reason == "posten finns inte i katalogen"


# --- the verifier's reserved places ------------------------------------------------------------------------------


def _without_the_slots_key(tmp_path: Path) -> Settings:
    for name in ("granskning.toml", "budgets.toml"):
        shutil.copy(CONFIG_DIR / name, tmp_path / name)
    text = (tmp_path / "granskning.toml").read_text(encoding="utf-8")
    kept = [line for line in text.splitlines() if not line.startswith("unpriced_slots")]
    assert len(kept) == len(text.splitlines()) - 1
    (tmp_path / "granskning.toml").write_text("\n".join(kept), encoding="utf-8")
    return load_settings(tmp_path)


def test_the_reserved_places_match_the_reports_unpriced_list_and_the_two_lists_fill_top_n(tmp_path: Path) -> None:
    """Mutations: 10 -> 7 in config/granskning.toml, in `Settings`, or in load_settings' default."""
    for s in (S, Settings(), _without_the_slots_key(tmp_path)):
        assert s.verifier_unpriced_slots == s.max_unpriced_shown == 10
        assert s.max_shown + s.max_unpriced_shown == s.verifier_top_n == 25
