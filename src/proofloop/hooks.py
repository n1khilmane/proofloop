"""Claude Code hooks: check after each edit, and again before Claude stops."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from .check import check_cached
from .report import render
from .rules import SUFFIX, discover, missing_files, project_root

SECONDS = 5
FIX = (
    "Fix the code so every rule holds. Do not edit or delete rules to make this pass. "
    "If a rule itself looks wrong, stop and ask the user."
)


def _deny(reason: str) -> int:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason,
    }}))
    return 0


def _before(event: dict) -> int:
    """Keep the agent from approving its own rules. A guard rail, not a sandbox."""
    data = event.get("tool_input", {})
    touches_approvals = "approvals.json" in str(data.get("file_path", ""))
    command = str(data.get("command", ""))
    if touches_approvals or re.search(r"proofloop\S*\s+(\S+\s+)*?approve\b|approvals\.json", command):
        return _deny("Only the user approves rules. Show them the rules and ask them to run `proofloop approve`.")
    return 0


def _after_edit(event: dict, root: Path) -> int:
    edited = Path(event.get("tool_input", {}).get("file_path", "")).resolve()
    if edited.name.endswith(SUFFIX):
        rules = edited
    elif edited.suffix == ".py":
        rules = edited.with_name(edited.stem + SUFFIX)
    else:
        return 0
    if not rules.exists() or not rules.is_relative_to(root):
        return 0
    report = check_cached(rules, root, SECONDS)
    if report.failed or not report.complete or (report.warnings and edited == rules):
        print(render(report), file=sys.stderr)
        if report.failed:
            print(FIX, file=sys.stderr)
        return 2
    return 0


def _before_stop(event: dict, root: Path) -> int:
    if event.get("stop_hook_active"):
        return 0  # already sent back once; do not loop forever
    problems = [render(r) for r in (check_cached(p, root, SECONDS) for p in discover(root)) if r.failed]
    problems += [f"{p}  approved rules were deleted" for p in missing_files(root)]
    if problems:
        print("\n\n".join([*problems, FIX]), file=sys.stderr)
        return 2
    return 0


def run() -> int:
    event = json.loads(sys.stdin.read())
    root = project_root(Path(event.get("cwd") or "."))
    name = event.get("hook_event_name")
    if name == "PreToolUse":
        return _before(event)
    if name == "PostToolUse":
        return _after_edit(event, root)
    if name == "Stop":
        return _before_stop(event, root)
    return 0
