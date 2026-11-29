"""The answer store and an exam attempt in flight (audit 2, a2-15 and E10). Answers set a tender's cut-off, so answers
added while one of its attempts is started and not yet frozen make the run frozen after them late: no prediction.

A paid exam pass holds the company's exam lock while it runs (`freeze.exam_running`), and the kernel drops it when the
process ends, however it ends. `anbud answers add` refuses a tender with an attempt started and not frozen while the
lock is held. With no pass running, that attempt's run died: it is no prediction already, and the tender takes its
answers, so it can be scored as having no prediction rather than not at all.

Synthetic store, no model call, a temporary data root.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_exam import LOCAL_NOW, NOW, FakeEngines, register, sealed_store
from test_freeze import make_run
from test_runguard import ledger_with

from anbud.evals import answers, exam, freeze
from anbud.evals import split_heldout as sh

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
EXAM = {"engine": "granskning", "variant": "granskning", "cap_usd": 20.0}
COSTS = {"granskning": 8.0, "kalkyl": 1.0, "baseline": 2.0}


def _award(tmp_path: Path) -> Path:
    award = tmp_path / "in" / "beslut.pdf"
    award.parent.mkdir(parents=True, exist_ok=True)
    award.write_bytes(b"syntetiskt beslut")
    return award


def _freeze(data_root: Path, run_id: str, tender: str, at: datetime) -> None:
    outputs, record = make_run(data_root, run_id, tender)
    freeze.freeze_run(
        "co-001", run_id, outputs_dir=outputs, run_record_dir=record, tender_id=tender, sealed=True, now=at,
        extra={"exam": EXAM},
    )  # fmt: skip


def _sealed() -> list[dict]:
    return [json.loads(x) for x in freeze.ledger_file("co-001", sealed=True).read_text().splitlines()]


def test_answers_are_refused_while_the_tenders_attempt_may_still_freeze(data_root: Path, tmp_path: Path) -> None:
    """a2-15 with the exam pass running: refused, and once the pass has frozen its run and ended, accepted, with the
    run scored. Mutation: `_in_flight` returning False makes it fail."""
    ledger_with(data_root, t_0002=sh.HELDOUT)
    with freeze.exam_running("co-001"):
        freeze.start_run("co-001", "r-exam", tender_id="t-0002", exam=EXAM, now=T0)
        with pytest.raises(answers.AnswerError, match="an exam attempt of this tender is in flight"):
            answers.add("co-001", "t-0002", [_award(tmp_path)], "award", now=T0 + timedelta(minutes=5))
        _freeze(data_root, "r-exam", "t-0002", T0 + timedelta(minutes=30))
    added_at = T0 + timedelta(minutes=40)
    answers.add("co-001", "t-0002", [_award(tmp_path)], "award", now=added_at)
    scored = freeze.scored_prediction(_sealed(), "co-001/t-0002", "granskning", "granskning", added_at)
    assert scored is not None and scored["run_id"] == "r-exam"


def test_an_attempt_whose_run_died_doesnt_block_the_tenders_answers(data_root: Path, tmp_path: Path) -> None:
    """Started, never frozen, no pass running: the pair is no prediction already. Mutation: dropping
    `exam_in_flight` from `_in_flight` makes it fail."""
    ledger_with(data_root, t_0002=sh.HELDOUT)
    freeze.start_run("co-001", "r-dead", tender_id="t-0002", exam=EXAM, now=T0)
    assert freeze.open_attempts("co-001", "t-0002", sealed=True) == 1 and not freeze.exam_in_flight("co-001")
    answers.add("co-001", "t-0002", [_award(tmp_path)], "award", now=T0 + timedelta(hours=2))


def test_another_tenders_attempt_in_flight_doesnt_block_this_one(data_root: Path, tmp_path: Path) -> None:
    """The cut-off is per tender. Mutation: counting every tender's open attempts makes it fail."""
    ledger_with(data_root, t_0002=sh.HELDOUT, t_0003=sh.HELDOUT)
    freeze.start_run("co-001", "r-2", tender_id="t-0002", exam=EXAM, now=T0)
    _freeze(data_root, "r-2", "t-0002", T0 + timedelta(minutes=30))
    with freeze.exam_running("co-001"):
        freeze.start_run("co-001", "r-3", tender_id="t-0003", exam=EXAM, now=T0 + timedelta(hours=1))
        answers.add("co-001", "t-0002", [_award(tmp_path)], "award", now=T0 + timedelta(hours=1, minutes=5))


def test_a_paid_pass_holds_the_lock_while_it_runs_and_drops_it_however_it_ends(data_root: Path) -> None:
    """Mutation: `run_exam` calling `_run_exam` without `exam_running` makes it fail."""
    sealed_store(data_root)
    register(data_root)
    seen: list[bool] = []

    class Watching(FakeEngines):
        def _run(self, engine, variant, vroot, company_id, tender_id, run_id):  # type: ignore[no-untyped-def]
            seen.append(freeze.exam_in_flight("co-002"))
            return super()._run(engine, variant, vroot, company_id, tender_id, run_id)

    exam.run_exam(
        "co-002", "prospective", paid=True, budget_usd=500.0, runner=Watching(COSTS), now=NOW, local_now=LOCAL_NOW,
        say=lambda _: None, engines=("granskning",),
    )  # fmt: skip
    assert seen and all(seen) and not freeze.exam_in_flight("co-002")

    class Breaks(FakeEngines):
        def gate(self, launch_sha: str | None) -> str | None:
            return "the API check failed (auth)"

    with pytest.raises(exam.ExamError, match="the API check failed"):
        exam.run_exam(
            "co-002", "prospective", paid=True, budget_usd=500.0, runner=Breaks(COSTS), now=NOW, local_now=LOCAL_NOW,
            say=lambda _: None, engines=("kalkyl",),
        )  # fmt: skip
    assert not freeze.exam_in_flight("co-002")


def test_one_paid_pass_at_a_time(data_root: Path) -> None:
    sealed_store(data_root)
    register(data_root)
    runner = FakeEngines(COSTS)
    with freeze.exam_running("co-002"), pytest.raises(exam.ExamError, match="another exam pass is running"):
        exam.run_exam(
            "co-002", "prospective", paid=True, budget_usd=500.0, runner=runner, now=NOW, local_now=LOCAL_NOW,
            say=lambda _: None,
        )  # fmt: skip
    assert runner.calls == [] and freeze.records(freeze.ledger_file("co-002", sealed=True)) == []


def test_the_free_pass_takes_no_lock(data_root: Path) -> None:
    sealed_store(data_root)
    register(data_root)
    with freeze.exam_running("co-002"):  # a paid pass running: the $0 pass still runs beside it
        exam.run_both("co-002", runner=FakeEngines(COSTS), now=NOW, local_now=LOCAL_NOW, say=lambda _: None)
