"""The Granskning report shows findings and questions, and no amount: not a price, not what it was computed from, and
not a count a focused check calculated. The saved files still hold the amounts, and the lists keep their findings and
order.

Every hidden value is a number of its own (`Hidden`), searched for in the page and in every sheet of the saved workbook,
hidden sheets too. The reports come from `finish`, so the calc rows reach them the way a run's do. The expected texts
are written out here, not imported. Everything is invented; $0.

Each test names the one-line mutation it catches; each was made, seen to fail the test, and reverted."""

from __future__ import annotations

import html
import io
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from _granskning_synth import catalog, corpus
from openpyxl import Workbook, load_workbook
from test_granskning_pipeline import clean_tree, tender  # noqa: F401 - fixtures
from test_granskning_request_sequence import OUTPUT_PINS, RUN, _run

from anbud.granskning.checks import ChecksReport, _recipe_text, _space_text
from anbud.granskning.contracts import CalcPost
from anbud.granskning.finish import finish
from anbud.granskning.items import Item, Kronor
from anbud.granskning.outlet_recipe import RecipeRow, RecipeSection
from anbud.granskning.report import Column, Report, build_workbook, column_keys, render_html
from anbud.granskning.space_rules import SpaceRule
from anbud.models import Citation, Flag, FormulaInput, MoneyBasis, Verdict

AMOUNT = "Belopp visas inte: underlaget för mängd, timmar eller villkor är inte kontrollerat."
VERIFIED = "Verifieringen gäller fyndet, inte mängd, timmar eller belopp."
ORDER = "Ordningen i den första listan bygger på en intern uppskattning som inte visas."
OUTSIDE = "Utanför listorna efter intern uppskattning; storleken är inte bedömd"
QUESTIONS = {
    "missing_post": "Finns arbetet redan i kalkylen? Om inte, vilken mängd eller hur många timmar behövs?",
    "quantity_gap": "Vilken total mängd behövs?",
    "hours_gap": "Hur många timmar behövs totalt?",
    "contract_formula": "Vilka villkor och antaganden ska kostnaden räknas på?",
}
OWN = "Kalkylens egna uppgifter:"

FLAG_SHEETS = ("Flaggor", "Krav utan prisuppgift", "Generiska", "Loggade", "Alla flaggor")
BLANK = ("kronor_low", "kronor_high", "kronor_basis", "default_catalog", "minor", "score")
OLD_KEYS = [
    "fingerprint",
    "lenses",
    "claim_type",
    "claim",
    "citations",
    "absence",
    "reference_rule",
    "kronor_low",
    "kronor_high",
    "kronor_basis",
    "default_catalog",
    "contractual_exposure",
    "minor",
    "verification",
    "verdict",
    "electrical_scope",
    "covered_by_calc",
    "calc_post",
    "would_be_wrong_if",
    "score",
    "placement",
]
PLACEMENTS = ("shown", "shown_unpriced", "generic", "minor", "refuted", "covered", "capped", "zero")
FORMULAS = {
    "vite_per_week": ("weeks", "per_week", "cap"),
    "security": ("contract_sum", "percent", "months"),
    "index_drift": ("material_amount", "change_percent"),
    "wage_step": ("hours", "increase_per_hour"),
}
KINDS = [("missing_post", None), ("quantity_gap", None), ("hours_gap", None)]
KINDS += [("contract_formula", formula) for formula in FORMULAS]
QUOTE = "Byggström tillhandahålls av beställaren"
ROW = CalcPost(id="calc-1", sheet="Blad A", row=7, text="Uttag", quantity=35, unit="st", hours=9)


class Hidden:
    """Hands out internal values, each a number of its own, and finds any of them in a text, however it's grouped."""

    def __init__(self) -> None:
        self.numbers: list[int] = []

    def number(self) -> float:
        self.numbers.append(61003 + 7 * len(self.numbers))
        return float(self.numbers[-1])

    def text(self) -> str:
        return f"dold{self.number():.0f}"

    def found(self, text: str) -> list[int]:
        joined = re.sub(r"(?<=\d)[\s.,](?=\d{3}(?!\d))", "", text)
        return [n for n in self.numbers if str(n) in text or str(n) in joined]

    def basis(self, kind: str, formula: str | None = None) -> MoneyBasis:
        return MoneyBasis(
            kind=kind,
            post_ref=ROW.id,
            item=self.text(),
            catalog_id=self.text(),
            quantity=self.number(),
            unit=self.text(),
            hours=self.number(),
            formula=formula,
            formula_inputs=[FormulaInput(name=n, value=self.number()) for n in FORMULAS.get(formula or "", ())],
        )


