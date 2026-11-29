"""The $0 pass's prep-cache count: how many of the files its preps read came from the prep cache, over both splits.
Prep's cache key is the prep code, its models and its libraries, so a merge touching them makes the next pass re-read
every file (minutes, not seconds); the line shows it before a paid pass. Synthetic store, fake engines; no model call.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from test_exam import LOCAL_NOW, NOW, FakeEngines, register, sealed_store

from anbud.evals import exam

COSTS = {"granskning": 8.0, "kalkyl": 1.0, "baseline": 2.0}
FILES = {  # (tender, input) -> files, of them from the cache
    ("t-0001", "granskning"): (10, 10),
    ("t-0001", "kalkyl"): (11, 11),
    ("t-0002", "granskning"): (5, 0),
    ("t-0002", "kalkyl"): (5, 0),
    ("t-0003", "granskning"): (7, 7),
    ("t-0004", "granskning"): (3, 3),
}


def _lines(runner: FakeEngines, **kwargs) -> list[str]:  # type: ignore[no-untyped-def]
    said: list[str] = []
    exam.run_both("co-002", runner=runner, now=NOW, local_now=LOCAL_NOW, say=said.append, **kwargs)
    return said


def _runner() -> FakeEngines:
    runner = FakeEngines(COSTS)
    runner.prep_cache = FILES  # type: ignore[attr-defined]
    return runner


def _prep_line(lines: list[str]) -> list[str]:
    return [x for x in lines if x.startswith("prep: ")]


def test_the_free_pass_counts_the_files_from_the_cache_over_both_splits(data_root: Path) -> None:
    """Mutation: counting every entry of `prep_files()` for each tender (not only its own) makes it fail."""
    sealed_store(data_root)
    register(data_root)
    assert _prep_line(_lines(_runner())) == ["prep: 31 of 41 files from the prep cache, over both splits"]


def test_a_paid_pass_prints_no_prep_count(data_root: Path) -> None:
    sealed_store(data_root)
    register(data_root)
    assert _prep_line(_lines(_runner(), paid=True, budget_usd=500.0)) == []


def test_one_tender_prepared_prints_no_count() -> None:
    one = exam.Report(kind="prospective", tenders=1, paid=False, prep_cache={"tenders": 1, "files": 9, "hits": 9})
    assert exam._prep_cache_line([one]) is None
    two = exam.Report(kind="heldout", tenders=1, paid=False, prep_cache={"tenders": 1, "files": 4, "hits": 0})
    assert exam._prep_cache_line([one, two]) == "prep: 9 of 13 files from the prep cache, over both splits"


def test_the_line_depends_on_no_fact_of_one_split(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The template from the paid total (test_exam_total_one_split): prospective deadlines past or open, the same."""
    from test_exam_total_one_split import OPEN, PAST, _store

    found: dict[str, list[str]] = {}
    for name, deadlines in (("past", PAST), ("open", OPEN)):
        root = tmp_path / name
        root.mkdir()
        monkeypatch.setenv("ANBUD_DATA_ROOT", str(root))
        _store(root, deadlines)
        register(root)
        found[name] = _prep_line(_lines(_runner()))
    assert found["past"] == found["open"] and found["past"]


def test_prep_counts_are_read_from_its_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation: reading the counts on a stopped prep as well makes it fail."""
    engines = exam.Engines(tmp_path / "logs", tmp_path, "main", None)
    out = "documents: 12\ndocuments_by_kind: {'pdf': 12}\ncache_hits: 9\nhidden_files_skipped: 0\n"
    codes = iter([0, 3])
    monkeypatch.setattr(
        engines, "_anbud", lambda vroot, args, log: subprocess.CompletedProcess(args, next(codes), out, "")
    )
    assert engines.prep(tmp_path / "granskning", "co-002", "t-0002", "p.log") is None
    engines.prep(tmp_path / "kalkyl", "co-002", "t-0003", "p.log")
    assert engines.prep_files() == {("t-0002", "granskning"): (12, 9)}
