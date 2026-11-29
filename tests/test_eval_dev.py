"""`anbud eval dev`: the marks, which runs count, and what it prints. Everything is synthetic, in a temp data root."""

from __future__ import annotations

import hashlib
import json
import stat
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_planted import _ingest, _perfect, _variant
from test_regress import _item

from anbud import cli, paths
from anbud.evals import dev
from anbud.evals import split_heldout as sh
from anbud.evals.planted.cli import ScoreError
from anbud.granskning.contracts import RunInputs, fingerprint
from anbud.granskning.items import Item
from anbud.granskning.lenses import LENS_DIR
from anbud.granskning.regress import RegressionSet, entry_from_item
from anbud.store import Event, RunStore

COMPANY, TENDER = "co-001", "t-0001"
SHA = "a" * 40
CATCHES = [_item("contract_vite", [f"block-{n}"]) for n in range(5)]
LENSES = sorted(p.parent.name for p in LENS_DIR.glob("*/SKILL.md"))
OLD_TOTAL, NEW_TOTAL, BID = 4_321_987.0, 1_234_567.0, 9_876_543.0


def _event(run_id: str, kind: str, blob: str, cost: float = 0.0) -> Event:
    return Event.model_validate(
        {
            "at": datetime.now(UTC),
            "company_id": COMPANY,
            "run_id": run_id,
            "kind": kind,
            "step": "s",
            "blob": blob,
            "cost_usd": cost,
        }
    )


def _record(run_id: str, cost: float, hits: tuple[str, ...] = ()) -> Path:
    """The run's folder under runs/, with one paid call and any cache hits."""
    store = RunStore(COMPANY)
    store.append_event(_event(run_id, "model_call", f"own-{run_id}", cost))
    for blob in hits:
        store.append_event(_event(run_id, "cache_hit", blob))
    return store.run_dir(run_id)


def _code(**changes: Any) -> dict[str, Any]:
    return {"harness_sha": SHA, "dirty": False} | changes


def _review(tender: Path, run_id: str, items: list[Item], cost: float = 8.0, lenses: list[str] = LENSES, **code: Any):
    run = tender / "runs" / run_id
    run.mkdir(parents=True)
    (run / "items.json").write_text(json.dumps([i.model_dump(mode="json") for i in items]))
    (run / "inputs.json").write_text(json.dumps({"arm": None}))
    record = {"code": _code(**code), "lenses": [{"lens_id": x} for x in lenses], "prefix_tokens": 1}
    (_record(run_id, cost) / "granskning.json").write_text(json.dumps(record))
    return run_id


def _calc(
    tender: Path, run_id: str, total: float, cost: float = 0.4, hits: tuple[str, ...] = (), **summary: Any
) -> str:
    out = tender / "kalkyl" / run_id
    out.mkdir(parents=True)
    body = {"frozen": True, "complete": True, "code": _code(), "catalog": "c", "inputs": {}, "posts": 24} | summary
    (out / "summary.json").write_text(json.dumps(body))
    totals = {"total": str(total), "assumed_total": str(total / 2)}
    (out / "result.json").write_text(json.dumps({"totals": totals}))
    _record(run_id, cost, hits)
    return run_id


def _calcs(tender: Path, totals: list[float], **kw: Any) -> list[str]:
    return [_calc(tender, f"k-{n}", total, **kw) for n, total in enumerate(totals)]


