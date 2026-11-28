"""Which figures may be printed (scoring plan v3.3, "No figure for a small group"). A figure is a sum of one quantity
over a set of members: a tender's value, or a part of it (one run, one engine). Whatever is printed of one quantity,
in this pass and every earlier one, a reader can add, subtract and scale. So a figure may be printed only if, with
every figure of the same quantity printed before, nothing follows about one tender alone, and nothing about the
held-out tenders alone, of any number: for each such group, the printed sets' indicators span no nonzero vector on
the group's members alone. That holds exactly when dropping the group's columns leaves the rank as it was. Worked in
exact fractions.

A member whose value can change between passes (an estimate after a code change) carries a version in its id, such
as a digest of the value kept in sealed records: a changed value is then a new member, and a figure over the new one
beside one over the old gives their difference, which is that tender's alone.

A count against a fixed threshold (tenders above a stop, per band) stays outside this check, by the plan's rule: it
says how many, not how much. A figure over everything is checked like any other: a tender added or dropped between
passes changes its set, and the difference from the earlier pass's figure would be that tender's.

An order statistic (a max, a min, the median of an odd count) is one tender's value, so it is never printed.

Quantities are checked apart, so figures that follow from one another (an estimate and the same estimate with its
margin, a sum and its mean over a known count) must be declared under one quantity.

Nothing here prints anything; the exam declares each figure's members and quantity and prints what `choose` keeps.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

Member = str | tuple[str, ...]  # a tender id, or (tender id, part, ...): a part of that tender's value


class SuppressionError(Exception):
    pass


def tender_of(member: Member) -> str:
    return member if isinstance(member, str) else member[0]


def _rank(rows: list[list[Fraction]]) -> int:
    """The rank of the rows, by elimination in exact fractions."""
    rows = [r[:] for r in rows if any(r)]
    rank = 0
    width = len(rows[0]) if rows else 0
    for col in range(width):
        pivot = next((r for r in rows if r[col] != 0), None)
        if pivot is None:
            continue
        rows.remove(pivot)
        rows = [[a - r[col] / pivot[col] * b for a, b in zip(r, pivot, strict=True)] for r in rows]
        rank += 1
    return rank


def disclosed(sets: Iterable[Collection[Member]], protected: Collection[str] = ()) -> list[frozenset[str]]:
    """The groups something follows about from sums over `sets`: each single tender, and the `protected` (held-out)
    tenders together, which covers any number of them. Tender ids, sorted, for tests; never printed."""
    groups = list(dict.fromkeys(frozenset(s) for s in sets if s))  # a set printed again adds nothing
    if not groups:
        return []
    members = sorted(frozenset().union(*groups), key=repr)
    matrix = [[Fraction(int(m in g)) for m in members] for g in groups]
    full = _rank(matrix)

    def without(drop: set[int]) -> int:
        return _rank([[x for i, x in enumerate(row) if i not in drop] for row in matrix])

    owners: dict[str, set[int]] = {}
    for i, m in enumerate(members):
        owners.setdefault(tender_of(m), set()).add(i)
    found = {frozenset([t]) for t, cols in owners.items() if without(cols) < full}
    held = {t for t in owners if t in set(protected)}
    if held and without({i for t in held for i in owners[t]}) < full:
        found.add(frozenset(held))
    return sorted(found, key=lambda g: (len(g), sorted(g)))


@dataclass(frozen=True)
class Figure:
    """One figure a line would print: its quantity and the members it sums over."""

    quantity: str
    members: frozenset[Member]


def safe(figures: Sequence[Figure], printed: Sequence[Figure], protected: Collection[str] = ()) -> bool:
    """Whether `figures` may be printed beside everything `printed` before: per quantity, nothing is disclosed."""
    for quantity in {f.quantity for f in figures}:
        sets = [f.members for f in (*printed, *figures) if f.quantity == quantity]
        if disclosed(sets, protected):
            return False
    return True


def choose(
    groups: Sequence[Figure], overall: Figure | None, printed: Sequence[Figure], protected: Collection[str] = ()
) -> list[Figure]:
    """What a line prints of one quantity: its group figures and the figure over everything when that is safe; else
    the figure over everything alone; else nothing."""
    every = [*groups, *([overall] if overall else [])]
    if every and safe(every, printed, protected):
        return every
    if overall and safe([overall], printed, protected):
        return [overall]
    return []


def _member(value: Any) -> Member:
    if isinstance(value, str):
        return value
    if isinstance(value, list) and value and all(isinstance(x, str) for x in value):
        return tuple(value)
    raise SuppressionError("a printed figure's member isn't a tender id or a list of strings")


def load(path: Path) -> list[Figure]:
    """Every figure printed before, from the sealed record (one JSON line per pass). A last line without its newline
    was being written when a pass died, before that pass printed anything (`record` comes first), so it adds
    nothing; any other line that can't be read stops the check."""
    if path.is_symlink():
        raise SuppressionError("the record of printed figures is a link")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SuppressionError(f"the record of printed figures can't be read ({type(exc).__name__})") from None
    lines = raw.split(b"\n")
    whole, torn = lines[:-1], lines[-1]
    del torn  # no newline: never finished, so never printed
    out: list[Figure] = []
    for number, line in enumerate(whole, start=1):
        try:
            entry = json.loads(line)
            out += [Figure(str(f["quantity"]), frozenset(_member(m) for m in f["members"])) for f in entry["figures"]]
        except (ValueError, KeyError, TypeError, SuppressionError):
            raise SuppressionError(f"line {number} of the record of printed figures can't be read") from None
    return out


def record(path: Path, stamp: str, figures: Sequence[Figure]) -> None:
    """Add a pass's figures to the sealed record, on disk before the pass prints any of them."""
    if not figures:
        return
    entry = {
        "stamp": stamp,
        "figures": [
            {
                "quantity": f.quantity,
                "members": sorted((m if isinstance(m, str) else list(m) for m in f.members), key=repr),
            }
            for f in figures
        ],
    }
    line = json.dumps(entry, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    if path.is_symlink():
        raise SuppressionError("the record of printed figures is a link")
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":  # a torn last line, never printed: cut it off
                tail = os.pread(fd, size, 0)
                os.ftruncate(fd, tail.rfind(b"\n") + 1)
            os.lseek(fd, 0, os.SEEK_END)
            os.write(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise SuppressionError(f"the record of printed figures can't be written ({type(exc).__name__})") from None