def _flag(basis: MoneyBasis, claim: str = "Ett påstående.", **kw: Any) -> Flag:
    cites = [Citation(block_id="aaa111-000004", quote=QUOTE)]
    return Flag(lens_id="contract", claim_type="t", claim=claim, citations=cites, money_basis=basis, **kw)


def _verdict(verdict: str, **kw: Any) -> Verdict:
    fields = {"electrical_scope": True, "covered_by_calc": False, "would_be_wrong_if": "En annan handling.", **kw}
    return Verdict(fingerprint="x", verdict=verdict, **fields)


def _item(name: str, basis: MoneyBasis, placement: str = "shown", **kw: Any) -> Item:
    """`name` is the finding's id: no digits, so no hidden number can turn up in it."""
    kw.setdefault("flag", _flag(basis))
    return Item(fingerprint=name, lenses=["contract"], placement=placement, **kw)


def _report(items: Sequence[Item] = (), posts: Sequence[CalcPost] = (), **update: Any) -> Report:
    """An empty run's report from `finish`, with its calc rows, and each item in the list its placement says."""
    done = finish(
        run_id="run-a",
        company_id="co-001",
        tender_id="t-0001",
        results=[],
        corpus=corpus(),
        calc_posts=list(posts),
        system_blocks=[],
        verifier_loop=lambda **_: None,
        out_dir=None,
        seed="run-a",
        catalog=catalog(),
    )
    placed: dict[str, list[Item]] = {"shown": [], "unpriced": [], "generic": [], "logged": []}
    for item in items:
        name = {"shown": "shown", "shown_unpriced": "unpriced", "generic": "generic"}.get(item.placement or "")
        placed[name or "logged"].append(item)
    return done.report.model_copy(update={**placed, **update})


def _saved(report: Report) -> Workbook:
    buf = io.BytesIO()
    build_workbook(report).save(buf)
    return load_workbook(buf)


def _texts(page: str, wb: Workbook) -> dict[str, str]:
    """Everything a reader can open: the page, and every cell of every sheet, hidden sheets too."""
    sheets = {ws.title: [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None] for ws in wb}
    assert "_nycklar" in sheets and wb["_nycklar"].sheet_state == "hidden"
    return {"page": html.unescape(page), **{title: "\n".join(cells) for title, cells in sheets.items()}}


def _cards(page: str) -> dict[str, str]:
    """Finding id -> its card's HTML, in the page's order."""
    found = re.finditer(r'<div class="flag">\n<h3>\d+\. .*?<p class="muted">Id ([^<]+)</p></div>', page, flags=re.S)
    return {m.group(1): m.group(0) for m in found}


def _cells(wb: Workbook, sheet: str, key: str) -> dict[str, Any]:
    """Finding id -> its cell in the column `key`, in the sheet's order."""
    keys, ws = column_keys(wb, sheet), wb[sheet]
    rows = range(2, ws.max_row + 1)
    return {ws.cell(row=r, column=keys["fingerprint"]).value: ws.cell(row=r, column=keys[key]).value for r in rows}


def _tables(page: str) -> list[list[list[str]]]:
    """Every HTML table as rows of cell texts, the header first."""
    rows = [re.findall(r"<tr>(.*?)</tr>", t, flags=re.S) for t in re.findall(r"<table>(.*?)</table>", page, flags=re.S)]
    return [[[html.unescape(c) for c in re.findall(r"<t[hd]>(.*?)</t[hd]>", r, flags=re.S)] for r in t] for t in rows]


def _both_tables(report: Report, sheet: str) -> list[dict[str, str]]:
    """A check table's rows by header, after checking that the page and the workbook show the same."""
    ws = _saved(report)[sheet]
    header = [c.value for c in ws[1]]
    shown = next(t for t in _tables(render_html(report)) if t[0] == header)
    cells = [[("" if c.value is None else str(c.value)) for c in row] for row in ws.iter_rows(min_row=2)]
    assert cells[: len(shown) - 1] == shown[1:]
    return [dict(zip(header, row, strict=True)) for row in shown[1:]]


# 1. No amount, whatever the basis, the verdict, the price or the list.


