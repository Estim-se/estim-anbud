"""What replaces a recipe quantity, what is counted once, and what counts as a price. Invented data, no model, $0.

Every text, id, count and price here is invented; the recipe figures are test values. Each test names its mutation.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from kalkyl_synthetic import cite, obj, req

from anbud.granskning.catalog import Catalog, CatalogItem
from anbud.kalkyl.price import OVERLAP_NOTE, Post, build_posts, count_objects, price_posts, totals_of
from anbud.kalkyl.recipe import Recipe, RecipeItem, bind
from anbud.kalkyl.records import QuantityRecord, VerifiedRecord

SOCKET, CEILING = "uttag", "takuttag"
RECIPE = Recipe(
    name="test-recipe",
    label="testrecept",
    source="invented test values",
    items=[
        RecipeItem(room="bedroom", item="Vägguttag", catalog_id=SOCKET, count=3),
        RecipeItem(room="living_room", item="Vägguttag", catalog_id=SOCKET, count=5),
        RecipeItem(room="living_room", item="Takuttag", catalog_id=CEILING, count=2),
    ],
)
REPEATED = "räknas en gång"
REPLACES = "Ersätter receptets mängd: "
COVERED = "täcks helt av angivna krav"


def _catalog(hourly_rate: float = 500, **figures: Any) -> Catalog:
    items = [
        CatalogItem(id=SOCKET, name="Vägguttag", **({"unit_price": 100, "hours": 0.5} | figures)),
        CatalogItem(id=CEILING, name="Takuttag", unit_price=50, hours=0.25),
        CatalogItem(id="stege", name="Kabelstege", unit="m", unit_price=10, hours=0.1),
    ]
    return Catalog(name="synthetic", label="Syntetisk", hourly_rate=hourly_rate, items=items)


def _apartment(n: int) -> dict:
    """An apartment with one living room and two bedrooms."""
    return obj("apartment", "list_row", [cite(f"list-{n}", "3")], contains=[{"object_kind": "room", "quantity": 3}])


def _whole(block: str = "whole", **kw: Any) -> dict:
    cites = [cite(block, "komplett")]
    return req("Komplett", "per_object", "st", cites, per_object="apartment", complete_installation=True, **kw)


def _item(block: str, src: str = "stated", what: str = "Uttag", catalog_id: str = SOCKET, **kw: Any) -> dict:
    return req(what, src, "st", [cite(block, "uttag")], catalog_id=catalog_id, **kw)


def _posts(*records: dict, catalog: Catalog | None = None) -> list[Post]:
    """Posts over two apartments: two living rooms and four bedrooms, so the recipe gives 12 sockets in bedrooms, 10
    in living rooms and 4 ceiling outlets."""
    catalog = catalog or _catalog()
    verified = []
    for n, raw in enumerate([_apartment(1), _apartment(2), *records], 1):
        r = QuantityRecord.model_validate(raw)
        ids = [c.block_id for c in r.citations]
        verified.append(VerifiedRecord(id=f"r{n}", chunk_id="c", record=r, level="exact", block_ids=ids))
    bound = bind(RECIPE, catalog)
    posts = build_posts(verified, count_objects(verified, bound), catalog, bound)
    price_posts(posts, catalog)
    return posts


def _recipe_quantities(posts: list[Post]) -> dict[tuple[str | None, str | None], Decimal | None]:
    return {(p.catalog_id, p.lines[0].per): p.quantity for p in posts if p.mapped_by == "recept"}


def _having(post: Post, text: str) -> list[str]:
    return [n for n in post.notes if text in n]


FULL_RECIPE = {(SOCKET, "bedroom"): 12, (SOCKET, "living_room"): 10, (CEILING, "living_room"): 4}


# --- what replaces a recipe quantity -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "record",
    [
        _item("req", quantity=7, location="förråd"),
        _item("req", "missing"),
        _item("req", "lump_sum"),
        _item("req", "lump_sum", location="förråd"),
    ],
    ids=["located", "missing", "lump-sum", "located-lump-sum"],
)
def test_a_located_missing_or_lump_sum_requirement_replaces_nothing_and_both_posts_say_to_check(record: dict) -> None:
    """Mutation: in `_replaces_in`, `return None` -> `return "*"`: the sockets leave every room."""
    posts = _posts(_whole(), record)
    assert _recipe_quantities(posts) == FULL_RECIPE
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert _having(own, OVERLAP_NOTE) == [f"{OVERLAP_NOTE}: receptet räknar också posten i sovrum, vardagsrum"]
    for p in posts:
        if p.mapped_by == "recept":
            wanted = [f"{OVERLAP_NOTE}: posten anges också för sig i block req"] if p.catalog_id == SOCKET else []
            assert _having(p, OVERLAP_NOTE) == wanted  # the ceiling outlets can't overlap
    assert not any(_having(p, REPLACES) or _having(p, COVERED) for p in posts)


def test_located_requirements_for_every_recipe_item_leave_the_whole_recipe() -> None:
    """Mutation: in `_replaces_in`, `and not _norm(r.location)` dropped: no recipe post is left."""
    posts = _posts(
        _whole(),
        _item("a", quantity=2, location="förråd"),
        _item("b", what="Tak", catalog_id=CEILING, quantity=1, location="förråd"),
    )
    assert _recipe_quantities(posts) == FULL_RECIPE


def test_many_located_requirements_give_each_recipe_post_one_note_with_their_blocks() -> None:
    """Mutation: in `_note_overlaps`, `for ln in lines for b in` -> `for ln in lines[:1] for b in`: b is missing."""
    posts = _posts(_whole(), _item("a", quantity=2, location="förråd"), _item("b", quantity=3, location="källare"))
    bedroom = next(p for p in posts if p.mapped_by == "recept" and p.lines[0].per == "bedroom")
    assert _having(bedroom, OVERLAP_NOTE) == [f"{OVERLAP_NOTE}: posten anges också för sig i block a, b"]


@pytest.mark.parametrize("first", ["whole", "requirement"])
def test_a_stated_quantity_without_a_location_replaces_its_item_in_every_room_and_says_what(first: str) -> None:
    """Mutation: the `own[rid].recipe_notes.append(f"Ersätter …` line deleted: no note says what was replaced."""
    records = [_whole(), _item("req", quantity=20)]
    posts = _posts(*(records if first == "whole" else reversed(records)))
    assert _recipe_quantities(posts) == {(CEILING, "living_room"): 4}  # another item isn't touched
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert own.quantity == 20 and own.status == "Prissatt"
    assert _having(own, REPLACES) == [f"{REPLACES}sovrum 12 st; vardagsrum 10 st"]
    assert not any(_having(p, OVERLAP_NOTE) or _having(p, COVERED) for p in posts)


def test_nothing_overlaps_once_another_requirement_replaced_the_item() -> None:
    """Mutation: in `build_posts`, `if not by:` -> `if True:`: the replaced sockets come back, with overlap notes."""
    posts = _posts(_whole(), _item("a", quantity=20), _item("b", quantity=2, location="förråd"))
    assert _recipe_quantities(posts) == {(CEILING, "living_room"): 4}
    assert not any(_having(p, OVERLAP_NOTE) for p in posts)


def test_a_requirement_for_a_room_type_still_replaces_its_item_in_that_room_type_only() -> None:
    """Mutation: in `_replacing`, `explicit.get((c.room, c.item.id), [])` -> `[]`: the bedrooms' recipe line joins the
    requirement's post."""
    per = _item("req", "per_object", quantity=2, per_object="bedroom", location="plan 2")
    per["citations"] = [cite("req", "2 uttag per sovrum")]
    posts = _posts(_whole(), per)
    assert _recipe_quantities(posts) == {(SOCKET, "living_room"): 10, (CEILING, "living_room"): 4}
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert own.quantity == 8 and _having(own, REPLACES) == [f"{REPLACES}sovrum 12 st"]
    assert not any(_having(p, OVERLAP_NOTE) for p in posts)