@pytest.fixture
def tender(data_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    sh.append_events(paths.ledger_path(COMPANY), [sh._assign(TENDER, sh.DEV, "test", ())])
    folder = paths.dev_tender_dir(COMPANY, TENDER)
    (folder / "labels").mkdir(parents=True)
    entries = [entry_from_item(item, "src", n, "p") for n, item in enumerate(CATCHES)]
    labels = folder / "labels" / "regression.json"
    labels.write_text(RegressionSet(company_id=COMPANY, tender_id=TENDER, entries=entries).model_dump_json())
    digest = hashlib.sha256(labels.read_bytes()).hexdigest()
    committed = dev.marks_file().read_text()
    real = tomllib.loads(committed)["granskning"]["regression_sha256"]
    marks = tmp_path / "dev.toml"
    marks.write_text(committed.replace(real, digest))
    monkeypatch.setattr(dev, "marks_file", lambda: marks)
    monkeypatch.setattr(dev, "same_engine", lambda sha, root=None: sha == SHA)
    monkeypatch.setenv("ANBUD_EVAL_LANE", "1")
    return folder


def _marks() -> dev.Marks:
    return dev.Marks.model_validate(tomllib.loads(dev.marks_file().read_text()))


def _status(report: dict[str, Any]) -> dict[str, str]:
    return {m["mark"]: m["status"] for m in report["marks"]}


def _score(reviews: tuple[str, ...] = (), arms: tuple[str, ...] = (), calcs: list[str] | None = None) -> dict[str, Any]:
    return dev.score_dev(_marks(), list(reviews), list(arms), calcs or [])


def test_the_committed_marks() -> None:
    marks = _marks()
    assert (marks.company_id, marks.tender_id) == (COMPANY, TENDER)
    g, k = marks.granskning, marks.kalkyl
    assert (g.known_catches, g.planted_seeds, g.planted_share, g.max_cost_usd) == (5, 2, 0.5, 15.0)
    assert (k.fresh_runs, k.max_spread, k.max_cost_usd) == (10, 0.10, 3.0)


def test_same_engine_ignores_the_evals_only(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        ident = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
        done = subprocess.run(["git", "-C", str(tmp_path), *ident, *args], capture_output=True, check=True, text=True)
        return done.stdout.strip()

    def commit(name: str, text: str) -> str:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
        git("add", "-A")
        git("commit", "-qm", "c")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    first = commit("src/anbud/kalkyl.py", "1")
    commit("lenses/a/SKILL.md", "1")
    ran = commit("config/kalkyl.toml", "1")
    commit("src/anbud/evals/dev.py", "1")
    commit("tests/test_a.py", "1")
    assert dev.same_engine(ran, tmp_path)
    assert not dev.same_engine(first, tmp_path)
    assert not dev.same_engine("b" * 40, tmp_path)  # no such commit
    assert not dev.same_engine(None, tmp_path) and not dev.same_engine("--help", tmp_path)
    for name in ("src/anbud/kalkyl.py", "lenses/a/SKILL.md", "config/kalkyl.toml"):
        before = git("rev-parse", "HEAD")
        commit(name, "2")
        assert not dev.same_engine(before, tmp_path), name


def test_fresh_means_every_call_was_the_runs_own() -> None:
    paid, own = _event("r", "model_call", "x", 1.0), _event("r", "cache_hit", "x")
    foreign = _event("r", "cache_hit", "y")
    assert dev.is_fresh([paid]) and dev.is_fresh([paid, own])  # a resumed run is still fresh
    assert not dev.is_fresh([paid, foreign]) and not dev.is_fresh([foreign]) and not dev.is_fresh([])


def test_spread_is_the_range_over_the_median() -> None:
    assert dev.spread([100.0, 90.0, 110.0]) == pytest.approx(0.2)
    assert dev.spread([100.0]) is None and dev.spread([]) is None and dev.spread([0.0, 0.0]) is None


def test_granskning_must_show_every_known_catch(tender: Path) -> None:
    good = _review(tender, "g-all", CATCHES)
    buried = [*CATCHES[:4], _item("contract_vite", ["block-4"], "capped")]
    bad = _review(tender, "g-buried", buried)
    before = sorted(tender.rglob("*"))
    assert _status(_score((good,)))["granskning known catches"] == "pass"
    report = _score((good, bad))  # one run short is a fail, whatever the other shows
    assert _status(report)["granskning known catches"] == "fail"
    assert [r["known_catches"]["surfaced"] for r in report["granskning"]] == [5, 4]
    assert report["granskning"][1]["known_catches"]["found"] == 5
    assert sorted(tender.rglob("*")) == before  # nothing written where the build lane reads


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"lenses": LENSES[:-1]}, "not every lens ran"),
        ({"dirty": True}, "not this checkout's engine code"),
        ({"harness_sha": "b" * 40}, "not this checkout's engine code"),
    ],
)
def test_a_cut_down_or_other_review_is_listed_but_measures_nothing(tender: Path, kw: dict[str, Any], why: str) -> None:
    report = _score((_review(tender, "g", CATCHES, cost=99.0, **kw),))
    assert report["granskning"][0]["why_not_counted"] == why
    assert report["granskning"][0]["known_catches"]["surfaced"] == 5
    assert set(_status(report).values()) == {"not measured"}


def test_the_known_catches_are_the_set_the_marks_name(tender: Path) -> None:
    run = _review(tender, "g", CATCHES)
    labels = tender / "labels" / "regression.json"
    labels.write_text(labels.read_text() + "\n")
    with pytest.raises(ScoreError, match="the set the marks"):
        _score((run,))


def test_cost_marks_take_the_dearest_run(tender: Path) -> None:
    runs = (_review(tender, "g-1", CATCHES, cost=15.0), _review(tender, "g-2", CATCHES, cost=2.0))
    calcs = _calcs(tender, [100.0, 100.0], cost=3.0)
    status = _status(_score(runs, calcs=calcs))
    assert status["granskning cost"] == status["kalkyl cost"] == "pass"
    over = (_review(tender, "g-3", CATCHES, cost=15.01),)
    status = _status(_score(runs + over, calcs=[*calcs, _calc(tender, "k-over", 100.0, cost=3.01)]))
    assert status["granskning cost"] == status["kalkyl cost"] == "fail"