@pytest.mark.parametrize("outcome", ["none", "confirmed", "partly", "refuted", "corrected"])
@pytest.mark.parametrize(("kind", "formula"), KINDS)
def test_no_internal_value_is_in_the_page_or_any_sheet(kind: str, formula: str | None, outcome: str) -> None:
    """Mutation: the `score` column's blank cells -> `round(i.score)` in `report.FLAG_COLUMNS`."""
    hidden = Hidden()
    items = []
    for n, (placement, priced) in enumerate((p, priced) for p in PLACEMENTS for priced in (True, False)):
        verdict = None
        if outcome == "corrected":
            verdict = _verdict("partly", corrected_money_basis=hidden.basis(kind, formula))
        elif outcome != "none":
            verdict = _verdict(outcome)
        kronor = Kronor(
            priced=priced,
            point=hidden.number(),
            low=hidden.number(),
            high=hidden.number(),
            basis=hidden.basis(kind, formula),
            label=hidden.text(),
            catalog=hidden.text(),
            default_catalog=True,
            reason=None if priced else hidden.text(),
        )
        own, sources = hidden.basis(kind, formula), [_flag(hidden.basis(kind, formula)) for _ in range(2)]
        extra = {"kronor": kronor, "verdict": verdict, "source_flags": sources, "score": hidden.number()}
        items.append(_item(f"fynd{chr(ord('a') + n)}", own, placement, minor=placement == "minor", **extra))
    report = _report(items, [ROW], materiality_sek=hidden.number())
    page, wb = render_html(report), _saved(report)
    texts = _texts(page, wb)
    assert {where: hidden.found(text) for where, text in texts.items() if hidden.found(text)} == {}
    # The catalog's label isn't shown anywhere: it can include an hourly rate.
    assert [where for where, text in texts.items() if "Syntetisk katalog" in text] == []
    assert "Estims standard" not in texts["page"]
    for sheet in FLAG_SHEETS:
        for key in BLANK:
            assert set(_cells(wb, sheet, key).values()) == {None}, (sheet, key)
    cards = _cards(page)
    assert list(cards) == ["fynda", "fyndb", "fyndc", "fyndd", "fynde", "fyndf"]  # shown, unpriced, generic
    assert all(f">{AMOUNT}<" in card for card in cards.values())


# 2. One fixed question, from the finding's own money basis.


def _asked(item: Item, posts: Sequence[CalcPost] = ()) -> str:
    """The question a shown finding asks, after checking that its card and its row in the workbook agree."""
    report = _report([item], posts)
    asked = _cells(_saved(report), "Flaggor", "amount_question")[item.fingerprint]
    assert f">{html.escape(asked)}<" in _cards(render_html(report))[item.fingerprint]
    assert _cells(_saved(report), "Alla flaggor", "amount_question")[item.fingerprint] == asked
    return asked


@pytest.mark.parametrize("kind", QUESTIONS)
def test_the_question_comes_from_the_findings_own_basis_only(kind: str) -> None:
    """Mutation: `basis = item.flag.money_basis` -> `basis = item.kronor.basis` in `report.amount_question`."""
    other = MoneyBasis(kind="hours_gap" if kind != "hours_gap" else "quantity_gap", post_ref=ROW.id)
    item = _item(
        "fynda",
        MoneyBasis(kind=kind, item="12 st uttag, 3 tim"),
        kronor=Kronor(priced=True, point=1, low=1, high=1, basis=other),
        verdict=_verdict("partly", corrected_money_basis=other),
        source_flags=[_flag(other), _flag(other)],
    )
    assert _asked(item, [ROW]) == QUESTIONS[kind]


@pytest.mark.parametrize(
    ("kind", "row", "own"),
    [
        ("quantity_gap", ROW, "blad Blad A, rad 7, mängd 35 st"),
        ("hours_gap", ROW, "blad Blad A, rad 7, timmar 9"),
        ("quantity_gap", ROW.model_copy(update={"quantity": 0.0}), "blad Blad A, rad 7, mängd 0 st"),
        ("hours_gap", ROW.model_copy(update={"hours": 0.0}), "blad Blad A, rad 7, timmar 0"),
        ("quantity_gap", ROW.model_copy(update={"quantity": None}), "blad Blad A, rad 7"),  # no unit on its own
        ("hours_gap", ROW.model_copy(update={"hours": None}), "blad Blad A, rad 7"),
        ("quantity_gap", ROW.model_copy(update={"unit": None}), "blad Blad A, rad 7, mängd 35"),
        ("quantity_gap", ROW.model_copy(update={"sheet": None}), "rad 7, mängd 35 st"),
        ("quantity_gap", ROW.model_copy(update={"row": None}), "blad Blad A, mängd 35 st"),
        ("quantity_gap", ROW.model_copy(update={"quantity": 1234567.5}), "blad Blad A, rad 7, mängd 1234567.5 st"),
        ("hours_gap", ROW.model_copy(update={"hours": 0.004}), "blad Blad A, rad 7, timmar 0.004"),
        ("quantity_gap", CalcPost(id=ROW.id, text="Uttag"), None),  # a row with nothing known about it
        ("quantity_gap", ROW.model_copy(update={"id": "calc-2"}), None),  # the finding's row isn't in the calc
        ("hours_gap", ROW.model_copy(update={"id": "calc-2"}), None),
        ("missing_post", ROW, None),  # only the two gap kinds name a row
        ("contract_formula", ROW, None),
    ],
)
def test_a_gap_question_adds_the_calcs_own_row_and_makes_nothing_up(kind: str, row: CalcPost, own: str | None) -> None:
    """Mutation: `if value is not None:` -> `if value:` in `report.amount_question`: a real 0 disappears."""
    basis = MoneyBasis(kind=kind, post_ref=ROW.id, quantity=61, hours=62, unit="m")
    assert _asked(_item("fynda", basis), [row]) == QUESTIONS[kind] + (f" {OWN} {own}." if own else "")


