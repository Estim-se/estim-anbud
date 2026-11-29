"""The suppression check (scoring plan v3.3) over synthetic memberships: tender ids only, no figure of any tender."""

from __future__ import annotations

from itertools import combinations, product

import pytest

from anbud.evals.suppression import Figure, SuppressionError, choose, disclosed, load, record, safe


def _f(quantity: str, *tenders: str) -> Figure:
    return Figure(quantity, frozenset(tenders))


@pytest.mark.parametrize(
    ("sets", "protected", "found"),
    [
        ([{"a"}], (), [{"a"}]),  # a figure of one tender
        ([{"a", "b"}], (), []),
        ([{"a", "b", "c"}, {"a", "b"}], (), [{"c"}]),  # a difference
        ([{"a", "b"}, {"b", "c"}, {"a", "c"}], (), [{"a"}, {"b"}, {"c"}]),  # halves of sums: exact fractions
        ([{"a", "b"}, {"c", "d"}], (), []),
        ([{"a", "b"}, {"c", "d"}, {"a", "b", "c", "d"}], (), []),  # the total is the sum of the two groups
        ([{"a", "b", "h"}, {"a", "b"}], {"h"}, [{"h"}]),
        ([{"h1", "h2", "a"}, {"a", "b"}, {"b"}], {"h1", "h2"}, [{"a"}, {"b"}, {"h1", "h2"}]),  # held-out alone, 2
        ([{"h1", "h2", "a", "b"}], {"h1", "h2"}, []),
        ([{"h1", "p"}, {"h2", "p"}], {"h1", "h2"}, [{"h1", "h2"}]),  # h1 - h2: held-out alone, as a difference
        ([{"h1", "p"}, {"h2", "p"}], (), []),
        ([{"h", "p1", "p2"}], {"h", "x"}, []),  # a held-out tender in no set adds nothing
        ([{"a", "b", "c"}, {"a", "b", "d", "e"}, {"a", "c", "d", "e"}, {"b", "c", "d"}], (), []),  # pivots of 2: exact
    ],
)
def test_what_a_reader_can_work_out(sets: list[set[str]], protected: set[str], found: list[set[str]]) -> None:
    assert disclosed(sets, protected) == [frozenset(g) for g in found]


def _brute(sets: list[frozenset[str]], universe: list[str]) -> set[frozenset[str]]:
    """Single tenders a combination with integer coefficients from -3 to 3 isolates (Σ c_i·1_S_i = k·e_t)."""
    found = set()
    for coefficients in product(range(-3, 4), repeat=len(sets)):
        total = {t: sum(c for c, s in zip(coefficients, sets, strict=True) if t in s) for t in universe}
        nonzero = [t for t, v in total.items() if v]
        if len(nonzero) == 1:
            found.add(frozenset(nonzero))
    return found


def test_every_small_membership_agrees_with_a_brute_force_search() -> None:
    """Every collection of up to 3 sets over 4 tenders: the single tenders disclosed are exactly those a small
    integer combination isolates, and a single set of 2 or more tenders alone discloses nothing."""
    universe = ["a", "b", "c", "d"]
    subsets = [frozenset(c) for n in range(1, 5) for c in combinations(universe, n)]
    checked = 0
    for count in (1, 2, 3):
        for sets in combinations(subsets, count):
            found = {g for g in disclosed(sets) if len(g) == 1}
            assert _brute(list(sets), universe) == found, sets
            checked += 1
    assert checked == 15 + 105 + 455
    assert all(disclosed([s]) == [] for s in subsets if len(s) >= 2)


def test_the_prospective_group_with_one_scored_tender_falls_back_to_the_total() -> None:
    """Held-out h and one prospective p scored: a group figure would be one tender's, so only the total is printed."""
    groups = [_f("recall", "p"), _f("recall", "h")]
    assert choose(groups, _f("recall", "p", "h"), [], protected={"h"}) == [_f("recall", "p", "h")]


def test_a_held_out_only_blind_group_falls_back_to_the_total() -> None:
    blind, open_ = _f("recall", "h"), _f("recall", "p1", "p2")
    overall = _f("recall", "h", "p1", "p2")
    assert choose([blind, open_], overall, [], protected={"h"}) == [overall]


def test_two_held_out_tenders_alone_are_never_a_figure_even_as_an_aggregate() -> None:
    blind, open_ = _f("recall", "h1", "h2"), _f("recall", "p1", "p2")
    overall = _f("recall", "h1", "h2", "p1", "p2")
    assert choose([blind, open_], overall, [], protected={"h1", "h2"}) == [overall]