def test_kalkyl_spread_needs_ten_fresh_runs_on_one_basis(tender: Path) -> None:
    runs = _calcs(tender, [100.0] * 8 + [95.0, 105.0])
    assert _status(_score(calcs=runs))["kalkyl spread"] == "pass"  # exactly 10%
    assert _status(_score(calcs=runs[:-1]))["kalkyl spread"] == "not measured"  # nine runs
    wide = _calc(tender, "k-wide", 106.0)
    assert _status(_score(calcs=[*runs, wide]))["kalkyl spread"] == "fail"
    other = _calc(tender, "k-other", 100.0, catalog="another")
    assert _status(_score(calcs=[*runs, other]))["kalkyl spread"] == "not measured"


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"hits": ("another-run",)}, "not fresh"),  # a rebuild whose record names no base run
        ({"base_run": "k-0"}, "not fresh"),
        ({"complete": False}, "not finished"),
        ({"frozen": False}, "not finished"),
        ({"code": {"harness_sha": "b" * 40, "dirty": False}}, "not this checkout's engine code"),
    ],
)
def test_a_kalkyl_run_that_doesnt_count_never_makes_ten(tender: Path, kw: dict[str, Any], why: str) -> None:
    runs = _calcs(tender, [100.0] * 9)
    report = _score(calcs=[*runs, _calc(tender, "k-x", 500.0, cost=50.0, **kw)])
    assert report["kalkyl"][-1]["why_not_counted"] == why
    assert _status(report)["kalkyl spread"] == "not measured"
    assert _status(report)["kalkyl cost"] == "pass"  # on the nine that count
    assert report["beside"]["kalkyl_spread"] == pytest.approx(4.0)  # every run given


def test_an_old_runs_missing_fields_dont_stop_the_scoring(tender: Path) -> None:
    run = _calc(tender, "k-old", 100.0, frozen=None, code={"harness_sha": "b" * 40, "dirty": False})
    (tender / "kalkyl" / run / "result.json").write_text(json.dumps({"totals": {"total": "100"}}))
    [scored] = _score(calcs=[run])["kalkyl"]
    assert scored["assumed_share"] is None and scored["why_not_counted"] == "not this checkout's engine code"


def _arm(tender: Path, out: Path, arm: str, run_id: str, flags: list[Any], placement: str) -> str:
    posts = _ingest((out / "arms" / ("unplanted" if arm == "unplanted" else "planted") / "calc.xlsx").read_bytes())
    items = [Item(flag=f, fingerprint=fingerprint(f), lenses=["x"], placement=placement) for f in flags]
    _review(tender, run_id, items)
    run = tender / "runs" / run_id
    prep = str(out / "arms" / arm / "prep")
    inputs = RunInputs(company_id=COMPANY, tender_id=TENDER, prep_dir=prep, calc_posts=posts, arm=f"x/{arm}")
    (run / "inputs.json").write_text(inputs.model_dump_json())
    (run / "flags.json").write_text(json.dumps([f.model_dump(mode="json") for f in flags]))
    return run_id


def _seed(tender: Path, data_root: Path, seed: int, placement: str) -> tuple[str, str]:
    out, key = _variant(data_root, seed=seed)
    posts = _ingest((out / "arms" / "planted" / "calc.xlsx").read_bytes())
    ids = {(p.sheet, p.row): p.id for p in posts}
    flags = [_perfect(p, ids) for p in key.plants]
    return (
        _arm(tender, out, "planted", f"p-{seed}", flags, placement),
        _arm(tender, out, "calc_only", f"c-{seed}", [], placement),
    )


@pytest.mark.parametrize(
    ("placement", "status"), [("shown", "pass"), ("shown_unpriced", "pass"), ("generic", "pass"), ("refuted", "fail")]
)
def test_a_planted_defect_counts_only_when_the_reader_sees_it(
    tender: Path, data_root: Path, placement: str, status: str
) -> None:
    one, two = _seed(tender, data_root, 2, placement), _seed(tender, data_root, 3, placement)
    report = _score(arms=one + two)
    assert _status(report)["granskning planted defects"] == status
    for variant in report["planted"]:
        assert variant["matched_by_any_flag"] == variant["both_controls_miss"] > 0
        assert variant["caught"] == (0 if status == "fail" else variant["both_controls_miss"])
    assert not list(tender.rglob("scores"))  # nothing written next to the answer key


def test_planted_defects_need_both_seeds_and_both_controls(tender: Path, data_root: Path) -> None:
    one, two = _seed(tender, data_root, 2, "shown"), _seed(tender, data_root, 3, "shown")
    assert _status(_score(arms=one))["granskning planted defects"] == "not measured"
    report = _score(arms=(*one, two[0]))  # the second seed has no calc-only run
    assert _status(report)["granskning planted defects"] == "not measured"
    assert report["planted"][1]["why_not_counted"] == "no calc-only control run"
    with pytest.raises(ScoreError, match="under --planted"):
        (tender / "runs" / one[0] / "items.json").write_text("[]")
        _score(reviews=(one[0],))


