"""`anbud eval dev <company> <tender>`: a dev tender's stored runs against the committed marks, at $0.

It calls no model and changes no run. The marks are `evals/thresholds/dev.toml`. The report goes to
`predictions/<co>/dev-check/<tender>/<time>.json`, never to `dev/`, because it holds the old engine's totals and the
customer's bid. That is also why only a person or the eval lane may run it. It prints ids, counts, ratios and costs
only, never a total.

A mark is measured only on runs that count:
- **finished;**
- **fresh:** the run paid for every call itself. A cache hit on another run's call makes it a rebuild, whatever its
  record says; a hit on its own earlier call is a resumed run;
- **as shipped:** a clean tree with the same engine code as this checkout (`same_engine`), and for Granskning every
  lens.

Other runs are scored and listed with the reason they don't count. Too few that count is "not measured", never a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from anbud import paths
from anbud.evals.planted.cli import ScoreError, arm_of, load_run, score_runs
from anbud.granskning import provenance
from anbud.granskning.regress import RegressionSet, check, load_items
from anbud.runguard import RunRefused, check_run_allowed, held_out_refusal
from anbud.store import Event, RunStore, StoreError, canonical, check_run_id, private_dirs

REFUSED = 3
_SHA = re.compile(r"[0-9a-f]{40}")
ENGINE_PATHS = ("src", "lenses", "config", ":(exclude)src/anbud/evals")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GranskningMarks(_Model):
    known_catches: int = Field(gt=0)
    regression_sha256: str
    planted_seeds: int = Field(gt=0)
    planted_share: float = Field(gt=0, le=1)
    max_cost_usd: float = Field(gt=0)


class KalkylMarks(_Model):
    fresh_runs: int = Field(gt=1)
    max_spread: float = Field(gt=0)
    max_cost_usd: float = Field(gt=0)


class Marks(_Model):
    company_id: str
    tender_id: str
    granskning: GranskningMarks
    kalkyl: KalkylMarks


def marks_file() -> Path:
    return paths.repo_root() / "evals" / "thresholds" / "dev.toml"


def same_engine(sha: str | None, root: Path | None = None) -> bool:
    """Whether the engine code at `sha` is this checkout's: src/ without the evals, lenses/ and config/. An unknown
    commit is not."""
    if not sha or not _SHA.fullmatch(sha):
        return False
    repo = str(root or paths.repo_root())
    diff = subprocess.run(
        ["git", "-C", repo, "diff", "--quiet", sha, "HEAD", "--", *ENGINE_PATHS], capture_output=True, timeout=60
    )
    return diff.returncode == 0


def is_fresh(events: Iterable[Event]) -> bool:
    """The run paid for every call itself; a hit on one of its own paid calls is a resumed run."""
    events = list(events)
    paid = {e.blob for e in events if e.kind == "model_call"}
    return bool(paid) and all(e.blob in paid for e in events if e.kind == "cache_hit")


def spread(totals: list[float]) -> float | None:
    """(highest - lowest) / median, or None when there is nothing to compare."""
    if len(totals) < 2 or median(totals) <= 0:
        return None
    return (max(totals) - min(totals)) / median(totals)


def _not_shipped(code: dict[str, Any], events: list[Event]) -> str | None:
    if not is_fresh(events):
        return "not fresh"
    if code.get("dirty") is not False or not same_engine(code.get("harness_sha")):
        return "not this checkout's engine code"
    return None


def _json(path: Path) -> Any:
    return json.loads(path.read_text())


def granskning_run(store: RunStore, tender: Path, run_id: str) -> dict[str, Any]:
    from anbud.granskning.lenses import LENS_DIR

    run_dir = tender / "runs" / check_run_id(run_id)
    if not (run_dir / "items.json").is_file():
        raise ScoreError("a Granskning run isn't finished")
    record = _json(store.run_dir(run_id) / "granskning.json")
    why = _not_shipped(record.get("code") or {}, store.events(run_id))
    if why is None and {x["lens_id"] for x in record["lenses"]} != {p.parent.name for p in LENS_DIR.glob("*/SKILL.md")}:
        why = "not every lens ran"
    return {
        "run_id": run_id,
        "cost_usd": round(store.run_spend(run_id), 4),
        "prefix_tokens": record.get("prefix_tokens"),
        "degraded": record.get("degraded"),
        "why_not_counted": why,
    }


def known_catches(marks: Marks, tender: Path, runs: list[dict[str, Any]]) -> None:
    """Adds each run's known catches to its record. In memory only: `regress()` writes next to the run."""
    path = tender / "labels" / "regression.json"
    if hashlib.sha256(path.read_bytes()).hexdigest() != marks.granskning.regression_sha256:
        raise ScoreError("the known catches aren't the set the marks were committed for")
    regression = RegressionSet.load(path)
    if (regression.company_id, regression.tender_id) != (marks.company_id, marks.tender_id):
        raise ScoreError("the known catches belong to another tender")
    if len(regression.entries) != marks.granskning.known_catches:
        raise ScoreError("the number of known catches isn't the marks'")
    for run in runs:
        result = check(regression, load_items(tender / "runs" / run["run_id"]), run["run_id"])
        run["known_catches"] = {k: result[k] for k in ("surfaced", "found", "entries", "not_surfaced", "not_found")}