def test_calc_text_in_a_question_is_escaped_and_stays_text() -> None:
    """Mutation: `_e(question)` -> `question` in `report._flag_html`."""
    row = ROW.model_copy(update={"sheet": "<b>K</b>", "unit": '=HYPERLINK("x")'})
    report = _report([_item("fynda", MoneyBasis(kind="quantity_gap", post_ref=ROW.id))], [row])
    page, ws = render_html(report), _saved(report)["Flaggor"]
    assert "<b>K</b>" not in page and "&lt;b&gt;K&lt;/b&gt;" in page
    cell = ws.cell(row=2, column=column_keys(_saved(report), "Flaggor")["amount_question"])
    assert cell.data_type == "s" and "<b>K</b>" in cell.value and "=HYPERLINK" in cell.value


@pytest.mark.parametrize("placement", PLACEMENTS)
@pytest.mark.parametrize("verdict", [_verdict("refuted"), _verdict("confirmed", covered_by_calc=True)])
def test_refuted_and_covered_findings_ask_nothing(verdict: Verdict, placement: str) -> None:
    """Mutation: `or item.verdict.covered_by_calc` removed in `report.amount_question`."""
    items = [_item(f"fynd{kind[0]}", MoneyBasis(kind=kind), placement, verdict=verdict) for kind in QUESTIONS]
    report = _report(items, [ROW])
    texts = _texts(render_html(report), _saved(report))
    assert [where for where, text in texts.items() for q in QUESTIONS.values() if q in text] == []
    assert "amount_question" in column_keys(_saved(report), "Loggade")


# 3 and 4. Lists, labels, notes and verdicts.


def test_the_introduction_and_the_list_names_say_nothing_about_size() -> None:
    """Mutation: `Fynd utan intern uppskattning (` -> `Krav utan prisuppgift (` in `report.render_html`."""
    basis = MoneyBasis(kind="hours_gap", hours=5)
    items = [_item(f"fynd-{p}", basis, p) for p in PLACEMENTS]
    page = render_html(_report(items, max_shown=5, max_unpriced_shown=4))
    top = page[: page.index("<h2>")]
    assert f">{VERIFIED}<" in top and ORDER in top
    assert (
        "Högst 5 fynd ordnade efter intern uppskattning och 4 fynd utan intern uppskattning visas." in top
        and "Högst 4 visas, ordnade efter verifieringens utfall och sedan allvar." in page
    )
    assert "<h2>Fynd ordnade efter intern uppskattning (1)</h2>" in page
    assert "<h2>Fynd utan intern uppskattning (1)</h2>" in page
    assert not re.search(r"prisuppgift|prissatt|prissätt|kronor|väsentlighet|standardkatalog", page, flags=re.I)
    log = next(t for t in _tables(page) if t[0][0] == "Id")
    assert log[0] == ["Id", "Varför", "Påstående", "Verifiering"] and len(log) == 1 + 5
    assert f">{AMOUNT}<" in page[page.index("<h2>Loggade") :]  # the logged findings have no cards of their own


def test_placements_are_relabelled_and_stored_as_before() -> None:
    """Mutation: `"zero": OUTSIDE` -> `"zero": "Noll i poäng"` in `report.PLACEMENTS`."""
    items = [_item(f"fynd-{p}", MoneyBasis(kind="hours_gap"), p) for p in PLACEMENTS]
    report = _report(items)
    labels = {
        **_cells(_saved(report), "Flaggor", "placement"),
        **_cells(_saved(report), "Krav utan prisuppgift", "placement"),
        **_cells(_saved(report), "Generiska", "placement"),
        **_cells(_saved(report), "Loggade", "placement"),
    }
    assert [labels[i.fingerprint] for i in items] == [
        "Visas",
        "Visas, utan intern uppskattning",
        "Generisk",
        OUTSIDE,
        "Motbevisad av verifieringen",
        "Täcks redan av kalkylen",
        "Utanför taket för sin lista",
        OUTSIDE,
    ]
    assert tuple(i.placement for i in items) == PLACEMENTS