def test_a_requirement_per_apartment_still_replaces_no_room_and_adds_no_note() -> None:
    """Unchanged on purpose: both are counted. Mutation: in `_replaces_in`, `return r.per_object` -> `return "*"`."""
    per = _item("req", "per_object", quantity=2, per_object="apartment")
    per["citations"] = [cite("req", "2 uttag per lägenhet")]
    posts = _posts(_whole(), per)
    assert _recipe_quantities(posts) == FULL_RECIPE
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert own.quantity == 4 and not own.notes


def test_a_fully_covered_passage_leaves_a_note_on_every_post_that_covers_it() -> None:
    """Mutation: `covered[rid].append(", ".join(v.block_ids))` -> `pass`: the passage disappears without a trace."""
    posts = _posts(_whole("p1"), _item("a", quantity=20), _item("b", what="Tak", catalog_id=CEILING, quantity=6))
    assert sorted(p.name for p in posts) == ["Tak", "Uttag"]  # no recipe post, and none missing its quantity
    for p in posts:
        assert _having(p, COVERED) == [f"Komplett installation (p1) {COVERED}, inget ur receptet"]
        assert len(_having(p, REPLACES)) == 1


@pytest.mark.parametrize("scope", ["option", "excluded", "other_trade"])
def test_a_passage_outside_the_contract_gets_no_overlap_note(scope: str) -> None:
    """Mutation: in `_note_overlaps`, `and m.record.record.scope in IN_CONTRACT` dropped."""
    posts = _posts(_whole(scope=scope), _item("req", "lump_sum"))
    assert _recipe_quantities(posts) == FULL_RECIPE
    assert not any(_having(p, OVERLAP_NOTE) for p in posts)


