from __future__ import annotations

from .check import FAILED, PROVED, TESTED, UNCHECKED, Report

LABELS = {
    PROVED: "PROVED     ",
    TESTED: "TESTED ONLY",
    FAILED: "FAILED     ",
    UNCHECKED: "NOT CHECKED",
}


def render(r: Report) -> str:
    lines = [f"{r.path}  {r.function + '()' if r.function else ''}".rstrip()]
    if r.error:
        lines.append(f"  NOT CHECKED  {r.error}")
    for v in r.verdicts:
        lines.append(f"  {LABELS[v.status]}  {v.text}")
        if v.status == FAILED:
            lines.append(f"               Example: {', '.join(f'{k}={x}' for k, x in v.example.items())}")
            lines.append(f"               Got: {v.detail}")
        elif v.status == TESTED:
            lines.append(f"               No failure in {v.tried} random inputs plus a symbolic search")
        elif v.status == UNCHECKED:
            lines.append(f"               {v.detail}")
    if r.givens:
        lines.append(f"  Assumed, not checked: {'; '.join(r.givens)}")
    lines += [f"  WARNING  {w}" for w in r.warnings]
    if r.unapproved:
        lines.append(f"  NOT APPROVED  {'; '.join(r.unapproved)}")
        lines.append(f"               A person must run: proofloop approve {r.path}")
    return "\n".join(lines)