def test_the_about_sheet_says_what_is_only_internal() -> None:
    """Mutation: `"Katalog för intern sortering"` -> `"Katalog"` in `report.build_workbook`."""
    about = {r[0].value: r[1].value for r in _saved(_report())["Om rapporten"].iter_rows()}
    assert about["Katalog för intern sortering"] == "Används bara i den interna sorteringen"
    assert about["Estims standardkatalog i intern sortering"] == "Ja"
    assert about["Väsentlighetsgräns"] == "Används bara i den interna sorteringen"
    assert not {"Katalog", "Estims standardkatalog"} & about.keys()
    assert (about["Belopp"], about["Verifiering"], about["Ordning"]) == (AMOUNT, VERIFIED, ORDER)


def test_the_catalog_label_is_nowhere_in_the_report() -> None:
    """Mutation: `INTERNAL_ONLY if report.catalog else "Ingen"` -> `report.catalog or "Ingen"` in
    `report.build_workbook`."""
    hidden = Hidden()
    label = f"Påhittad katalog, timpris {hidden.number():.0f} kr/h"
    report = _report([_item("fynda", MoneyBasis(kind="hours_gap"))], catalog=label)
    wb = _saved(report)
    texts = _texts(render_html(report), wb)
    assert {where: hidden.found(text) for where, text in texts.items() if hidden.found(text)} == {}
    assert [where for where, text in texts.items() if "Påhittad katalog" in text] == []
    about = {r[0].value: r[1].value for r in wb["Om rapporten"].iter_rows()}
    assert about["Katalog för intern sortering"] == "Används bara i den interna sorteringen"
    assert about["Estims standardkatalog i intern sortering"] == "Ja"


def test_without_a_catalog_the_about_sheet_says_there_is_none() -> None:
    """Mutation: `INTERNAL_ONLY if report.catalog else "Ingen"` -> `INTERNAL_ONLY` in `report.build_workbook`."""
    wb = _saved(_report(catalog=None, default_catalog=False))
    about = {r[0].value: r[1].value for r in wb["Om rapporten"].iter_rows()}
    assert about["Katalog för intern sortering"] == "Ingen"
    assert about["Estims standardkatalog i intern sortering"] == "Nej"


@pytest.mark.parametrize(
    ("verdict", "label"),
    [
        ("confirmed", "Fyndet bekräftat"),
        ("partly", "Fyndet delvis bekräftat"),
        ("refuted", "Fyndet motbevisat"),
    ],
)
def test_a_verdict_is_about_the_finding(verdict: str, label: str) -> None:
    """Mutation: `"Fyndet bekräftat"` -> `"Bekräftad"` in `report.VERDICTS`."""
    basis = MoneyBasis(kind="hours_gap")
    items = [
        _item("fynda", basis, verdict=_verdict(verdict), verification="verified"),
        _item("fyndb", basis, verdict=_verdict(verdict), verification="sample"),
        _item("fyndc", basis, "minor", verdict=_verdict(verdict), verification="verified"),
    ]
    report = _report(items)
    page, wb = render_html(report), _saved(report)
    cards = _cards(page)
    assert f'<span class="tag">{label}</span>' in cards["fynda"]
    assert f'<span class="tag">{label} (stickprov)</span>' in cards["fyndb"]
    assert next(t for t in _tables(page) if t[0][0] == "Id")[1][-1] == label
    assert set(_cells(wb, "Alla flaggor", "verdict").values()) == {label}
    assert {i.verdict.verdict for i in items if i.verdict} == {verdict}


def test_sheets_keys_and_column_order_stay_and_the_question_is_last() -> None:
    """Mutation: `Column("amount_question"` -> `Column("question"` in `report.FLAG_COLUMNS`."""
    report = _report([_item("fynda", MoneyBasis(kind="hours_gap"))], checks=ChecksReport())
    wb = _saved(report)
    checks = ["Nollrader och ingår ej", "Regler per utrymme", "Uttag per rumstyp", "Kontroller"]
    assert wb.sheetnames == [*FLAG_SHEETS, "Täckning", *checks, "Om rapporten", "_nycklar"]
    for sheet in FLAG_SHEETS:
        assert list(column_keys(wb, sheet)) == [*OLD_KEYS, "amount_question"]
        assert wb[sheet].cell(row=1, column=len(OLD_KEYS) + 1).value == "Fråga om mängd, timmar eller villkor"
    reviewed = build_workbook(report, extra_columns=(Column("decision", "Beslut"),))
    assert list(column_keys(reviewed, "Flaggor")) == [*OLD_KEYS, "amount_question", "decision"]


