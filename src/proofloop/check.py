"""Check every rule of a rule file, one subprocess per rule."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__
from .rules import SKIP_DIRS, RuleError, RuleFile, approval_changes, load

PROVED, TESTED, FAILED, UNCHECKED = "proved", "tested", "failed", "unchecked"
STARTUP = 30  # seconds allowed on top of the search budget


@dataclass
class Verdict:
    id: str
    text: str
    status: str
    detail: str = ""
    example: dict[str, str] = field(default_factory=dict)
    tried: int = 0


@dataclass
class Report:
    path: str
    function: str
    verdicts: list[Verdict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unapproved: list[str] = field(default_factory=list)
    givens: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def failed(self) -> bool:
        return any(v.status == FAILED for v in self.verdicts)

    @property
    def complete(self) -> bool:
        return not (self.error or self.unapproved or any(v.status == UNCHECKED for v in self.verdicts))


def _find_function(rf: RuleFile) -> tuple[ast.FunctionDef | None, str]:
    try:
        tree = ast.parse(rf.target.read_text())
    except FileNotFoundError:
        return None, f"{rf.target.name} does not exist yet"
    except (SyntaxError, UnicodeDecodeError) as e:
        return None, f"{rf.target.name} is not valid Python: {e}"
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == rf.function]
    if not found:
        return None, f"{rf.target.name} has no top-level function {rf.function}()"
    fn = found[-1]
    a = fn.args
    params = tuple((p.arg, ast.unparse(p.annotation) if p.annotation else "?") for p in [*a.posonlyargs, *a.args])
    returns = ast.unparse(fn.returns) if fn.returns else "?"
    if (params, returns) != (rf.params, rf.returns) or a.kwonlyargs or a.vararg or a.kwarg:
        return None, f"signature differs from the approved one: {rf.signature}"
    return fn, ""


def _uses_floats(rf: RuleFile) -> bool:
    """CrossHair reasons about floats approximately, so 'every path' would overclaim."""
    checks = [c["check"] for c in rf.clauses().values()]
    if "float" in rf.signature or any("/" in c.replace("//", "") or "float" in c for c in checks):
        return True
    for n in ast.walk(ast.parse(rf.target.read_text())):
        if isinstance(n, ast.Constant) and isinstance(n.value, float):
            return True
        if isinstance(n, (ast.BinOp, ast.AugAssign)) and isinstance(n.op, (ast.Div, ast.Pow)):
            return True
        # Imported code is not inspected, so do not vouch for it.
        if isinstance(n, (ast.Import, ast.ImportFrom)) and getattr(n, "module", "") != "__future__":
            return True
        if isinstance(n, ast.Name) and n.id == "float":
            return True
    return False


def _jobs(rf: RuleFile, seconds: float, tries: int) -> list[tuple[str, str, dict]]:
    base = {
        "target": str(rf.target), "function": rf.function, "params": rf.params,
        "returns": rf.returns, "seconds": seconds, "tries": tries, "exists": True,
    }
    givens = [g.check for g in rf.givens]
    normal = givens + [f"not ({r.when})" for r in rf.raises]
    jobs = [("no-crash", "Never crashes or hangs", base | {"mode": "no_crash", "pre": normal, "check": ""})]
    for i, r in enumerate(rf.raises):
        # When two conditions overlap, the one listed first decides the error.
        pre = givens + [f"not ({e.when})" for e in rf.raises[:i]] + [r.when]
        jobs.append((f"raises-{i + 1}", r.text, base | {"mode": "raises", "pre": pre, "check": "", "error": r.error}))
    for r in rf.rules:
        pre = normal + ([r.when] if r.when else [])
        jobs.append((r.id, r.text, base | {"mode": "rule", "pre": pre, "check": r.check}))
    every = " and ".join(f"(not ({r.when}) or ({r.check}))" if r.when else f"({r.check})" for r in rf.rules)
    jobs.append(("", "", base | {"mode": "strength", "pre": normal, "check": every}))
    return jobs


def _run(job: dict) -> tuple[list[dict], str]:
    """Messages from one worker, plus the reason it stopped early, if it did."""
    with tempfile.TemporaryDirectory(prefix="proofloop-") as tmp:
        job = job | {"contract_path": str(Path(tmp) / "contract.py")}
        env = os.environ | {"HYPOTHESIS_STORAGE_DIRECTORY": str(Path(tmp) / "hypothesis"), "PYTHONHASHSEED": "0"}
        proc = subprocess.Popen(
            [sys.executable, "-m", "proofloop.worker"], env=env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        stopped = ""
        try:
            out, err = proc.communicate(json.dumps(job), timeout=job["seconds"] * 2 + STARTUP)
            if proc.returncode:
                stopped = (err.strip().splitlines() or ["worker stopped"])[-1]
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            stopped = "ran out of time"
    messages = []
    for line in out.splitlines():
        try:
            messages.append(json.loads(line))
        except ValueError:
            pass  # line cut short by the kill
    return messages, stopped


def _verdict(id: str, text: str, messages: list[dict], stopped: str, floats: bool) -> Verdict:
    result = {k: v for m in messages for k, v in m.items()}
    tried = result.get("tried", 0)
    if "example" in result:
        return Verdict(id, text, FAILED, result["detail"], result["example"], tried)
    if "error" in result:
        return Verdict(id, text, UNCHECKED, result["error"])
    if "tried" not in result:
        return Verdict(id, text, UNCHECKED, stopped or "no result")
    if not tried:
        # Also covers an 'exhaustive' answer about conditions nothing can meet.
        return Verdict(id, text, UNCHECKED, "no input was found that meets the conditions")
    if result.get("exhaustive") and not floats:
        return Verdict(id, text, PROVED, tried=tried)
    return Verdict(id, text, TESTED, tried=tried)


def check(rf: RuleFile, root: Path, seconds: float = 10, tries: int = 1000) -> Report:
    report = Report(
        rf.path.relative_to(root).as_posix(), rf.function,
        warnings=list(rf.warnings), unapproved=approval_changes(rf, root),
        givens=[g.text for g in rf.givens],
    )
    fn, report.error = _find_function(rf)
    jobs = _jobs(rf, seconds, tries)
    if fn is None:
        # The rules can still be judged before any code exists.
        jobs = [(i, t, j | {"exists": False}) for i, t, j in jobs if j["mode"] == "strength"]
    floats = fn is not None and _uses_floats(rf)
    with ThreadPoolExecutor(max_workers=max(2, (os.cpu_count() or 4) // 2)) as pool:
        results = list(pool.map(lambda j: _run(j[2]), jobs))
    for (id, text, job), (messages, stopped) in zip(jobs, results):
        if job["mode"] != "strength":
            report.verdicts.append(_verdict(id, text, messages, stopped, floats))
            continue
        lazy = messages[0].get("lazy") if messages else None
        if lazy is not None:
            report.warnings.append(
                f"Rules may be too weak: a function that always returns {lazy} passes all of them."
            )
    return report


def check_path(path: Path, root: Path, seconds: float = 10, tries: int = 1000) -> Report:
    try:
        return check(load(path), root, seconds, tries)
    except RuleError as e:
        return Report(Path(path).resolve().relative_to(root).as_posix(), "", error=str(e))


# --- cache, used by the hooks so an unchanged project is not re-checked -----


def _fingerprint(path: Path, root: Path, seconds: float) -> str:
    h = hashlib.sha256(f"{__version__}:{seconds}:{path}".encode())
    files = [path, root / ".proofloop/approvals.json"]
    files += sorted(p for p in root.rglob("*.py") if not SKIP_DIRS & set(p.relative_to(root).parts))
    for f in files:
        h.update(str(f).encode())
        h.update(f.read_bytes() if f.exists() else b"")
    return h.hexdigest()


def check_cached(path: Path, root: Path, seconds: float) -> Report:
    store = root / ".proofloop/cache.json"
    key, name = _fingerprint(path, root, seconds), str(path)
    try:
        cache = json.loads(store.read_text())
        if cache[name]["key"] == key:
            saved = cache[name]["report"]
            return Report(**saved | {"verdicts": [Verdict(**v) for v in saved["verdicts"]]})
    except (OSError, ValueError, KeyError, TypeError):
        cache = {}
    report = check_path(path, root, seconds)
    if report.complete or report.failed:  # never cache a timeout
        cache[name] = {"key": key, "report": asdict(report)}
        store.parent.mkdir(exist_ok=True)
        store.write_text(json.dumps(cache))
    return report