# --- equal quantities counted once -------------------------------------------------------------------------------


def test_equal_quantities_from_different_blocks_count_once_and_name_the_blocks() -> None:
    """Mutation: in `_repeated_in`, `return list(dict.fromkeys(…))` -> `return []`: no note."""
    (post,) = _posts(_item("a", quantity=24), _item("b", quantity=24))
    assert post.quantity == 24 and post.total == 24 * (100 + Decimal("0.5") * 500)
    assert post.notes == [f"Samma mängd (24) finns i flera block och {REPEATED}: a, b"]


def test_the_note_names_the_location() -> None:
    """Mutation: `Samma mängd{where}` -> `Samma mängd` in `_post_quantity`."""
    (post,) = _posts(*[_item(b, quantity=24, location="Källare") for b in ("a", "b")], _item("c", quantity=5))
    assert post.quantity == 29
    assert post.notes == [f"Samma mängd (Källare) (24) finns i flera block och {REPEATED}: a, b"]


@pytest.mark.parametrize(
    ("records", "quantity"),
    [
        ([_item("a", quantity=24), _item("a", quantity=24)], 24),
        ([_item("a", quantity=24, location="plan 1"), _item("b", quantity=24, location="plan 2")], 48),
        ([_item("a", quantity=24), _item("b", quantity=24, additive=True)], 48),
        ([_item("a", quantity=24), _item("b", quantity=30), _item("c", quantity=30)], 24),
    ],
    ids=["same-block", "two-locations", "additive", "repeat-not-used"],
)
def test_nothing_is_noted_when_no_equal_quantity_from_another_block_is_dropped(
    records: list[dict], quantity: int
) -> None:
    """Mutations in `_repeated_in`, one per case it decides: `< 2` -> `< 1` (same block); `and not
    ln.record.record.additive` dropped (additive); `ln.quantity == quantity and` dropped (a repeat that isn't used)."""
    (post,) = _posts(*records)
    assert post.quantity == quantity and not _having(post, REPEATED)


def test_a_conflict_and_a_repeat_of_the_quantity_used_are_both_noted() -> None:
    """Mutation: `if base and (blocks :=` -> `elif base and (blocks :=`: the conflict hides the repeat."""
    (post,) = _posts(_item("a", quantity=24), _item("b", quantity=24), _item("c", quantity=30))
    assert post.quantity == 24 and len(_having(post, "Konflikt")) == 1
    assert _having(post, REPEATED) == [f"Samma mängd (24) finns i flera block och {REPEATED}: a, b"]


def test_two_complete_installation_passages_count_the_recipe_once_without_a_repeat_note() -> None:
    """Mutation: in `_repeated_in`, `and not ln.record.record.complete_installation` dropped."""
    posts = _posts(_whole("p1"), _whole("p2"))
    assert _recipe_quantities(posts) == FULL_RECIPE
    assert not any(_having(p, REPEATED) for p in posts)


# --- zero is no price --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("price", "hours"), [(0, 0), (0, None), (None, 0), (None, None)])
def test_an_item_without_a_figure_above_zero_is_missing_its_price_never_0_kr(
    price: float | None, hours: float | None
) -> None:
    """Mutation: `if not item.unit_price and not item.hours:` -> the old `is None and … is None` check."""
    posts = _posts(_item("a", quantity=4), catalog=_catalog(unit_price=price, hours=hours))
    (post,) = posts
    assert post.status == "Saknar pris" and post.total is None
    assert "katalogposten saknar pris och tid" in post.notes
    assert (totals_of(posts).missing_price, totals_of(posts).priced) == (1, 0)


@pytest.mark.parametrize(
    ("price", "hours", "total"), [(10, 0, 40), (10, None, 40), (0, 0.5, 1000), (None, 0.5, 1000), (10, 0.5, 1040)]
)
def test_an_item_with_either_figure_above_zero_stays_priced(
    price: float | None, hours: float | None, total: int
) -> None:
    """Mutation: `not item.unit_price and not item.hours` -> `not item.unit_price or not item.hours`."""
    (post,) = _posts(_item("a", quantity=4), catalog=_catalog(unit_price=price, hours=hours))
    assert post.status == "Prissatt" and post.total == total


def test_hours_still_need_a_rate_and_a_price_alone_does_not() -> None:
    """Mutation: `if item.hours and catalog.hourly_rate <= 0:` -> `if catalog.hourly_rate <= 0:`."""
    (hours,) = _posts(_item("a", quantity=4), catalog=_catalog(hourly_rate=0))
    assert hours.status == "Saknar pris" and "katalogen saknar timpris" in hours.notes
    (material,) = _posts(_item("a", quantity=4), catalog=_catalog(hourly_rate=0, hours=0))
    assert material.status == "Prissatt" and material.total == 400