def test_exactly_half_the_planted_defects_pass() -> None:
    def status(*variants: tuple[int, int, int]) -> str:
        given = [{"seed": s, "both_controls_miss": n, "caught": c, "why_not_counted": None} for s, n, c in variants]
        return {m["mark"]: m["status"] for m in dev.judge(_marks(), [], given, [], [])}["granskning planted defects"]

    assert status((1, 4, 3), (2, 4, 1)) == "pass"  # pooled: 4 of 8
    assert status((1, 4, 3), (2, 5, 1)) == "fail"
    assert status((1, 0, 0), (2, 0, 0)) == "not measured"  # the controls catch everything
    assert status((1, 4, 4), (1, 4, 4)) == "not measured"  # one seed, twice


def test_a_planted_arms_cost_is_under_the_same_mark(tender: Path, data_root: Path) -> None:
    review = _review(tender, "g", CATCHES, cost=2.0)
    arms = _seed(tender, data_root, 2, "shown")
    assert _status(_score((review,), arms))["granskning cost"] == "pass"
    RunStore(COMPANY).append_event(_event(arms[0], "model_call", "more", 8.0))  # 16 in all
    assert _status(_score((review,), arms))["granskning cost"] == "fail"


def _old_run(name: str, total: float, **record: Any) -> None:
    run = paths.baseline_dir(COMPANY, TENDER) / name
    (run / "record").mkdir(parents=True)
    body = {"dry_run": False, "settings": {"x": 1}, "result": {"cost_usd": 1.8}} | record
    (run / "record" / "run.json").write_text(json.dumps(body))
    (run / "totals.json").write_text(json.dumps({"total_sek": total}))


def test_the_report_is_private_and_prints_no_total(
    tender: Path, data_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _old_run("matched", OLD_TOTAL)
    _old_run("unmatched", 1.0, settings=None)
    _old_run("dry", 1.0, dry_run=True)
    bid = paths.answers_dir(COMPANY, TENDER) / "bid.json"
    bid.parent.mkdir(parents=True)
    bid.write_text(json.dumps({"bid_sek": BID}))
    runs = _calcs(tender, [NEW_TOTAL] * 10)
    review = _review(tender, "g", CATCHES)
    before = sorted(tender.rglob("*"))
    argv = ["eval", "dev", COMPANY, TENDER, "--granskning", review, "--kalkyl", *runs]
    assert cli.main(argv) == 1  # every mark passes but the planted one, which isn't measured
    printed = capsys.readouterr().out
    assert "granskning planted defects: NOT MEASURED" in printed and "kalkyl spread: PASS" in printed
    for total in (OLD_TOTAL, NEW_TOTAL, BID):
        assert str(int(total)) not in printed.replace(",", "").replace("_", "")
    out = Path(printed.splitlines()[-1].removeprefix("report: "))
    assert out.parent == paths.predictions_dir(COMPANY) / "dev-check" / TENDER
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert sorted(tender.rglob("*")) == before
    report = json.loads(out.read_text())
    assert report["bid_sek"] == BID and [r["run_id"] for r in report["old_engine"]] == ["matched"]
    assert report["beside"]["kalkyl_over_old_engine"] == pytest.approx(NEW_TOTAL / OLD_TOTAL, abs=1e-4)
    assert report["beside"]["kalkyl_over_bid"] == pytest.approx(NEW_TOTAL / BID, abs=1e-4)
    assert len(report["marks_sha256"]) == 64


def test_only_a_person_or_the_eval_lane_and_only_this_tender(
    tender: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sh.append_events(paths.ledger_path(COMPANY), [sh._assign("t-0002", sh.HELDOUT, "test", ())])
    sh.append_events(paths.ledger_path(COMPANY), [sh._assign("t-0003", sh.DEV, "test", ())])
    assert cli.main(["eval", "dev", COMPANY, "t-0002"]) == 3
    assert cli.main(["eval", "dev", COMPANY, "t-0003"]) == 3
    assert "no marks are committed" in capsys.readouterr().err
    assert cli.main(["eval", "dev", COMPANY, TENDER]) == 1  # nothing given: nothing is measured
    monkeypatch.delenv("ANBUD_EVAL_LANE")
    assert cli.main(["eval", "dev", COMPANY, TENDER]) == 3
    assert "refused" in capsys.readouterr().err


def test_a_run_given_twice_is_refused(tender: Path) -> None:
    runs = _calcs(tender, [100.0] * 5)
    with pytest.raises(ScoreError, match="twice"):
        _score(calcs=runs + runs)