def planted(tender: Path, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One score per variant, over its arms' runs, in memory only: `plant-score` writes next to the answer key."""
    by_id = {r["run_id"]: r for r in runs}
    variants: dict[Path, list[Path]] = {}
    for run_id in by_id:
        run_dir = tender / "runs" / run_id
        variant, _ = arm_of(load_run(run_dir)[0].prep_dir)
        if not variant.is_relative_to((tender / "planted").resolve()):
            raise ScoreError("a run read another tender's variant")
        variants.setdefault(variant, []).append(run_dir)
    out = []
    for _, run_dirs in sorted(variants.items()):
        key, report, _ = score_runs(run_dirs)
        clean = report["recall_clean"]["all"]
        arms = list(report["runs"].values())
        why = next((by_id[r]["why_not_counted"] for r in arms if by_id[r]["why_not_counted"]), None)
        if why is None and not report["complete"]:
            why = "no calc-only control run"
        out.append(
            {
                "seed": key.seed,
                "runs": report["runs"],
                "plants": len(report["plants"]),
                "both_controls_miss": clean["plants"],
                "caught": clean["seen"],
                "matched_by_any_flag": clean["caught"],  # refuted and hidden flags included
                "unresolved": clean["unresolved"],
                "controls": report["controls"],
                "unplanted": report["baseline"],
                "why_not_counted": why,
            }
        )
    return out


def kalkyl_run(store: RunStore, tender: Path, run_id: str) -> dict[str, Any]:
    out = tender / "kalkyl" / check_run_id(run_id)
    summary, totals = _json(out / "summary.json"), _json(out / "result.json")["totals"]
    total, assumed = float(totals["total"]), totals.get("assumed_total")  # the oldest runs have no assumed total
    why = "not fresh" if summary.get("base_run") else None
    why = why or _not_shipped(summary.get("code") or {}, store.events(run_id))
    if why is None and not (summary.get("frozen") and summary.get("complete")):
        why = "not finished"
    basis = [summary.get("inputs"), summary.get("catalog"), summary.get("recipe"), "group_pass" in summary]
    return {
        "run_id": run_id,
        "cost_usd": round(store.run_spend(run_id), 4),
        "cards": summary.get("cards"),  # page cards stored by an earlier run cost this one nothing
        "total_sek": total,
        "assumed_share": round(float(assumed) / total, 4) if assumed is not None and total else None,
        "posts": {
            name: summary.get(name)
            for name in ("posts", "posts_priced", "posts_missing_quantity", "posts_missing_price", "lines_not_handled")
        },
        "basis": hashlib.sha256(canonical(basis)).hexdigest()[:12],
        "why_not_counted": why,
    }


def old_engine(company_id: str, tender_id: str, root: Path | None = None) -> list[dict[str, Any]]:
    """The old engine's finished runs on matched settings."""
    runs = []
    for totals in sorted(paths.baseline_dir(company_id, tender_id, root).glob("*/totals.json")):
        record = _json(totals.parent / "record" / "run.json")
        if not record.get("dry_run") and record.get("settings"):
            cost, total = record["result"]["cost_usd"], _json(totals)["total_sek"]
            runs.append({"run_id": totals.parent.name, "cost_usd": cost, "total_sek": total})
    return runs


def _mark(name: str, limit: str, ok: bool | None, value: str) -> dict[str, Any]:
    return {
        "mark": name,
        "limit": limit,
        "status": "not measured" if ok is None else "pass" if ok else "fail",
        "value": value,
    }


def _cost_mark(engine: str, runs: list[dict[str, Any]], limit: float) -> dict[str, Any]:
    costs = [r["cost_usd"] for r in runs]
    value = f"highest ${max(costs):.2f} over {len(costs)} runs" if costs else "no run counts"
    return _mark(f"{engine} cost", f"at most ${limit:.2f} a run", max(costs) <= limit if costs else None, value)


def judge(
    marks: Marks, reviews: list[dict[str, Any]], variants: list[dict[str, Any]], arms: list[dict[str, Any]], calcs: Any
) -> list[dict[str, Any]]:
    """Every mark, on the runs that count. `reviews` are Granskning runs on the tender itself, `arms` on a variant."""
    g, k = marks.granskning, marks.kalkyl
    reviews = [r for r in reviews if not r["why_not_counted"]]
    arms = [r for r in arms if not r["why_not_counted"]]
    shown = [r["known_catches"]["surfaced"] for r in reviews]
    out = [
        _mark(
            "granskning known catches",
            f"{g.known_catches} of {g.known_catches} shown, in every run",
            min(shown) == g.known_catches if shown else None,
            f"{min(shown)} of {g.known_catches} in the lowest of {len(shown)} runs" if shown else "no run counts",
        )
    ]
    variants = [v for v in variants if not v["why_not_counted"]]
    seeds = len({v["seed"] for v in variants})
    plants, caught = sum(v["both_controls_miss"] for v in variants), sum(v["caught"] for v in variants)
    out.append(
        _mark(
            "granskning planted defects",
            f"at least {g.planted_share:.0%} of those both controls miss, over {g.planted_seeds} seeds",
            caught >= g.planted_share * plants if seeds >= g.planted_seeds and plants else None,
            f"{caught} of {plants} over {seeds} seeds",
        )
    )
    out.append(_cost_mark("granskning", reviews + arms, g.max_cost_usd))
    fresh = [r for r in calcs if not r["why_not_counted"]]
    found = spread([r["total_sek"] for r in fresh])
    same = len({r["basis"] for r in fresh}) == 1
    value = f"{found:.1%} over {len(fresh)} fresh runs" if found is not None else f"{len(fresh)} fresh runs"
    out.append(
        _mark(
            "kalkyl spread",
            f"at most {k.max_spread:.0%} of the median over {k.fresh_runs} fresh runs",
            found <= k.max_spread if found is not None and same and len(fresh) >= k.fresh_runs else None,
            value if same or not fresh else f"{value}, not all on the same inputs",
        )
    )
    out.append(_cost_mark("kalkyl", fresh, k.max_cost_usd))
    return out


def _median(values: list[float]) -> float | None:
    return median(values) if values else None


def _ratio(a: float | None, b: float | None) -> float | None:
    return round(a / b, 4) if a is not None and b else None


def beside(reviews: list[dict[str, Any]], calcs: list[dict[str, Any]], old: list[dict[str, Any]], bid: float | None):
    """Reported next to the marks, never a mark. Over every run given, counted or not."""
    new, was = _median([r["total_sek"] for r in calcs]), _median([r["total_sek"] for r in old])
    parts = [_median([r["cost_usd"] for r in runs]) for runs in (reviews, calcs)]
    return {
        "kalkyl_runs": len(calcs),
        "kalkyl_spread": spread([r["total_sek"] for r in calcs]),
        "old_engine_runs": len(old),
        "old_engine_spread": spread([r["total_sek"] for r in old]),
        "kalkyl_over_old_engine": _ratio(new, was),
        "kalkyl_over_bid": _ratio(new, bid),
        "old_engine_over_bid": _ratio(was, bid),
        "granskning_cost_usd": parts[0],
        "kalkyl_cost_usd": parts[1],
        "old_engine_cost_usd": _median([r["cost_usd"] for r in old]),
    }


def score_dev(
    marks: Marks, review_ids: list[str], planted_ids: list[str], kalkyl_ids: list[str], root: Path | None = None
) -> dict[str, Any]:
    if any(len(set(ids)) != len(ids) for ids in (review_ids + planted_ids, kalkyl_ids)):
        raise ScoreError("a run is given twice")
    company_id, tender_id = marks.company_id, marks.tender_id
    store = RunStore(company_id, root)
    tender = paths.dev_tender_dir(company_id, tender_id, root)
    reviews = [granskning_run(store, tender, r) for r in review_ids]
    for run in reviews:
        if _json(tender / "runs" / run["run_id"] / "inputs.json").get("arm"):
            raise ScoreError("a planted arm's run goes under --planted")
    if reviews:
        known_catches(marks, tender, reviews)
    arms = [granskning_run(store, tender, r) for r in planted_ids]
    variants = planted(tender, arms)
    calcs = [kalkyl_run(store, tender, r) for r in kalkyl_ids]
    old = old_engine(company_id, tender_id, root)
    bid_file = paths.answers_dir(company_id, tender_id, root) / "bid.json"
    bid = float(_json(bid_file)["bid_sek"]) if bid_file.is_file() else None
    return {
        "marks": judge(marks, reviews, variants, arms, calcs),
        "beside": beside(reviews, calcs, old, bid),
        "granskning": reviews,
        "planted": variants,
        "planted_runs": arms,
        "kalkyl": calcs,
        "old_engine": old,
        "bid_sek": bid,
    }


def write_report(company_id: str, tender_id: str, report: dict[str, Any], root: Path | None = None) -> Path:
    folder = paths.predictions_dir(company_id, root) / "dev-check" / tender_id
    private_dirs(folder)
    out = folder / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}.json"
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps(report, indent=1, sort_keys=True).encode())
        os.fsync(f.fileno())
    return out


