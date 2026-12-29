"""Load, validate and approve rule files (`<module>.rules.toml`)."""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SUFFIX = ".rules.toml"
APPROVALS = Path(".proofloop/approvals.json")
SKIP_DIRS = {".venv", "venv", "node_modules", "site-packages", "__pycache__"}
TYPES = {"int", "bool", "str", "float", "list", "tuple", "dict", "set", "None"}
HELPERS = {
    "abs", "all", "any", "bool", "dict", "enumerate", "float", "int", "isinstance",
    "len", "list", "max", "min", "range", "reversed", "round", "set", "sorted",
    "str", "sum", "tuple", "zip",
}


class RuleError(Exception):
    """The rule file itself is wrong."""


@dataclass(frozen=True)
class Given:
    text: str
    check: str


@dataclass(frozen=True)
class Raise:
    text: str
    error: str
    when: str


@dataclass(frozen=True)
class Rule:
    id: str
    text: str
    check: str
    when: str | None = None


@dataclass(frozen=True)
class RuleFile:
    path: Path
    signature: str
    params: tuple[tuple[str, str], ...]
    returns: str
    function: str
    givens: tuple[Given, ...] = ()
    raises: tuple[Raise, ...] = ()
    rules: tuple[Rule, ...] = ()
    warnings: tuple[str, ...] = field(default=())

    @property
    def target(self) -> Path:
        return self.path.with_name(self.path.name.removesuffix(SUFFIX) + ".py")

    def clauses(self) -> dict[str, dict]:
        """Everything a person approves, keyed so removals can be named."""
        out = {"signature": {"text": self.signature, "check": self.signature}}
        for g in self.givens:
            out[f"given: {g.text}"] = {"text": g.text, "check": g.check}
        for r in self.raises:
            out[f"raises: {r.text}"] = {"text": r.text, "check": f"{r.error} when {r.when}"}
        for r in self.rules:
            check = r.check if r.when is None else f"{r.check}   [when {r.when}]"
            out[f"rule: {r.id}"] = {"text": r.text, "check": check}
        return out


def _parse_signature(signature: str):
    try:
        fn = ast.parse(f"def {signature}: ...").body[0]
    except SyntaxError as e:
        raise RuleError(f"signature is not valid Python: {signature!r}") from e
    a = fn.args
    if a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg or a.defaults:
        raise RuleError("signature may only use plain parameters, without defaults")
    if fn.returns is None or any(p.annotation is None for p in a.args):
        raise RuleError("signature needs a type for every parameter and the result")
    for node in [fn.returns, *(p.annotation for p in a.args)]:
        for n in ast.walk(node):
            if isinstance(n, ast.Name) and n.id not in TYPES:
                raise RuleError(f"type {n.id!r} is not supported; use {', '.join(sorted(TYPES))}")
    params = tuple((p.arg, ast.unparse(p.annotation)) for p in a.args)
    return fn.name, params, ast.unparse(fn.returns)


def _check_expression(source: str, names: set[str], where: str) -> set[str]:
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as e:
        raise RuleError(f"{where}: not a valid expression: {source!r}") from e
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    bound |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    unknown = used - names - bound - HELPERS
    if unknown:
        raise RuleError(f"{where}: unknown name {', '.join(sorted(unknown))}")
    if any(isinstance(n, ast.Attribute) and n.attr.startswith("_") for n in ast.walk(tree)):
        raise RuleError(f"{where}: private attributes are not allowed")
    return used