# 5. The counts the focused checks calculate.

SPACE, OUTLET = "check_space_rules:1:namn", "check_outlet_recipe:namn"
SPACE_PLAIN = "Regel per utrymme: jämför antalet med kalkylen."
OUTLET_PLAIN = "Uttag per rumstyp: jämför antalet per rum med kalkylen. Se tabellen Uttag per rumstyp."


@pytest.mark.parametrize(
    ("check_key", "name", "heading"),
    [
        (SPACE, "vägguttag", "Regel per utrymme för «vägguttag»: jämför antalet med kalkylen."),
        (SPACE, None, SPACE_PLAIN),
        (SPACE, "  ", SPACE_PLAIN),
        (SPACE, "61 uttag", SPACE_PLAIN),
        (SPACE, "½ uttag", SPACE_PLAIN),
        (
            OUTLET,
            "dubbeluttag",
            "Uttag per rumstyp, «dubbeluttag»: jämför antalet per rum med kalkylen. Se tabellen Uttag per rumstyp.",
        ),
        (OUTLET, "", OUTLET_PLAIN),
        (OUTLET, "uttag x61", OUTLET_PLAIN),
        (
            "check_outlet_recipe:no_recipe",
            "uttag per rumstyp",
            "Uttag per rumstyp: jämför kalkylen med kundens recept för hand.",
        ),
    ],
)
def test_a_check_findings_heading_holds_no_calculated_count(check_key: str, name: str | None, heading: str) -> None:
    """Mutation: `isnumeric()` -> `isdigit()` in `report.heading`: the item name with a half is shown."""
    hidden = Hidden()
    claim = f"Regeln ger {hidden.number():.0f}, kalkylen har {hidden.number():.0f}; det fattas {hidden.number():.0f}."
    flag = _flag(MoneyBasis(kind="quantity_gap", item=name, quantity=hidden.number()), claim, check_key=check_key)
    items = [_item(f"fynd-{p}", flag.money_basis, p, flag=flag) for p in PLACEMENTS]
    report = _report(items)
    page, wb = render_html(report), _saved(report)
    texts = _texts(page, wb)
    assert {where: hidden.found(text) for where, text in texts.items() if hidden.found(text)} == {}
    cards = _cards(page)
    assert len(cards) == 3 and all(f". {heading}</h3>" in c and QUOTE in c for c in cards.values())
    assert [row[2] for row in next(t for t in _tables(page) if t[0][0] == "Id")[1:]] == [heading] * 5
    for sheet in FLAG_SHEETS:
        assert set(_cells(wb, sheet, "claim").values()) == {heading}, sheet
        assert all(QUOTE in cell for cell in _cells(wb, sheet, "citations").values()), sheet
    assert all(i.flag.claim == claim for i in items)


@pytest.mark.parametrize("check_key", [None, "check_zero_rows:calc-1"])
def test_other_findings_keep_their_own_heading(check_key: str | None) -> None:
    """Mutation: `return item.flag.claim` -> `return SPACE_HEADING.format(of="")` in `report.heading`."""
    flag = _flag(MoneyBasis(kind="missing_post", item="stege"), "Raden «Stege» är noll, 12 m.", check_key=check_key)
    report = _report([_item("fynda", flag.money_basis, flag=flag)])
    assert ". Raden «Stege» är noll, 12 m.</h3>" in _cards(render_html(report))["fynda"]
    assert _cells(_saved(report), "Flaggor", "claim") == {"fynda": "Raden «Stege» är noll, 12 m."}


def _rule(status: str, per_space: float, required: float, gap: float | None, quantity: float | None) -> SpaceRule:
    return SpaceRule(
        item="vägguttag",
        per_space=per_space,
        space_types=["förråd"],
        rule_block_id="aaa111-000002",
        rule_quote="Ett vägguttag per förråd.",
        rule_where="Beskrivning.pdf, s. 4",
        spaces=["Förråd A", "Förråd B"],
        required=required,
        post_id=None if status == "no_post" else "calc-1",
        calc_quantity=quantity,
        gap=gap,
        status=status,
    )