def _print(report: dict[str, Any]) -> None:
    for m in report["marks"]:
        print(f"{m['mark']}: {m['status'].upper()} ({m['value']}; mark: {m['limit']})")
    for run in report["granskning"] + report["planted_runs"] + report["kalkyl"]:
        catches = run.get("known_catches")
        parts = [f"${run['cost_usd']:.2f}"]
        if catches:
            parts.append(f"known catches {catches['surfaced']} shown, {catches['found']} found of {catches['entries']}")
        if "posts" in run:
            parts += [f"{v} {k}" for k, v in run["posts"].items()] + [f"assumed share {run['assumed_share']}"]
        if run["why_not_counted"]:
            parts.append(f"not counted: {run['why_not_counted']}")
        print(f"  {run['run_id']}: {', '.join(parts)}")
    for v in report["planted"]:
        why = f", not counted: {v['why_not_counted']}" if v["why_not_counted"] else ""
        print(
            f"  seed {v['seed']}: {v['plants']} planted, {v['both_controls_miss']} both controls miss, {v['caught']} "
            f"caught, {v['matched_by_any_flag']} matched by any flag, {v['unresolved']} unresolved{why}"
        )
    print("beside the marks, never a target (every run given, counted or not):")
    for name, value in report["beside"].items():
        print(f"  {name}: {round(value, 4) if isinstance(value, float) else value}")


