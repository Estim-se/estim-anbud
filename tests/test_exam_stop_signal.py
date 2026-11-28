"""A paid exam stopped from outside or by its disk (audit 2's six checks). A SIGTERM launches nothing more: the run in
flight halts on its own stop marker and is frozen as it ended, and a second SIGTERM ends its process. An OSError while
a run is put on record or frozen stops the exam instead of escaping with a pair in flight. Either way the pass's
record is written and the pairs not started stay owed. And the held-out pass isn't refused for the budget when the
prospective runs cost every hard stop. Synthetic store, fake engines; no model call.
"""

from __future__ import annotations

import dataclasses
import os
import signal
import sys
import threading
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest
from test_exam import LOCAL_NOW, NOW, FakeEngines, register
from test_exam_total_one_split import OPEN, _store

from anbud import paths
from anbud.evals import exam, freeze

COSTS = {"granskning": 8.0, "kalkyl": 1.0, "baseline": 2.0}
PROSPECTIVE = {"t-0002", "t-0003"}


def _paid(runner: FakeEngines, budget: float = 500.0, at: int = 0) -> list[str]:
    said: list[str] = []
    exam.run_both(
        "co-002", paid=True, budget_usd=budget, runner=runner, now=NOW + timedelta(minutes=at), local_now=LOCAL_NOW,
        say=said.append,
    )  # fmt: skip
    return said


def _sealed() -> list[dict]:
    return freeze.records(freeze.ledger_file("co-002", sealed=True))


def _kinds() -> Counter[str]:
    return Counter(r["kind"] for r in _sealed())


def _frozen() -> list[dict]:
    return [r for r in _sealed() if r["kind"] != freeze.STARTED]


def _pass_records(data_root: Path) -> list[Path]:
    return sorted((data_root / "sealed" / "exam" / "co-002").glob("*/exams/*.json"))


class Terminated(FakeEngines):
    """The exam gets `signals` SIGTERMs during its first paid run, which then halts as its stop marker asks."""

    def __init__(self, signals: int = 1) -> None:
        super().__init__(COSTS)
        self.signals = signals
        self.markers: list[bool] = []

    def _run(self, engine, variant, vroot, company_id, tender_id, run_id):  # type: ignore[no-untyped-def]
        one = super()._run(engine, variant, vroot, company_id, tender_id, run_id)
        if self.markers:
            return one
        for _ in range(self.signals):
            os.kill(os.getpid(), signal.SIGTERM)
        self.markers.append((paths.company_dir(company_id, vroot) / "runs" / run_id / "STOP").is_file())
        return dataclasses.replace(one, ok=False, exit_code=1)  # it stopped before its next call


@pytest.fixture
def store(data_root: Path) -> Path:
    _store(data_root, OPEN)
    register(data_root)
    return data_root


def test_a_sigterm_halts_the_run_in_flight_freezes_it_and_launches_nothing_more(store: Path) -> None:
    """Mutations: no `_TERM.requested` check before a launch, no stop marker for the run in flight, or the halt not
    marked, each make it fail."""
    before = signal.getsignal(signal.SIGTERM)
    runner = Terminated()
    with pytest.raises(exam.ExamError, match=r"asked to stop \(SIGTERM\)"):
        _paid(runner)
    assert runner.markers == [True]  # the run's own stop marker, so it halts before its next model call
    assert len(runner.calls) == 1 and _kinds() == {freeze.STARTED: 1, "freeze": 1}
    (frozen,) = _frozen()
    assert frozen["status"] == freeze.HALTED and frozen["exam"]["charged_usd"] == COSTS[runner.calls[0][0]]
    assert set(runner.prepped) <= PROSPECTIVE  # the held-out split isn't begun
    assert signal.getsignal(signal.SIGTERM) == before and not exam._TERM.requested
    assert len(_pass_records(store)) == 1  # the pass says what it got to

    # The next invocation runs only the pairs that weren't started; the halted one is never run again.
    _paid(FakeEngines(COSTS), at=1)
    started = [(r["tender"], r["exam"]["engine"], r["exam"]["variant"]) for r in _sealed() if r["kind"] == "started"]
    assert len(started) == len(set(started)) and _kinds()[freeze.STARTED] == len(_frozen())


def test_a_second_sigterm_counts_the_run_at_its_hard_stop(store: Path) -> None:
    """Its process was ended, so what it last said it spent may be short. Mutation: `cost_usd=None` dropped."""
    runner = Terminated(signals=2)
    with pytest.raises(exam.ExamError, match="SIGTERM"):
        _paid(runner)
    (started,) = [r for r in _sealed() if r["kind"] == freeze.STARTED]
    (frozen,) = _frozen()
    assert frozen["status"] == freeze.HALTED and frozen["exam"]["charged_usd"] == started["exam"]["cap_usd"]


def test_a_sigterm_in_prep_puts_nothing_on_record(store: Path) -> None:
    class InPrep(FakeEngines):
        def prep(self, vroot, company_id, tender_id, log_name):  # type: ignore[no-untyped-def]
            if not self.prepped:
                os.kill(os.getpid(), signal.SIGTERM)
            return super().prep(vroot, company_id, tender_id, log_name)

    runner = InPrep(COSTS)
    with pytest.raises(exam.ExamError, match="SIGTERM"):
        _paid(runner)
    assert not runner.calls and not _sealed()