def test_the_space_table_keeps_its_sources_and_hides_what_the_check_calculated() -> None:
    """Mutation: the blank `Krävs` cell -> `_n(r.required)` in `checks_report._rule_rows`."""
    hidden = Hidden()
    own = {"gap": 35.0, "ok": 36.0, "no_post": None, "unknown": None}
    rules = [_rule(s, hidden.number(), hidden.number(), hidden.number(), q) for s, q in own.items()]
    report = _report(checks=ChecksReport(space_rules=rules))
    texts = _texts(render_html(report), _saved(report))
    assert {where: hidden.found(text) for where, text in texts.items() if hidden.found(text)} == {}
    rows = _both_tables(report, "Regler per utrymme")
    assert all((r["Per utrymme"], r["Krävs"], r["Fattas"]) == ("", "", "") for r in rows)
    assert all((r["Utrymmen"], r["Utrymmen, namn"]) == ("2", "Förråd A, Förråd B") for r in rows)
    assert all(r["Regel, källa"] == "Beskrivning.pdf, s. 4 · aaa111-000002" for r in rows)
    assert all(r["Regel, citat"] == "Ett vägguttag per förråd." for r in rows)
    assert [(r["Kalkylpost"], r["Kalkylen har"], r["Status"]) for r in rows] == [
        ("calc-1", "35", "Jämför antalet med kalkylen"),
        ("calc-1", "36", "Ingen skillnad i kontrollens räkning, men antalet är inte styrkt"),
        ("", "", "Kontrollen kopplade ingen kalkylpost"),
        ("calc-1", "", "Kalkylposten anger inget antal"),
    ]


def test_the_outlet_table_says_only_where_to_check() -> None:
    """Mutation: `r.gap_per_room > 0` -> `r.gap_per_room >= 0` in `checks_report._recipe_rows`."""
    hidden = Hidden()

    def row(kind: str, gap: float | None, unmapped: bool = False) -> RecipeRow:
        return RecipeRow(
            room_type="sovrum",
            item_kind=kind,
            calc_count=None if unmapped else hidden.number(),
            posts=[] if unmapped else ["calc-1"],
            unmapped=unmapped,
            recipe_count=3,
            rooms=hidden.number(),
            gap_per_room=gap,
            gap_quantity=hidden.number(),
        )

    rows = [row("uttag", hidden.number()), row("ljuspunkt", 0.0), row("data", None), row("tv", None, unmapped=True)]
    section = RecipeSection(status="compared", recipe_source="entered by customer", rows=rows)
    report = _report(checks=ChecksReport(recipe=section))
    page = render_html(report)
    texts = _texts(page, _saved(report))
    assert {where: hidden.found(text) for where, text in texts.items() if hidden.found(text)} == {}
    shown = _both_tables(report, "Uttag per rumstyp")
    assert all((r["Antal rum"], r["Fattas totalt"]) == ("", "") for r in shown)
    assert [r["Kalkylen har per rum"] for r in shown] == ["", "", "", "ej kopplad"]
    assert [r["Fattas per rum"] for r in shown] == ["Kontrollera", "", "", ""]
    assert [r["Kalkylposter"] for r in shown] == ["calc-1", "calc-1", "calc-1", ""]
    assert {r["Kundens recept anger"] for r in shown} == {"3"}
    assert "prissätt" not in page


def test_the_check_summaries_are_neutral() -> None:
    """Mutation: `att jämföra med kalkylen` -> `där kalkylen har för lite` in `checks._space_text`."""
    rules = [_rule(s, 1, 2, 1, None) for s in ("gap", "ok", "no_post", "unknown")]
    assert _space_text(rules) == (
        "4 regler per utrymme hittade; 2 att jämföra med kalkylen. 1 där kalkylposten inte anger något antal."
    )
    rows = [
        RecipeRow(room_type="kök", item_kind="uttag", posts=["calc-1"], calc_count=1, recipe_count=2, gap_per_room=1),
        RecipeRow(room_type="kök", item_kind="tv", recipe_count=1, unmapped=True),
    ]
    section = RecipeSection(
        status="compared", recipe_source="entered by customer", rooms_unverified=["kök"], rows=rows, reference="X"
    )
    extra = " 1 receptrader kopplades inte till någon kalkylpost. Antal rum per lägenhet inte styrkt för: kök."
    assert _recipe_text(section) == (
        f"Jämfört med kundens recept (entered by customer): 1 receptrader, 1 att kontrollera.{extra}"
    )
    assert _recipe_text(section.model_copy(update={"status": "no_recipe"})) == (
        f"FU hänvisar till X; kundens recept saknas. 1 receptrader.{extra}"
    )