def _entries(data: dict, key: str, required: set[str], optional: set[str] = frozenset()):
    entries = data.get(key, [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise RuleError(f"write each {key} as a [[{key}]] block")
    for entry in entries:
        missing, extra = required - entry.keys(), entry.keys() - required - optional
        if missing or extra:
            problem = f"missing {sorted(missing)}" if missing else f"unknown {sorted(extra)}"
            raise RuleError(f"[[{key}]] {problem}")
        if not all(isinstance(v, str) and v.strip() for v in entry.values()):
            raise RuleError(f"[[{key}]] values must be non-empty text")
    return entries


def load(path: Path) -> RuleFile:
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise RuleError(f"cannot read rule file: {e}") from e
    extra = data.keys() - {"signature", "given", "raises", "rule"}
    if extra:
        raise RuleError(f"unknown setting {sorted(extra)}")
    if not isinstance(data.get("signature"), str):
        raise RuleError("signature is required")
    function, params, returns = _parse_signature(data["signature"])
    names = {name for name, _ in params}
    if "result" in names:
        raise RuleError("a parameter cannot be called 'result'")

    givens = tuple(Given(**e) for e in _entries(data, "given", {"text", "check"}))
    raises = tuple(Raise(**e) for e in _entries(data, "raises", {"text", "error", "when"}))
    rules = tuple(Rule(**e) for e in _entries(data, "rule", {"id", "text", "check"}, {"when"}))
    if not rules:
        raise RuleError("at least one [[rule]] is required")
    for label, values in {
        "rule id": [r.id for r in rules],
        "given text": [g.text for g in givens],
        "raises text": [r.text for r in raises],
    }.items():
        if len(set(values)) != len(values):
            raise RuleError(f"duplicate {label}")

    warnings = []
    for g in givens:
        _check_expression(g.check, names, f"given {g.text!r}")
    for r in raises:
        _check_expression(r.when, names, f"raises {r.text!r}")
        kind = getattr(builtins, r.error, None)
        if not (isinstance(kind, type) and issubclass(kind, Exception)):
            raise RuleError(f"raises {r.text!r}: {r.error} is not a built-in exception")
    for r in rules:
        used = _check_expression(r.check, names | {"result"}, f"rule {r.id}")
        if r.when:
            _check_expression(r.when, names, f"rule {r.id}")
        if "result" not in used:
            warnings.append(f"Rule {r.id!r} never looks at the result, so it says nothing about the code.")
    return RuleFile(path, data["signature"], params, returns, function, givens, raises, rules, tuple(warnings))


def discover(root: Path) -> list[Path]:
    return sorted(
        p for p in Path(root).rglob(f"*{SUFFIX}")
        if not SKIP_DIRS & set(p.relative_to(root).parts)
    )


def project_root(start: Path) -> Path:
    start = Path(start).resolve()
    start = start if start.is_dir() else start.parent
    for d in [start, *start.parents]:
        if (d / ".proofloop").is_dir() or (d / ".git").exists():
            return d
    return start


# --- approval -------------------------------------------------------------


def _digest(clause: dict) -> str:
    return hashlib.sha256(json.dumps(clause, sort_keys=True).encode()).hexdigest()


def _read_approvals(root: Path) -> dict:
    try:
        return json.loads((root / APPROVALS).read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise RuleError(f"cannot read {APPROVALS}: {e}") from e


def approve(rf: RuleFile, root: Path) -> None:
    data = _read_approvals(root)
    data[rf.path.relative_to(root).as_posix()] = {k: _digest(v) for k, v in rf.clauses().items()}
    (root / APPROVALS).parent.mkdir(exist_ok=True)
    (root / APPROVALS).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def approval_changes(rf: RuleFile, root: Path) -> list[str]:
    """What differs from the version a person approved. Empty means approved."""
    saved = _read_approvals(root).get(rf.path.relative_to(root).as_posix())
    if saved is None:
        return ["never approved"]
    now = {k: _digest(v) for k, v in rf.clauses().items()}
    return (
        [f"added {k}" for k in now if k not in saved]
        + [f"removed {k}" for k in saved if k not in now]
        + [f"changed {k}" for k in now if k in saved and saved[k] != now[k]]
    )


def missing_files(root: Path) -> list[str]:
    """Approved rule files that no longer exist."""
    return [p for p in _read_approvals(root) if not (root / p).exists()]
