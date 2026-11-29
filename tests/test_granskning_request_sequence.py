"""One whole Granskning run on a fixed input, pinned: every model request, in the order it is made and with its step,
and the bytes of the main output files. `test_request_pins.py` pins the map's first request, by part, and each lens's
first message. These pins also cover what follows: a lens's tool results, a lens repair, the three focused checks with a
repair each, the model merge, and the verifier with a verdict repair. A change that should leave a run alone leaves
every pin here alone.

A request pin is the whole request, so a change to the shared system blocks or tools moves every step that sends them,
and a change to a first message moves that step's later turns too. The failure names each step that moved, in order.
`test_request_pins.py` says what to do when a pin moves.

The order is fixed by `--concurrency 1`, and the calc's post ids by the workbook's fixed bytes. The run's salt is random
even with a fixed run id, but it only draws the verifier's sample from below its cut, and every flag here is above it.
Page-card requests are left out: the page-card tests pin them. The tender is the pipeline test's, with one more
document, its own calc and a customer recipe, all invented. Scripted SDK, $0.

Each test names the one-line mutations it catches; each was made on its own, seen to fail the test, and reverted."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from granskning_fakes import ScriptedSDK, first_text, reply, usage
from openpyxl import Workbook
from test_granskning_pipeline import PRESENCE_FLAG, clean_tree, script, tender  # noqa: F401 - fixtures
from test_request_pins import MOVED, _fixed_bytes, _sha

from anbud import cli, model_client
from anbud.granskning.calc import load_calc
from anbud.granskning.outlet_recipe import recipe_path
from anbud.granskning.page_cards import SYSTEM as CARDS_SYSTEM
from anbud.store import RunStore, canonical

RUN = "t-0001-sequence"

# Every request but the page cards', in order: its step, and the sha256 of its canonical JSON, first 12 hex digits.
REQUEST_PINS = {
    "map/t1": "ce653c2d81dc",
    "lens:contract_terms/t1": "c8f87cfa62d5",
    "lens:document_conflicts/t1": "7696b27024e4",
    "lens:generic_scope/t1": "104834f77c90",
    "lens:missing_documents/t1": "e5381492bb18",
    "lens:occupied_building/t1": "fd7dee87bd7e",
    "lens:quantities_hours/t1": "8fb5dfdc27df",
    "lens:quantities_hours/t2": "67b1e7156d96",  # five read tools' results
    "lens:regulation/t1": "afb4291e58e3",
    "lens:regulation/t2": "0b4a245c718c",  # the lens repair
    "lens:trade_boundaries/t1": "1a393038e60f",
    "check_zero_rows/b1/t1": "165d584afee8",
    "check_zero_rows/b1/t2": "a56e61443277",  # each check's t2 is its repair
    "check_space_rules/t1": "7f32b051939a",
    "check_space_rules/t2": "d389e2cb46f1",
    "check_outlet_recipe/t1": "c45785bd9557",
    "check_outlet_recipe/t2": "96cf4dc164a3",
    "merge": "ee92b641e033",
    "verify:d5d4d884f718d093/t1": "ff481d99b333",
    "verify:89db92b2f16ca00c/t1": "560ed756f46f",
    "verify:f55573eb777cb82b/t1": "28c23a081903",
    "verify:f55573eb777cb82b/t2": "ba2b0a9961ac",  # the verdict repair
    "verify:808c0276c73e582b/t1": "f9e428e1580d",
    "verify:f3217117ca51a781/t1": "04b80509caee",
    "verify:6602cc4e77577f3e/t1": "6d2537c16d4d",
    "verify:ac7bf56bb7d20e6b/t1": "cb68cf8046dd",
}
# The sha256 of each output file's bytes, first 12 hex digits.
OUTPUT_PINS = {
    "flags.json": "245e86e8921a",
    "items.json": "36a3964f08f1",
    "kronor.json": "7731f2d1fb18",
}

DOC = "dddddddddddd"
STANDARD = "TS 123 45 67"  # invented
TEXTS = [
    "Uttag i lägenheter",
    f"Antal uttag per rumstyp utförs enligt {STANDARD} avsnitt 4.",
    "Huset har 10 lägenheter av typ 2 rok med ett sovrum vardera.",
    "I samtliga förråd monteras ett vägguttag per utrymme.",
    "Förråd 1 och Förråd 2 ligger i källaren.",
    "Kabelstege i källaren ingår i elentreprenaden.",
]
RECIPE = 'source = "entered by customer"\n\n[rooms."sovrum"]\n"dubbeluttag" = 3\n'
CALC = [
    ["Benämning", "Antal", "Enhet", "À-pris", "Summa"],
    ["Timpris montör", 1, "tim", 700, 700],
    ["Trapphusarmatur", 35, "st", 900, 31500],
    ["Kabelstege källare", 0, "m", 250, 0],
    ["Vägguttag förråd", 1, "st", 400, 400],
    ["Dubbeluttag sovrum", 20, "st", 300, 6000],
]
READS = [
    ("search_blocks", {"query": "närvarostyrning"}),
    ("read_blocks", {"ids": ["bbbbbb-000002", "dddddd-000004"]}),
    ("outline", {}),
    ("calc_posts", {"filter": "trapphusarmatur"}),
    ("catalog_search", {"query": "närvarogivare"}),
]
WRONG_QUOTE = "Den här meningen står inte i handlingarna."


def _cite(n: int, quote: str) -> dict[str, str]:
    return {"block_id": f"{DOC[:6]}-{n:06d}", "quote": quote}


def _check_answers(posts: dict[str, str]) -> dict[str, Callable[[str | None], dict[str, Any]]]:
    """Each focused check's answer, by a phrase of its first message. Given a wrong quote it uses that one instead, so
    the check asks for its repair. `posts`: calc post ids by text."""
    ladder, rule, trigger = TEXTS[5].rstrip("."), TEXTS[3].rstrip("."), f"enligt {STANDARD} avsnitt 4"

    def zero(wrong: str | None) -> dict[str, Any]:
        row = {"post_id": posts["Kabelstege källare"], "status": "contradicted", **_cite(6, wrong or ladder)}
        return {"posts": [row]}

    def space(wrong: str | None) -> dict[str, Any]:
        found = {"item": "vägguttag", "per_space": 1, "space_types": ["förråd"], "rule": _cite(4, wrong or rule)}
        spaces = [{"name": name, **_cite(5, name)} for name in ("Förråd 1", "Förråd 2")]
        return {"rules": [{**found, "post_id": posts["Vägguttag förråd"], "spaces": spaces}]}

    def outlet(wrong: str | None) -> dict[str, Any]:
        rooms = {"room_type": "sovrum", "apartment_type": "2 rok", "apartments": 10, "per_apartment": 1}
        mapped = {"room_type": "sovrum", "item_kind": "dubbeluttag", "per": "total"}
        return {
            "trigger": {**_cite(2, wrong or trigger), "standard": STANDARD, "clause": "avsnitt 4"},
            "rooms": [{**rooms, **_cite(3, "10 lägenheter av typ 2 rok med ett sovrum vardera")}],
            "mapping": [{"post_id": posts["Dubbeluttag sovrum"], **mapped}],
        }

    return {
        "Check calc rows that are zero": zero,
        "set a count per space": space,
        "Check the outlet recipe per room type": outlet,
    }


def _sequence_script(posts: dict[str, str]) -> Callable[[dict[str, Any]], Any]:
    """The pipeline test's script (it repairs the regulation lens and merges the two vite flags), and on top of it one
    turn of read tools in a lens, a repair in each focused check and a repair of one verdict."""
    checks = _check_answers(posts)

    def answer(params: dict[str, Any]) -> Any:
        if params["system"] == CARDS_SYSTEM:
            return script(params)
        text, first_turn = first_text(params), len(params["messages"]) == 1
        for phrase, check in checks.items():
            if phrase in text:
                found = json.dumps(check(WRONG_QUOTE if first_turn else None), ensure_ascii=False)
                return reply(f"```json\n{found}\n```", use=usage(read=40_000))
        if "review lens `quantities_hours`" in text and first_turn:
            return reply(*READS, use=usage(read=40_000))
        if "You are the verifier" in text and PRESENCE_FLAG["claim"] in text and first_turn:
            verdict = script(params).content[0].input
            return reply(("submit_verdict", {**verdict, "covered_by_calc": True}))  # without the calc post: a repair
        return script(params)

    return answer


def _run(base: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """One full run: each request's step and hash, in order, and each main output file's hash."""
    kinds = ["heading"] + ["paragraph"] * (len(TEXTS) - 1)
    blocks = [
        {"id": f"{DOC[:6]}-{n:06d}", "doc_id": DOC, "kind": kind, "text": text, "page": 1, "line": n}
        for n, (kind, text) in enumerate(zip(kinds, TEXTS, strict=True), 1)
    ]
    with (base / "prep" / "blocks.jsonl").open("a", encoding="utf-8") as f:
        f.writelines(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks)
    documents = json.loads((base / "prep" / "documents.json").read_text())
    added = {"doc_id": DOC, "kind": "pdf", "paths": ["inbox/Rambeskrivning el.pdf"], "pages": [{}]}
    documents.append({**added, "blocks": len(blocks), "tiles": 0})
    (base / "prep" / "documents.json").write_text(json.dumps(documents))

    wb = Workbook()
    wb.active.title = "Kalkyl"
    for row in CALC:
        wb.active.append(row)
    wb.save(base / "calc" / "kalkyl.xlsx")
    _fixed_bytes(base / "calc" / "kalkyl.xlsx")
    recipe = recipe_path("co-001")
    recipe.parent.mkdir(parents=True, exist_ok=True)
    recipe.write_text(RECIPE, encoding="utf-8")

    sdk = ScriptedSDK(_sequence_script({p.text: p.id for p in load_calc(base / "calc")}))
    monkeypatch.setattr(model_client, "keychain_key", lambda **_: "sk-test")
    monkeypatch.setattr(model_client, "make_sdk_client", lambda config, key: sdk)
    assert cli.main(["run", "co-001", "t-0001", "--run-id", RUN, "--concurrency", "1"]) == 0

    # The run's log names each call's step and the stored request, which must be the one the SDK was sent.
    calls = [e for e in RunStore("co-001").events(RUN) if e.kind == "model_call"]
    assert [e.request_blob for e in calls] == [hashlib.sha256(canonical(p)).hexdigest() for p in sdk.sent]
    sent = zip(calls, sdk.sent, strict=True)
    requests = [(call.step, _sha(params)) for call, params in sent if params["system"] != CARDS_SYSTEM]
    files = {
        name: hashlib.sha256((base / "runs" / RUN / name).read_bytes()).hexdigest()[:12]
        for name in ("flags.json", "items.json", "kronor.json")
    }
    return requests, files


def test_every_request_of_a_full_run_is_pinned_in_order(
    tender: Path,  # noqa: F811 - the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutations, one word each, and the steps each one moves:
    - `You merge near-duplicate` -> `You join near-duplicate` in `merge.MERGE_SYSTEM`: the merge, and nothing else.
    - `one short sentence; code` -> `one brief sentence; code` in `zero_rows.zero_message`: both turns of the zero-row
      check, since its repair turn sends the first message again.
    - `Answer again with` -> `Reply again with` in `check_loop.repair_text`: the repair turn of all three checks, and
      none of their first turns.
    - `Your job is to refute it` -> `Your task is to refute it` in `verify.verifier_message`: every verifier turn."""
    requests, _ = _run(tender, monkeypatch)
    assert [step for step, _ in requests] == list(REQUEST_PINS), f"the steps or their order changed: {MOVED}"
    moved = [step for step, sha in requests if sha != REQUEST_PINS[step]]
    assert not moved, f"{moved}: {MOVED}"


def test_the_main_outputs_of_a_full_run_are_pinned(
    tender: Path,  # noqa: F811 - the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutation: `ordered = ranked.shown + ranked.unpriced` -> `ordered = ranked.unpriced + ranked.shown` in
    `pipeline.run_pipeline`: all three files list the findings in that order. No request moves."""
    _, files = _run(tender, monkeypatch)
    moved = sorted(name for name in OUTPUT_PINS.keys() | files.keys() if OUTPUT_PINS.get(name) != files.get(name))
    assert not moved, f"{moved}: what the run writes for a fixed input and fixed answers changed"