def test_the_unverified_rooms_line_is_the_same_in_the_page_and_the_workbook() -> None:
    """Mutation: `för: {rooms}.` -> `för: {rooms}. De raderna prissätts inte.` in `checks_report._recipe_lines`."""
    section = RecipeSection(status="compared", recipe_source="entered by customer", rooms_unverified=["kök", "sovrum"])
    report = _report(checks=ChecksReport(recipe=section))
    line = "Antal rum per lägenhet inte styrkt med citat för: kök, sovrum."
    assert f"<p>{line}</p>" in render_html(report)
    assert line in [row[0].value for row in _saved(report)["Uttag per rumstyp"].iter_rows()]


# Text that starts with "=" stays text.

FORMULA = "=1+1"


def test_flag_text_that_starts_with_an_equals_sign_stays_text() -> None:
    """Mutation: `cell.data_type = "s"` removed from `report._put`."""
    flag = _flag(MoneyBasis(kind="hours_gap"), FORMULA)
    wb = _saved(_report([_item("fynda", flag.money_basis, flag=flag)]))
    for sheet in ("Flaggor", "Alla flaggor"):
        cell = wb[sheet].cell(row=2, column=column_keys(wb, sheet)["claim"])
        assert (cell.value, cell.data_type) == (FORMULA, "s"), sheet


def test_check_text_that_starts_with_an_equals_sign_stays_text() -> None:
    """Mutation: `cell.data_type = "s"` removed from `checks_report._put`."""
    rule = _rule("ok", 1, 2, None, 2).model_copy(update={"item": FORMULA})
    cell = _saved(_report(checks=ChecksReport(space_rules=[rule])))["Regler per utrymme"]["A2"]
    assert (cell.value, cell.data_type) == (FORMULA, "s")


# The whole run: the saved amounts, the lists and their order are what they were.


def test_a_full_run_keeps_its_files_and_lists_and_shows_no_amount(
    tender: Path,  # noqa: F811 - the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutation: `calc_posts=calc_posts,` removed from the `build_report` call in `finish.finish`."""
    _, files = _run(tender, monkeypatch)
    assert files == OUTPUT_PINS
    folder = tender / "runs" / RUN
    items = [Item.model_validate(i) for i in json.loads((folder / "items.json").read_text())]
    assert any(i.kronor and i.kronor.priced and i.kronor.point for i in items)  # still saved, for the ranking
    page = (folder / "report" / "granskning.html").read_text(encoding="utf-8")
    wb = load_workbook(folder / "report" / "granskning.xlsx")

    lists = {p: [i.fingerprint for i in items if i.placement == p] for p in ("shown", "shown_unpriced", "generic")}
    logged = [i.fingerprint for i in items if i.placement not in lists]
    assert all([*lists.values(), logged])
    assert list(_cells(wb, "Flaggor", "claim")) == lists["shown"]
    assert list(_cells(wb, "Krav utan prisuppgift", "claim")) == lists["shown_unpriced"]
    assert list(_cells(wb, "Generiska", "claim")) == lists["generic"]
    assert list(_cells(wb, "Loggade", "claim")) == logged
    assert list(_cells(wb, "Alla flaggor", "claim")) == [i.fingerprint for i in items if i.placement != "refuted"]
    cards = _cards(page)
    assert list(cards) == [f[:12] for ids in lists.values() for f in ids]
    assert [row[0] for row in next(t for t in _tables(page) if t[0][0] == "Id")[1:]] == [f[:12] for f in logged]

    assert all(f">{AMOUNT}<" in card for card in cards.values())
    labels = [i.kronor.label for i in items if i.kronor and i.kronor.label]
    texts = _texts(page, wb)
    assert labels and [where for where, text in texts.items() for label in labels if label in text] == []
    by_key = {(i.flag.check_key or "").split(":")[0]: i for i in items}
    asked = _cells(wb, "Alla flaggor", "amount_question")
    gap = f"{QUESTIONS['quantity_gap']} {OWN} blad Kalkyl,"
    assert asked[by_key["check_space_rules"].fingerprint] == f"{gap} rad 5, mängd 1 st."
    assert asked[by_key["check_outlet_recipe"].fingerprint] == f"{gap} rad 6, mängd 20 st."
    headings = _cells(wb, "Alla flaggor", "claim")
    assert headings[by_key["check_space_rules"].fingerprint].startswith("Regel per utrymme för «vägguttag»:")
    assert headings[by_key["check_outlet_recipe"].fingerprint].startswith("Uttag per rumstyp, «dubbeluttag»:")
