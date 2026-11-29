"""What replaces a recipe quantity, what is counted once, and what counts as a price. Invented data, no model, $0.

Every text, id, count and price here is invented; the recipe figures are test values. Each test names its mutation.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from kalkyl_synthetic import cite, obj, req

from anbud.granskning.catalog import Catalog, CatalogItem
from anbud.kalkyl.price import ASSUMED_NOTE, OVERLAP_NOTE, Post, build_posts, count_objects, price_posts, totals_of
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


def _per(kind: str, quantity: int | None = 2, **kw: Any) -> dict:
    """A requirement per object; with a quantity, its quote writes it."""
    record = _item("req", "per_object", per_object=kind, **({"quantity": quantity} if quantity else {}), **kw)
    record["citations"] = [cite("req", f"{quantity} uttag" if quantity else "extra uttag")]
    return record


def _sockets(posts: list[Post]) -> Decimal:
    return sum((p.quantity or Decimal(0) for p in posts if p.catalog_id == SOCKET), Decimal(0))


@pytest.mark.parametrize(("kind", "quantity"), [("apartment", 4), ("room", 12)])
@pytest.mark.parametrize("first", ["whole", "requirement"])
def test_an_item_per_apartment_or_room_replaces_no_room_and_both_posts_say_to_check(
    first: str, kind: str, quantity: int
) -> None:
    """Mutation: `or (r.quantity_source == "per_object" and r.per_object in SPANS_ROOMS)` dropped: no note."""
    records = [_whole(), _per(kind)]
    posts = _posts(*(records if first == "whole" else reversed(records)))
    assert _recipe_quantities(posts) == FULL_RECIPE and _sockets(posts) == 22 + quantity  # the totals don't change
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert own.quantity == quantity and own.notes == [
        f"{OVERLAP_NOTE}: receptet räknar också posten i sovrum, vardagsrum"
    ]
    for p in posts:
        if p.mapped_by == "recept":
            wanted = [f"{OVERLAP_NOTE}: posten anges också för sig i block req"] if p.catalog_id == SOCKET else []
            assert _having(p, OVERLAP_NOTE) == wanted


@pytest.mark.parametrize("kind", ["apartment", "room"])
@pytest.mark.parametrize(
    ("whole", "extra"),
    [
        ({}, {"catalog_id": "stege", "unit": "m"}),
        ({"scope": "option"}, {}),
        ({"scope": "excluded"}, {}),
        ({"scope": "other_trade"}, {}),
        ({}, {"scope": "option"}),
        ({}, {"additive": True}),
        ({}, {"quantity_source": "lump_sum", "quantity": None}),
        (None, {}),
    ],
    ids=["no-such-item", "option", "excluded", "other-trade", "own-option", "additive", "stray-kind", "no-passage"],
)
def test_an_item_per_apartment_or_room_gets_no_note_when_nothing_in_the_total_can_overlap(
    whole: dict | None, extra: dict, kind: str
) -> None:
    """Mutations, one per case it decides: `m.catalog_id == item and` dropped (no-such-item); `and
    m.record.record.scope in IN_CONTRACT` dropped (option, excluded, other-trade); `and r.scope in IN_CONTRACT` dropped
    in `build_posts` (own-option); `and not r.additive` dropped (additive); `r.quantity_source == "per_object" and`
    dropped (stray-kind: a lump sum that also names a kind, left as it was); `if not same:` -> `if False:` in
    `_note_overlaps` (no-passage)."""
    posts = _posts(*([] if whole is None else [_whole(**whole)]), {**_per(kind), **extra})
    assert len(posts) == (1 if whole is None else 4)  # the requirement's own post and the recipe's three
    assert not any(_having(p, OVERLAP_NOTE) for p in posts)


def test_an_item_per_apartment_gets_no_note_once_another_requirement_replaced_the_recipes() -> None:
    """Mutation: in `build_posts`, `if not by:` -> `if True:`: the replaced sockets come back, with overlap notes."""
    posts = _posts(_whole(), _item("a", quantity=20), _per("apartment"))
    assert _recipe_quantities(posts) == {(CEILING, "living_room"): 4}
    assert not any(_having(p, OVERLAP_NOTE) for p in posts)


# --- additive requirements ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "record",
    [
        _item("req", quantity=7, additive=True),
        _item("req", quantity=7, location="förråd", additive=True),
        _item("req", "lump_sum", additive=True),
        _item("req", "missing", additive=True),
    ],
    ids=["stated", "located", "lump-sum", "missing"],
)
def test_an_additive_requirement_replaces_nothing_across_rooms_and_gets_no_note(record: dict) -> None:
    """Mutation: `and not r.additive` dropped in `build_posts`: the stated one replaces the sockets, and the others
    get overlap notes."""
    posts = _posts(_whole(), record)
    assert _recipe_quantities(posts) == FULL_RECIPE
    (own,) = [p for p in posts if p.name == "Uttag"]
    assert own.quantity == {"stated": 7, "lump_sum": 1, "missing": None}[record["quantity_source"]]
    assert not any(_having(p, text) for p in posts for text in (OVERLAP_NOTE, REPLACES, COVERED))


@pytest.mark.parametrize("first", ["whole", "requirement"])
def test_an_additive_requirement_for_a_room_type_adds_to_the_recipes_count_there(first: str) -> None:
    """Mutation: `and not r.additive` dropped in `build_posts`: the bedrooms' 12 are replaced."""
    records = [_whole(), _per("bedroom", additive=True)]
    posts = _posts(*(records if first == "whole" else reversed(records)))
    (bedroom,) = [p for p in posts if p.catalog_id == SOCKET and p.lines[0].per == "bedroom"]
    assert bedroom.quantity == 12 + 8 and _sockets(posts) == 22 + 8 and len(posts) == 3
    assert not any(_having(p, text) for p in posts for text in (OVERLAP_NOTE, REPLACES, COVERED, REPEATED))


