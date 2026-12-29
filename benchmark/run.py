"""Benchmark runner: `python benchmark/run.py code|rules|check [--model M]`. Finished work is skipped."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from proofloop.check import check
from proofloop.rules import RuleError, approve, load

HERE = Path(__file__).resolve().parent
TASKS = tomllib.loads((HERE / "tasks.toml").read_text())
CODERS = ["claude-sonnet-5-6", "claude-haiku-5-5"]
RULE_WRITER = "claude-opus-5-6"
PYTEST = f"{sys.executable} -m pytest"

CODE_PROMPT = """{request}

Write it in {name}.py with exactly this signature:

def {signature}

Also write pytest tests in test_{name}.py. Run them with `{pytest} -q` and fix any problems until they pass."""

RULES_PROMPT = """{request}

The function will have this signature: {signature}

Do not write the function. Write only {name}.rules.toml: rules that any correct version must follow, based on the request alone. \
Nobody can answer questions, so where the request is unclear, leave it out instead of guessing. \
Follow this guide for the file format and for what makes a good rule. Skip its steps about approval and code.

{guide}"""


def claude(prompt: str, model: str, cwd: Path, tools: list[str]) -> dict:
    done = subprocess.run(
        ["claude", "-p", "--safe-mode", "--model", model, "--output-format", "json",
         "--permission-mode", "acceptEdits", "--allowedTools", *tools],
        input=prompt, cwd=cwd, capture_output=True, text=True, timeout=1200,
    )
    try:
        out = json.loads(done.stdout)
    except ValueError:
        raise RuntimeError(done.stderr[-500:] or done.stdout[-500:]) from None
    if out.get("is_error"):
        raise RuntimeError(str(out.get("result"))[:500])
    return {"model": model, "turns": out["num_turns"], "cost_usd": out["total_cost_usd"], "ms": out["duration_ms"]}


def passes(folder: Path) -> bool:
    return subprocess.run([*PYTEST.split(), "-q", "-p", "no:cacheprovider"], cwd=folder, capture_output=True).returncode == 0


def write_code(name: str, model: str) -> str:
    dest = HERE / "results" / model / name
    if (dest / "session.json").exists():
        return "skipped"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        prompt = CODE_PROMPT.format(name=name, pytest=PYTEST, **TASKS[name])
        info = claude(prompt, model, work, [f"Bash({PYTEST}:*)"])
        info["own_tests_pass"] = passes(work)
        dest.mkdir(parents=True, exist_ok=True)
        for f in (f"{name}.py", f"test_{name}.py"):
            shutil.copy(work / f, dest / f)
    (dest / "session.json").write_text(json.dumps(info, indent=2) + "\n")
    return f"own tests pass: {info['own_tests_pass']}"


def write_rules(name: str) -> str:
    dest = HERE / "rules" / f"{name}.rules.toml"
    if dest.exists():
        return "skipped"
    guide = (HERE.parent / "src/proofloop/SKILL.md").read_text()
    prompt = RULES_PROMPT.format(name=name, guide=guide, **TASKS[name])
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp).resolve() / dest.name
        for _ in range(3):
            claude(prompt, RULE_WRITER, file.parent, ["Write"])
            try:
                if load(file).signature == TASKS[name]["signature"]:
                    break
                problem = f"signature must be {TASKS[name]['signature']}"
            except RuleError as e:
                problem = str(e)
            prompt += f"\n\n{file.name} already exists but is not valid: {problem}. Fix it."
        else:
            return f"INVALID: {problem}"
        dest.parent.mkdir(exist_ok=True)
        shutil.copy(file, dest)
    return "ok"


def run_check(name: str, model: str, seconds: float) -> str:
    source = HERE / "results" / model / name
    if (source / "report.json").exists():
        return "skipped"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        shutil.copy(source / f"{name}.py", root)
        shutil.copy(HERE / "rules" / f"{name}.rules.toml", root)
        rf = load(root / f"{name}.rules.toml")
        approve(rf, root)
        start = time.monotonic()
        report = check(rf, root, seconds=seconds)
    out = asdict(report) | {"seconds": round(time.monotonic() - start, 1)}
    (source / "report.json").write_text(json.dumps(out, indent=2) + "\n")
    bad = [v.id for v in report.verdicts if v.status in ("failed", "unchecked")]
    return f"{out['seconds']}s {'problems: ' + ', '.join(bad) if bad else 'all held'} {report.error}"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["code", "rules", "check"])
    p.add_argument("--model", choices=CODERS)
    p.add_argument("--seconds", type=float, default=10)
    args = p.parse_args()
    models = [args.model] if args.model else CODERS
    if args.stage == "rules":
        jobs = [(name, lambda n=name: write_rules(n)) for name in TASKS]
    else:
        fn = write_code if args.stage == "code" else lambda n, m: run_check(n, m, args.seconds)
        jobs = [(f"{m} {n}", lambda n=n, m=m: fn(n, m)) for m in models for n in TASKS]

    def go(job):
        try:
            result = job[1]()
        except Exception as e:
            result = f"ERROR {type(e).__name__}: {e}"
        print(f"{job[0]}: {result}", flush=True)

    # Checks already use several processes each, so run those one at a time.
    with ThreadPoolExecutor(1 if args.stage == "check" else 5) as pool:
        list(pool.map(go, jobs))


if __name__ == "__main__":
    main()
