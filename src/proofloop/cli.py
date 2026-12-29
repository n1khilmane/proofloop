from __future__ import annotations

import argparse
import json
import shlex
import sys
from dataclasses import asdict
from importlib import resources
from pathlib import Path

from .check import check_path
from .report import render
from .rules import SUFFIX, RuleError, approval_changes, approve, discover, load, missing_files, project_root


def _paths(args, root: Path) -> list[Path]:
    if not args.paths:
        return discover(root)
    out: list[Path] = []
    for p in (Path(p).resolve() for p in args.paths):
        if p.is_dir():
            out += discover(p)
        elif p.name.endswith(SUFFIX):
            out.append(p)
        else:
            out.append(p.with_name(p.stem + SUFFIX))
    return out


def _check(args) -> int:
    root = project_root(Path(args.paths[0]) if args.paths else Path.cwd())
    paths = _paths(args, root)
    gone = [] if args.paths else missing_files(root)
    if not paths and not gone:
        print(f"No *{SUFFIX} files found.", file=sys.stderr)
        return 3
    reports = [check_path(p, root, args.seconds, args.tries) for p in paths]
    if args.json:
        print(json.dumps({"reports": [asdict(r) for r in reports], "deleted": gone}, indent=2))
    else:
        print("\n\n".join([*map(render, reports), *(f"{p}  FAILED  approved rules were deleted" for p in gone)]))
    if gone or any(r.failed for r in reports):
        return 1
    return 0 if all(r.complete for r in reports) else 3


def _approve(args) -> int:
    root = project_root(Path(args.paths[0]) if args.paths else Path.cwd())
    pending = [rf for rf in map(load, _paths(args, root)) if approval_changes(rf, root)]
    if not pending:
        print("Nothing to approve.")
        return 0
    for rf in pending:
        print(f"\n{rf.path.relative_to(root)}")
        for name, clause in rf.clauses().items():
            print(f"  {name}\n      {clause['text']}\n      checked as: {clause['check']}")
        print(f"  Changes: {'; '.join(approval_changes(rf, root))}")
        print("".join(f"  WARNING  {w}\n" for w in rf.warnings), end="")
        if not args.yes:
            if not sys.stdin.isatty():
                print("Needs a person at a terminal, or --yes.", file=sys.stderr)
                return 3
            if input("Approve these rules? [y/N] ").strip().lower() not in ("y", "yes"):
                print("Not approved.")
                return 3
        approve(rf, root)
        print("Approved.")
    return 0


def _init(args) -> int:
    root = Path(args.dir).resolve()
    (root / ".proofloop").mkdir(parents=True, exist_ok=True)
    (root / ".proofloop/.gitignore").write_text("cache.json\n")
    skill = root / ".claude/skills/proofloop/SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    run = f"{shlex.quote(sys.executable)} -m proofloop"
    skill.write_text((resources.files("proofloop") / "SKILL.md").read_text().replace("{{proofloop}}", run))

    # Local settings, because the command holds this machine's Python path.
    path = root / ".claude/settings.local.json"
    settings = json.loads(path.read_text()) if path.exists() else {}
    hooks = settings.setdefault("hooks", {})
    for event, matcher, timeout in [
        ("PreToolUse", "Bash|Edit|Write", 10), ("PostToolUse", "Edit|Write", 180), ("Stop", None, 300),
    ]:
        entry = {"hooks": [{"type": "command", "command": f"{run} hook", "timeout": timeout}]}
        if matcher:
            entry["matcher"] = matcher
        others = [e for e in hooks.get(event, []) if "-m proofloop hook" not in json.dumps(e)]
        hooks[event] = [*others, entry]
    path.write_text(json.dumps(settings, indent=2) + "\n")
    print(f"Ready in {root}. Restart Claude Code there, then describe a function you want.")
    return 0


def _hook(args) -> int:
    from .hooks import run

    return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="proofloop", description="Check AI-written Python against rules you approved.")
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("check", help="try to break every rule")
    p.add_argument("paths", nargs="*")
    p.add_argument("--seconds", type=float, default=10, help="symbolic search time per rule")
    p.add_argument("--tries", type=int, default=1000, help="random inputs per rule")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_check)
    p = sub.add_parser("approve", help="read the rules and approve them")
    p.add_argument("paths", nargs="*")
    p.add_argument("--yes", action="store_true", help="skip the question")
    p.set_defaults(run=_approve)
    p = sub.add_parser("init", help="add the Claude Code hooks and skill to a project")
    p.add_argument("dir", nargs="?", default=".")
    p.set_defaults(run=_init)
    p = sub.add_parser("hook")
    p.set_defaults(run=_hook)
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except RuleError as e:
        print(f"proofloop: {e}", file=sys.stderr)
        return 3
