"""Scoring groups (scoring plan v3.3). A held-out tender, a prospective tender with no known deadline and one past its
deadline are blind: their cut-off is their answers being added. A prospective tender whose deadline is open is open.
Each tender's group and deadline state go on every started line of it, fixed at its first attempt, so a deadline
added or passed later moves it in neither direction. The $0 pass prints the planned group sizes, as counts, inside
the one total. Every sealed tender's review reads the held variant. Synthetic store, fake engines; no model call.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_exam import LOCAL_NOW, NOW, FakeEngines, register
from test_exam_total_one_split import OPEN, PAST, _store

from anbud import paths
from anbud.evals import exam, freeze

COSTS = {"granskning": 8.0, "kalkyl": 1.0, "baseline": 2.0}


def _paid(engines: tuple[str, ...]) -> None:
    exam.run_both(
        "co-002", paid=True, budget_usd=500.0, engines=engines, runner=FakeEngines(COSTS), now=NOW,
        local_now=LOCAL_NOW, say=lambda _: None,
    )  # fmt: skip


def _free() -> list[str]:
    said: list[str] = []
    exam.run_both("co-002", runner=FakeEngines(COSTS), now=NOW, local_now=LOCAL_NOW, say=said.append)
    return said


def _started() -> dict[tuple[str, str], tuple[str, str]]:
    lines = freeze.records(freeze.ledger_file("co-002", sealed=True))
    return {
        (r["tender"].split("/")[1], r["exam"]["engine"]): (r["exam"]["group"], r["exam"]["deadline_state"])
        for r in lines
        if r.get("kind") == freeze.STARTED
    }


def _deadline(data_root: Path, tender: str, deadline: str | None) -> None:
    """The tender's notice deadline as intake read it: a date, or none."""
    record = data_root / "heldout" / "co-002" / tender / "intake.json"
    notice = {} if deadline is None else {"deadline": datetime.fromisoformat(deadline).isoformat()}
    record.write_text(json.dumps({"tender": tender, "notice": notice}))


def test_the_group_follows_the_split_and_the_deadline() -> None:
    assert exam.tender_group("heldout", None, LOCAL_NOW) == ("blind", "heldout")
    assert exam.tender_group("heldout", datetime(2027, 1, 1), LOCAL_NOW) == ("blind", "heldout")
    assert exam.tender_group("prospective", None, LOCAL_NOW) == ("blind", "unknown")
    assert exam.tender_group("prospective", datetime(2026, 11, 20), LOCAL_NOW) == ("blind", "passed")
    assert exam.tender_group("prospective", datetime(2026, 12, 20), LOCAL_NOW) == ("open", "open")


@pytest.mark.parametrize(("deadlines", "prospective"), [(OPEN, ("open", "open")), (PAST, ("blind", "passed"))])
def test_every_started_line_names_its_tenders_group(
    data_root: Path, deadlines: dict[str, str], prospective: tuple[str, str]
) -> None:
    """Mutation: dropping `group` from the started line's fields makes it fail."""
    _store(data_root, deadlines)
    register(data_root)
    _paid(exam.ENGINES)
    started = _started()
    assert {g for (t, _), g in started.items() if t in ("t-0001", "t-0004")} == {("blind", "heldout")}
    assert {g for (t, _), g in started.items() if t in ("t-0002", "t-0003")} == {prospective}