def test_a_tender_added_between_passes_suppresses_the_total() -> None:
    """The earlier pass printed the total over a, b, c; with d added, the difference would be d's own figure."""
    before = [_f("estimate", "a", "b", "c")]
    assert choose([], _f("estimate", "a", "b", "c", "d"), before) == []
    assert choose([], _f("estimate", "a", "b", "c"), before) == [_f("estimate", "a", "b", "c")]  # the same set


def test_a_tender_dropped_between_passes_suppresses_the_total() -> None:
    before = [_f("estimate", "a", "b", "c", "d")]
    assert choose([], _f("estimate", "a", "b", "c"), before) == []


def test_the_held_out_tender_added_last_is_caught_across_passes() -> None:
    """The prospective split's total printed in an earlier pass; the total with the held-out tender would give it."""
    before = [_f("spend", "p1", "p2", "p3")]
    assert choose([], _f("spend", "p1", "p2", "p3", "h"), before, protected={"h"}) == []


def test_groups_of_two_or_more_print_beside_their_total() -> None:
    blind, open_ = _f("recall", "h", "p1"), _f("recall", "p2", "p3")
    overall = _f("recall", "h", "p1", "p2", "p3")
    assert choose([blind, open_], overall, [], protected={"h"}) == [blind, open_, overall]


def test_quantities_are_checked_apart() -> None:
    """A figure of one quantity says nothing of another's values."""
    assert safe([_f("spend", "a", "b", "c")], [_f("estimate", "a", "b")])
    assert not safe([_f("spend", "a", "b", "c")], [_f("spend", "a", "b")])


def test_parts_of_one_tender_are_one_tender() -> None:
    """Members finer than a tender (one engine's run): two figures that differ in one tender's parts only give
    something of that tender alone."""
    both = {("a", "granskning"), ("b", "granskning")}
    assert disclosed([both, both | {("a", "kalkyl"), ("b", "kalkyl")}]) == []  # kalkyl over a and b
    assert disclosed([both, {("a", "granskning"), ("b", "kalkyl")}]) == [frozenset({"b"})]  # b's granskning - kalkyl


def test_a_value_that_changed_for_one_tender_only_is_its_own() -> None:
    """An estimate kept with a version per value: the same set over two passes in which only c's value changed."""
    first = {("a", "", "1"), ("b", "", "1"), ("c", "", "1")}
    second = {("a", "", "1"), ("b", "", "1"), ("c", "", "2")}
    assert disclosed([first, second]) == [frozenset({"c"})]
    assert disclosed([first, {("a", "", "2"), ("b", "", "2"), ("c", "", "2")}]) == []  # every value changed
    held_moved = disclosed([first, second], protected={"c"})
    assert held_moved == [frozenset({"c"})]


def test_many_held_out_tenders_are_checked_as_one_group() -> None:
    held = {f"h{i:02}" for i in range(40)}
    assert disclosed([held | {"p"}, {"p", "q"}], held) == []
    assert disclosed([held | {"p"}, {"p"}], held) == [frozenset({"p"}), frozenset(held)]


def test_the_record_keeps_every_figure_across_passes(tmp_path) -> None:
    path = tmp_path / "printed.jsonl"
    assert load(path) == []
    first = [_f("pages", "a", "b", "c"), Figure("estimate", frozenset({("a", "kalkyl", "v1"), ("b", "kalkyl", "v1")}))]
    record(path, "s1", first)
    record(path, "s2", [_f("pages", "a", "b")])
    record(path, "s3", [])  # nothing printed, nothing kept
    assert load(path) == [*first, _f("pages", "a", "b")]
    assert path.read_bytes().count(b"\n") == 2
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    # the next pass's check sees the earlier passes: c's pages follow from s1 and s2
    assert not safe([_f("pages", "a", "b", "c")], load(path))


def test_a_torn_last_line_was_never_printed_and_is_cut_before_the_next(tmp_path) -> None:
    path = tmp_path / "printed.jsonl"
    record(path, "s1", [_f("pages", "a", "b")])
    with path.open("ab") as f:
        f.write(b'{"stamp":"s2","figures":[{"quan')  # a pass died while writing, before it printed
    assert load(path) == [_f("pages", "a", "b")]
    record(path, "s3", [_f("pages", "c", "d")])
    assert load(path) == [_f("pages", "a", "b"), _f("pages", "c", "d")]


def test_a_damaged_record_stops_the_check(tmp_path) -> None:
    path = tmp_path / "printed.jsonl"
    path.write_bytes(b"not json\n")
    with pytest.raises(SuppressionError, match="line 1"):
        load(path)
    link = tmp_path / "link.jsonl"
    link.symlink_to(path)
    with pytest.raises(SuppressionError, match="link"):
        load(link)
    with pytest.raises(SuppressionError, match="link"):
        record(link, "s", [_f("pages", "a", "b")])