def dev_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="anbud eval dev", description="stored dev runs against the committed marks")
    parser.add_argument("company_id")
    parser.add_argument("tender_id")
    parser.add_argument("--granskning", nargs="+", default=[], metavar="RUN", help="runs on the tender itself")
    parser.add_argument("--planted", nargs="+", default=[], metavar="RUN", help="runs on planted variants' arms")
    parser.add_argument("--kalkyl", nargs="+", default=[], metavar="RUN")
    args = parser.parse_args(argv)
    refusal = held_out_refusal()
    if refusal:
        print(f"anbud eval dev: refused: {refusal}", file=sys.stderr)
        return REFUSED
    try:
        if check_run_allowed(args.company_id, args.tender_id) != "dev":
            raise RunRefused("dev tenders only")
        raw = marks_file().read_bytes()
        marks = Marks.model_validate(tomllib.loads(raw.decode()))
        if (marks.company_id, marks.tender_id) != (args.company_id, args.tender_id):
            raise ScoreError("no marks are committed for this tender")
        report = score_dev(marks, args.granskning, args.planted, args.kalkyl)
        state = provenance.git_state()
        report |= {
            "marks_sha256": hashlib.sha256(raw).hexdigest(),
            "harness": {"sha": state.sha, "dirty": state.dirty},
        }
        out = write_report(args.company_id, args.tender_id, report)
    except (RunRefused, ScoreError, StoreError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, RunRefused | ScoreError | StoreError) else type(exc).__name__
        print(f"anbud eval dev: stopped: {reason}", file=sys.stderr)
        return REFUSED
    _print(report)
    print(f"report: {out}")
    return 0 if all(m["status"] == "pass" for m in report["marks"]) else 1