def test_a_deadline_added_or_passed_later_moves_no_tender(data_root: Path) -> None:
    """t-0002 has no known deadline at its first attempt and gets an open one; t-0003 is open at its first attempt and
    its deadline then passes. Each later pair takes its tender's first group. Mutations: `groups.get(key) or` dropped
    (each pair computes its own group), or `first_groups` taking the last started line, each make it fail."""
    _store(data_root, OPEN)
    register(data_root)
    _deadline(data_root, "t-0002", None)
    _paid(("granskning",))
    assert _started()["t-0002", "granskning"] == ("blind", "unknown")
    assert _started()["t-0003", "granskning"] == ("open", "open")
    _deadline(data_root, "t-0002", "2026-12-20T12:00")  # a deadline found later, still open
    _deadline(data_root, "t-0003", "2026-11-20T12:00")  # and one that has passed by the next pass
    _paid(("kalkyl",))
    started = _started()
    assert started["t-0002", "kalkyl"] == ("blind", "unknown")
    assert started["t-0003", "kalkyl"] == ("open", "open")
    _deadline(data_root, "t-0002", None)  # unknown again: by deadlines alone t-0002 and t-0003 would both be blind
    groups = [x for x in _free() if x.startswith("groups, planned")]  # the $0 pass plans by the first attempts too
    assert groups and "blind 3, open 1" in groups[0]


@pytest.mark.parametrize(("deadlines", "counts"), [(OPEN, "blind 2, open 2"), (PAST, "blind 4, open 0")])
def test_the_free_pass_prints_the_planned_group_sizes_inside_the_one_total(
    data_root: Path, deadlines: dict[str, str], counts: str
) -> None:
    """Over every tender of both splits: what the split headers and the deadlines line give already, until a tender's
    first attempt fixes its group."""
    _store(data_root, deadlines)
    register(data_root)
    lines = _free()
    (line,) = [x for x in lines if x.startswith("groups, planned")]
    assert line.startswith(f"groups, planned, over every tender of both splits: {counts} (")
    total = next(i for i, x in enumerate(lines) if x.startswith("both splits, "))
    assert lines.index(line) > total  # inside the one total


def test_a_paid_pass_prints_no_planned_groups(data_root: Path) -> None:
    _store(data_root, OPEN)
    register(data_root)
    said: list[str] = []
    exam.run_both(
        "co-002", paid=True, budget_usd=500.0, runner=FakeEngines(COSTS), now=NOW, local_now=LOCAL_NOW,
        say=said.append,
    )  # fmt: skip
    assert not [x for x in said if x.startswith("groups, planned")]


def test_every_sealed_tenders_review_reads_the_held_variant(data_root: Path) -> None:
    """Held-out and prospective alike: the review's input holds no Q&A and no amendment; Kalkyl's input has the
    amendments, as a bidder priced."""
    _store(data_root, OPEN)
    register(data_root)
    _free()
    for kind, tenders in (("heldout", ("t-0001",)), ("prospective", ("t-0002", "t-0003"))):
        for t in tenders:
            review = paths.dev_tender_dir("co-002", t, exam.variant_root("co-002", kind, "granskning"))
            names = [p.name for p in review.rglob("*") if p.is_file()]
            assert names and not [n for n in names if "FoS" in n or "Ändring" in n], (kind, t)
            pricing = paths.dev_tender_dir("co-002", t, exam.variant_root("co-002", kind, "kalkyl"))
            assert [p for p in pricing.rglob("*") if p.is_file() and "Ändring" in p.name], (kind, t)


def test_the_planned_groups_dont_show_whether_the_held_out_tenders_prep_stopped(data_root: Path) -> None:
    """Counted over the prepared tenders only, the blind count beside the deadlines line would say whether the
    held-out tender's prep stopped. Mutation: `ready` for `tenders` in the $0 pass's `_planned_groups` makes it fail."""
    _store(data_root, OPEN)
    register(data_root)
    found = {}
    runners = {"as before": FakeEngines(COSTS), "stopped": FakeEngines(COSTS, stops={"t-0001": "read_error"})}
    for at, (name, runner) in enumerate(runners.items()):
        said: list[str] = []
        exam.run_both("co-002", runner=runner, now=NOW + timedelta(minutes=at), local_now=LOCAL_NOW, say=said.append)
        found[name] = [x for x in said if x.startswith("groups, planned")]
    assert found["as before"] == found["stopped"] and found["as before"]