def test_an_oserror_while_freezing_stops_the_exam_with_the_pass_on_record(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It escaped before, with a pair in flight and no record of the pass. Mutation: `OSError` dropped from the
    freeze's except clause."""

    def full(*args: object, **kwargs: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(freeze, "freeze_run", full)
    runner = FakeEngines(COSTS)
    with pytest.raises(exam.ExamError, match=r"stopped before the next run: a run couldn't be frozen \(OSError\)"):
        _paid(runner)
    assert len(runner.calls) == 1 and _kinds() == {freeze.STARTED: 1}  # never came back: no prediction
    assert len(_pass_records(store)) == 1


def test_an_oserror_while_putting_a_run_on_record_launches_nothing(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: object, **kwargs: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(freeze, "start_run", full)
    runner = FakeEngines(COSTS)
    with pytest.raises(exam.ExamError, match=r"couldn't be put on record \(OSError\), so it wasn't started"):
        _paid(runner)
    assert not runner.calls and not _sealed()


def test_a_second_sigterm_ends_a_child_process() -> None:
    """Granskning and Kalkyl run as children of the exam (`_child`); the first SIGTERM leaves them to halt on their
    stop marker, a second ends them. Mutation: `_child` not keeping its process in `_TERM.children`."""
    with exam._terminable():
        timer = threading.Timer(0.5, lambda: (exam._TERM.handle(), exam._TERM.handle()))
        timer.start()
        proc = exam._child([sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ))
        timer.join()
    assert proc.returncode == -signal.SIGTERM
    assert not exam._TERM.children


def test_the_old_engines_run_stops_on_a_sigterm(data_root: Path) -> None:
    assert not exam._baseline_stop()
    with exam._terminable():
        exam._TERM.handle()
        assert exam._baseline_stop()
    assert not exam._baseline_stop()


def test_a_free_pass_leaves_sigterm_alone(store: Path) -> None:
    before = signal.getsignal(signal.SIGTERM)

    class Watch(FakeEngines):
        handlers: list[object] = []

        def prep(self, vroot, company_id, tender_id, log_name):  # type: ignore[no-untyped-def]
            self.handlers.append(signal.getsignal(signal.SIGTERM))
            return super().prep(vroot, company_id, tender_id, log_name)

    runner = Watch(COSTS)
    exam.run_both("co-002", runner=runner, now=NOW, local_now=LOCAL_NOW, say=lambda _: None)
    assert runner.handlers and set(map(id, runner.handlers)) == {id(before)}


class AtCap(FakeEngines):
    """Every run charges its whole hard stop, as its started line allowed it."""

    def _run(self, engine, variant, vroot, company_id, tender_id, run_id):  # type: ignore[no-untyped-def]
        one = super()._run(engine, variant, vroot, company_id, tender_id, run_id)
        cap = next(r["exam"]["cap_usd"] for r in _sealed() if r["kind"] == "started" and r["run_id"] == run_id)
        return dataclasses.replace(one, cost_usd=cap)


def test_runs_at_every_hard_stop_leave_the_held_out_pass_its_budget(store: Path) -> None:
    """With --budget at the worst case plus $10, prospective runs that cost far more than their estimate (every one its
    hard stop) don't refuse the held-out pass: every estimate is at most its run's stop, and every charge at most its
    cap. Only the old engine's calls still in flight at its stop could charge past it (audit C11)."""
    reports = exam.run_both("co-002", runner=FakeEngines(COSTS), now=NOW, local_now=LOCAL_NOW, say=lambda _: None)
    worst = reports[0].combined["worst_usd"]
    assert reports[0].combined["estimate_usd"] and sum(reports[0].combined["estimate_usd"].values()) < worst
    said = _paid(AtCap(COSTS), budget=worst + 10, at=1)
    assert not [x for x in said if "not complete" in x]
    started = [r for r in _sealed() if r["kind"] == freeze.STARTED]
    assert {r["tender"].split("/")[1] for r in started} == {"t-0001", "t-0002", "t-0003", "t-0004"}
    assert round(sum(r["exam"]["charged_usd"] for r in _frozen()), 2) == round(worst, 2)


def test_a_sigterm_in_the_first_splits_last_run_doesnt_begin_the_second(store: Path) -> None:
    """Kalkyl only: one pair per tender, and the SIGTERM comes in the prospective split's last. Mutation: no
    `_TERM.requested` check between the splits makes it fail."""

    class Last(FakeEngines):
        def _run(self, engine, variant, vroot, company_id, tender_id, run_id):  # type: ignore[no-untyped-def]
            one = super()._run(engine, variant, vroot, company_id, tender_id, run_id)
            if len(self.calls) == len(PROSPECTIVE):
                os.kill(os.getpid(), signal.SIGTERM)
            return one

    runner = Last(COSTS)
    with pytest.raises(exam.ExamError, match="SIGTERM"):
        exam.run_both(
            "co-002", paid=True, budget_usd=500.0, engines=("kalkyl",), runner=runner, now=NOW, local_now=LOCAL_NOW,
            say=lambda _: None,
        )  # fmt: skip
    assert len(runner.calls) == len(PROSPECTIVE) and set(runner.prepped) <= PROSPECTIVE
    assert {r["status"] for r in _frozen()} == {freeze.FINISHED}  # both finished before the SIGTERM