def test_an_additive_requirement_never_makes_a_passage_fully_covered() -> None:
    """Mutation: `and not r.additive` dropped in `build_posts`: the sockets are gone and the passage is covered."""
    posts = _posts(
        _whole(), _item("a", quantity=20, additive=True), _item("b", what="Tak", catalog_id=CEILING, quantity=6)
    )
    assert _recipe_quantities(posts) == {(SOCKET, "bedroom"): 12, (SOCKET, "living_room"): 10}
    assert not any(_having(p, COVERED) for p in posts)
    (tak,) = [p for p in posts if p.name == "Tak"]
    assert _having(tak, REPLACES) == [f"{REPLACES}vardagsrum 4 st"]


def test_an_additive_requirement_still_adds_to_the_one_that_replaced_the_recipe() -> None:
    """Mutation: `if r.per_object:` -> `if r.per_object == "hall":` in `_replaces_in`: the recipe's 12 come back as a
    conflict, without the note."""
    extra = {**_per("bedroom", 1, additive=True), "citations": [cite("extra", "1 uttag")]}
    posts = _posts(_whole(), _per("bedroom"), extra)
    (bedroom,) = [p for p in posts if p.catalog_id == SOCKET and p.lines[0].per == "bedroom"]
    assert bedroom.quantity == 8 + 4
    assert _having(bedroom, REPLACES) == [f"{REPLACES}sovrum 12 st"]


@pytest.mark.parametrize("first", ["whole", "requirement"])
def test_an_additive_requirement_without_a_count_never_counts_the_recipes_figure_twice(first: str) -> None:
    """Mutation: `None if r.additive and (per, cid) in kept else recipe` -> `recipe`: 24, the recipe's 12 twice."""
    records = [_whole(), _per("bedroom", None, additive=True)]
    posts = _posts(*(records if first == "whole" else reversed(records)))
    (bedroom,) = [p for p in posts if p.catalog_id == SOCKET and p.lines[0].per == "bedroom"]
    assert bedroom.quantity == 12 + 4  # one more per bedroom, shown as an assumption
    assert ASSUMED_NOTE in bedroom.notes and bedroom.level == "Antagande"


@pytest.mark.parametrize(
    ("others", "additive"),
    [
        ([], True),
        ([_whole(scope="option")], True),
        ([_whole(), _per("bedroom", 1)], True),
        ([_whole()], False),
    ],
    ids=["no-passage", "option-passage", "replaced", "not-additive"],
)
def test_otherwise_a_requirement_without_a_count_still_takes_the_recipes(others: list[dict], additive: bool) -> None:
    """Unchanged. Mutations: `and (per, cid) in kept` dropped (no-passage); `and v.record.scope in IN_CONTRACT` dropped
    from `kept` (option-passage); `if not _replacing(c, explicit)` dropped from `kept` (replaced); `r.additive and (per,
    cid) in kept` -> `not r.additive` (not-additive)."""
    posts = _posts(*others, _per("bedroom", None, additive=additive, what="Extra"))
    (line,) = [ln for p in posts for ln in p.lines if ln.record.record.what == "Extra"]
    assert line.quantity == 12 and line.recipe == "testrecept" and not line.assumed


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
